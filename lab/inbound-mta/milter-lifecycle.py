"""Manage only processes holding the disposable lab's Perl Milter lock."""

import fcntl
import os
from pathlib import Path
import select
import signal
import stat
import sys
import time


def try_lock(fd):
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def exited(handle, milliseconds=0):
    poll = select.poll()
    poll.register(handle, select.POLLIN)
    return bool(poll.poll(milliseconds))


def verified_holder(pid, uid, expected, lock_stat):
    """Return a pidfd for the exact intake command with this lock open."""
    try:
        handle = os.pidfd_open(pid)
    except ProcessLookupError:
        return None
    keep = False
    try:
        proc = Path('/proc') / str(pid)
        status = (proc / 'status').read_text()
        uids = next(line.split()[1:] for line in status.splitlines() if line.startswith('Uid:'))
        if uids != [str(uid)] * 4:
            return None
        if (proc / 'cmdline').read_bytes() != expected:
            return None
        for entry in (proc / 'fd').iterdir():
            try:
                opened = entry.stat()
            except FileNotFoundError:
                continue
            if (opened.st_dev, opened.st_ino) == (lock_stat.st_dev, lock_stat.st_ino):
                keep = not exited(handle)
                return handle if keep else None
    except (FileNotFoundError, ProcessLookupError):
        return None
    finally:
        if not keep:
            os.close(handle)
    return None


def send(handle, sig):
    try:
        signal.pidfd_send_signal(handle, sig)
    except ProcessLookupError:
        pass


def supervisor_handle(pidfile, uid, expected, lock_stat):
    try:
        pid_text = pidfile.read_text().strip()
    except FileNotFoundError:
        return None
    if not pid_text.isascii() or not pid_text.isdecimal() or not 1 < int(pid_text):
        raise RuntimeError('Invalid Milter pidfile')
    return verified_holder(int(pid_text), uid, expected, lock_stat)


def holders(uid, expected, lock_stat):
    handles = []
    try:
        for child in Path('/proc').iterdir():
            if child.name.isascii() and child.name.isdecimal() and int(child.name) > 1:
                handle = verified_holder(int(child.name), uid, expected, lock_stat)
                if handle is not None:
                    handles.append(handle)
        return handles
    except BaseException:
        for handle in handles:
            os.close(handle)
        raise


def stop_listener(lock, pidfile, socket_path, uid, expected):
    lock_stat = os.fstat(lock)
    if not try_lock(lock):
        # Stop the supervisor first so it does not respawn workers.
        supervisor = supervisor_handle(pidfile, uid, expected, lock_stat)
        if supervisor is not None:
            try:
                send(supervisor, signal.SIGTERM)
                if not exited(supervisor, 2000):
                    send(supervisor, signal.SIGKILL)
                    if not exited(supervisor, 1000):
                        raise RuntimeError('Milter supervisor did not stop')
            finally:
                os.close(supervisor)
        started = time.monotonic()
        while not try_lock(lock):
            elapsed = time.monotonic() - started
            if elapsed >= 4:
                raise RuntimeError('Milter listener lock is still held; not removing socket')
            handles = holders(uid, expected, lock_stat)
            try:
                for handle in handles:
                    send(handle, signal.SIGTERM if elapsed < 2 else signal.SIGKILL)
            finally:
                for handle in handles:
                    os.close(handle)
            time.sleep(.05)

    # The adapter holds the same persistent lock for its entire lifetime.
    # Hold it through cleanup so a concurrent listener cannot claim the path.
    named = os.stat(str(socket_path) + '.lock', follow_symlinks=False)
    if (named.st_dev, named.st_ino) != (lock_stat.st_dev, lock_stat.st_ino):
        raise RuntimeError('Milter lock changed; not removing socket')
    try:
        socket_stat = socket_path.lstat()
    except FileNotFoundError:
        pass
    else:
        if not stat.S_ISSOCK(socket_stat.st_mode):
            raise RuntimeError('Milter path is not a socket')
        socket_path.unlink()
    pidfile.unlink(missing_ok=True)


def crash_supervisor(lock, pidfile, uid, expected):
    """Lab regression only: kill the supervisor and prove workers retain the lock."""
    lock_stat = os.fstat(lock)
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        handles = holders(uid, expected, lock_stat)
        for handle in handles:
            os.close(handle)
        if len(handles) >= 2:  # Wait until at least one child has inherited the lock.
            break
        time.sleep(.05)
    else:
        raise RuntimeError('Milter pre-fork workers not ready')
    supervisor = supervisor_handle(pidfile, uid, expected, lock_stat)
    if supervisor is None:
        raise RuntimeError('Milter supervisor is not the expected lock owner')
    try:
        send(supervisor, signal.SIGKILL)
        if not exited(supervisor, 2000):
            raise RuntimeError('Milter supervisor did not exit')
    finally:
        os.close(supervisor)
    if try_lock(lock):
        raise RuntimeError('Expected orphan workers to retain Milter lock')
    print('Supervisor exited; prefork workers still hold the listener lock', flush=True)


def main():
    if (os.environ.get('OVERNET_INBOUND_MTA_LAB') != '1'
            or not Path('/.dockerenv').is_file() or not Path('/lab/versions.txt').is_file()):
        return 2
    action, *command = sys.argv[1:]
    if action not in ('stop', 'crash') or len(command) != 7:
        return 2
    if command[3:5] != ['/lab/intake/ledger.sqlite', '/lab/milter/intake.sock']:
        return 2
    expected = b'\0'.join(os.fsencode(arg) for arg in command) + b'\0'
    socket_path = Path(command[4])
    pidfile = socket_path.with_suffix('.pid')
    lock = os.open(str(socket_path) + '.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(lock).st_mode):
            raise RuntimeError('Milter lock is not a regular file')
        if action == 'crash':
            crash_supervisor(lock, pidfile, os.getuid(), expected)
        else:
            stop_listener(lock, pidfile, socket_path, os.getuid(), expected)
        return 0
    finally:
        os.close(lock)


if __name__ == '__main__':
    sys.exit(main())
