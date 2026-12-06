"""End-to-end, two-user test in a disposable loopback-only Docker container."""
from contextlib import ExitStack
from email.message import EmailMessage
from email.policy import SMTP
import json
import os
from pathlib import Path
import pwd
import shutil
import signal
import smtplib
import socket
import subprocess
import sys
import time

from enrollment import HERE, ROOT, SOCKET

ACCOUNTS = ('alice', 'bob')
IMAP = '/lab/dovecot/runtime/sbin/dovecot'
SOURCE = Path('/src/lab/inbound-mta')
STORE = Path('/lab/intake')


def run(*args, **kwargs):
    return subprocess.run(args, check=True, timeout=kwargs.pop('timeout', 35), **kwargs)


def client(account, *args, **kwargs):
    user = 'client' + account
    env = dict(os.environ, HOME=pwd.getpwnam(user).pw_dir, USER=user, LOGNAME=user)
    return run(*args, user=user, group=user, extra_groups=[], env=env, **kwargs)


def wait_for(test, seconds=25):
    until = time.monotonic() + seconds
    while not test():
        if time.monotonic() > until:
            raise RuntimeError('timed out waiting for ' + test.__name__)
        time.sleep(.2)


def issue_ca(stem, cn):
    run('openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256',
        '-noenc', '-keyout', str(stem) + '.key', '-out', str(stem) + '.crt', '-days', '1',
        '-subj', '/CN=' + cn, '-addext', 'basicConstraints=critical,CA:TRUE',
        '-addext', 'keyUsage=critical,keyCertSign,cRLSign', stderr=subprocess.DEVNULL)


def credentials():
    issuer = SOCKET.parent
    issuer.mkdir()
    issue_ca(issuer / 'ca', 'Overnet disposable IMAP client CA')
    shutil.copyfile(issuer / 'ca.crt', ROOT / 'client-ca.crt')
    issue_ca(ROOT / 'server-ca', 'Overnet disposable IMAP server CA')
    run('openssl', 'req', '-new', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256',
        '-noenc', '-keyout', ROOT / 'server.key', '-out', ROOT / 'server.csr',
        '-subj', '/CN=localhost', stderr=subprocess.DEVNULL)
    ext = ROOT / 'server.ext'
    ext.write_text('basicConstraints=critical,CA:FALSE\nsubjectAltName=DNS:localhost\nextendedKeyUsage=serverAuth\n')
    run('openssl', 'x509', '-req', '-in', ROOT / 'server.csr', '-CA', ROOT / 'server-ca.crt',
        '-CAkey', ROOT / 'server-ca.key', '-days', '1', '-extfile', ext,
        '-out', ROOT / 'server.crt', stderr=subprocess.DEVNULL)
    accounts = {}
    for name in ACCOUNTS:
        key = client(name, '/usr/bin/python3', HERE / 'test-client.py', 'init',
                     stdout=subprocess.PIPE, text=True).stdout
        accounts[key] = name
    (issuer / 'accounts.json').write_text(json.dumps(accounts))
    for path in [issuer, issuer / 'ca.key']:
        shutil.chown(path, 'mailissuer')
    os.chmod(issuer, 0o711)


def fixture(*args):
    return run('runuser', '-u', 'intake', '--', 'perl', SOURCE / 'store-fixture.pl',
               STORE / 'store.json', *args, capture_output=True, text=True).stdout


def start_delivery():
    control = '/lab/control'
    Path('/lab/services.log').touch()
    run('postfix', 'check')
    run(control, 'reset', 'sqlite')
    fixture('provision', 'alice@reference.invalid', 'alice', 'bob@reference.invalid', 'bob')
    run(control, 'milter-start')
    run(control, 'postfix-start')


def deliver():
    for name in ACCOUNTS:
        msg = EmailMessage(policy=SMTP)
        msg['From'] = 'sender@reference.invalid'
        msg['To'] = name + '@reference.invalid'
        msg['Subject'] = 'Mail for ' + name
        msg.set_content('Private message for ' + name)
        payload = bytes(range(256))
        msg.add_attachment(payload if name == 'alice' else payload[::-1], maintype='application',
                           subtype='octet-stream', filename=name + '.bin')
        with smtplib.SMTP('127.0.0.1', 2525, timeout=10) as smtp:
            assert smtp.send_message(msg) == {}
    def both_delivered():
        state = json.loads(fixture('snapshot'))
        return all(state['mailboxes'][name]['message_count'] == 1 for name in ACCOUNTS)
    wait_for(both_delivered)


def configure_readers():
    db = STORE / 'store.sqlite'
    shutil.chown(db, group='mailread')
    db.chmod(0o640)
    STORE.chmod(0o711)
    readers = ROOT / 'readers'
    readers.mkdir()
    users = []
    for name in ACCOUNTS:
        user = pwd.getpwnam('reader' + name)
        home = ROOT / ('home-' + name)
        home.mkdir(mode=0o700)
        os.chown(home, user.pw_uid, user.pw_gid)
        config = readers / (str(user.pw_uid) + '.json')
        config.write_text(json.dumps({'engine': 'sqlite', 'path': str(STORE / 'store.sqlite'),
                                      'mailbox_id': name}))
        os.chown(config, user.pw_uid, user.pw_gid)
        config.chmod(0o400)
        users.append(f'{name}::{user.pw_uid}:{user.pw_gid}::{home}::nopassword=yes')
    (ROOT / 'users').write_text('\n'.join(users) + '\n')


def stop(process):
    process.terminate()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main():
    if (not Path('/.dockerenv').is_file() or os.geteuid() != 0
            or socket.if_nameindex() != [(1, 'lo')] or not Path('/lab/versions.txt').is_file()):
        raise RuntimeError('requires the network-isolated auth IMAP lab container')
    plugin_manifest = Path('/lab/dovecot-plugin.sha256')
    run('sha256sum', '-c', plugin_manifest)
    print('Built standalone Dovecot plugin SHA-256: ' + plugin_manifest.read_text().strip(), flush=True)
    ROOT.mkdir()
    credentials()
    if sys.argv[1:] not in ([], ['serve']):
        raise ValueError('expected no arguments or serve')
    serving = sys.argv[1:] == ['serve']
    with ExitStack() as services:
        smtp = services.enter_context(ExitStack())
        smtp.callback(run, '/lab/control', 'stop')
        start_delivery()
        if not serving:
            deliver()
            smtp.close()
        configure_readers()
        issuer = subprocess.Popen(['/usr/bin/python3', HERE / 'enrollment.py', 'serve'],
                                  user='mailissuer', group='mailissuer', extra_groups=[])
        services.callback(stop, issuer)
        wait_for(SOCKET.exists)
        for account in ACCOUNTS:
            client(account, '/usr/bin/python3', HERE / 'test-client.py', 'enroll')
            home = Path(pwd.getpwnam('client' + account).pw_dir)
            for key in [home / 'identity.pem', home / 'credentials/client.key']:
                run('test', '!', '-r', key, user='mailissuer', group='mailissuer', extra_groups=[])
        print('PASS agent consent, client-key binding and single-use challenges for Alice and Bob', flush=True)
        dovecot = subprocess.Popen([IMAP, '-F', '-c', HERE / 'dovecot.conf'])
        services.callback(stop, dovecot)
        def imap_ready():
            if dovecot.poll() is not None:
                raise RuntimeError('Dovecot exited before startup')
            with socket.socket() as s:
                return s.connect_ex(('127.0.0.1', 19993)) == 0
        try:
            wait_for(imap_ready)
            if serving:
                (ROOT / 'ready').touch()
                signal.pause()
                return
            for account in ACCOUNTS:
                other, = set(ACCOUNTS) - {account}
                client(account, '/usr/bin/python3', HERE / 'test-client.py', 'read', account, other)
            print('PASS certificate login, cross-account isolation and read-only INBOX', flush=True)
            for account in ACCOUNTS:
                client(account, 'xvfb-run', '-a', '/lab/ui/bin/python', HERE / 'thunderbird.py',
                       account, timeout=120)
        except Exception:
            if (ROOT / 'dovecot.log').exists():
                print((ROOT / 'dovecot.log').read_text()[-6000:], flush=True)
            raise


if __name__ == '__main__':
    main()
