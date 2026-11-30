"""Run four SMTP senders and observe their messages through two real IMAP accounts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from email.message import EmailMessage
from email.parser import BytesHeaderParser
from email.policy import SMTP
import imaplib
import json
from pathlib import Path
import pwd
import re
import smtplib
import ssl
import subprocess
import sys
import threading
import time

from enrollment import HERE, ROOT

ACCOUNTS = ('alice', 'bob')
SENDERS = 4
PER_SENDER = 25
DRAINED = ROOT / 'finished-sending'


def send_batch(sender, start):
    attempts = []
    smtp = None
    start.wait(timeout=10)
    try:
        for index in range(PER_SENDER):
            account = ACCOUNTS[(sender + index) % len(ACCOUNTS)]
            msg = EmailMessage(policy=SMTP)
            msg['From'] = 'sender@reference.invalid'
            msg['To'] = account + '@reference.invalid'
            msg['Message-ID'] = f'<burner-{sender}-{index}@reference.invalid>'
            msg.set_content(f'Sender {sender}, message {index}')
            attempt = dict(id=str(msg['Message-ID']), account=account, start=time.monotonic())
            try:
                if smtp is None:
                    smtp = smtplib.SMTP('127.0.0.1', 2525, timeout=8)
                smtp.send_message(msg)  # One recipient. Refusal or a failed DATA reply raises.
                attempt['accepted'] = time.monotonic()
            except (OSError, smtplib.SMTPException) as exc:
                attempt.update(error=type(exc).__name__, end=time.monotonic())
                if smtp:
                    smtp.close()
                    smtp = None
            attempts.append(attempt)
    finally:
        if smtp:
            smtp.close()
    return attempts


def checked(response):
    status, data = response
    if status != 'OK':
        raise RuntimeError(f'IMAP returned {status}: {data!r}')
    return data


def fetch_message_ids(imap, uids):
    """Fetch unseen header literals in bounded batches, keyed by the returned UID."""
    ids = {}
    uid_field = rb'(?:^|[ (])UID ([0-9]+)(?=[ )])'
    for offset in range(0, len(uids), 16):
        batch = uids[offset:offset + 16]
        rows = checked(imap.uid('FETCH', b','.join(batch), '(UID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])'))
        expected = set(batch)
        for index, row in enumerate(rows):
            if not isinstance(row, tuple):
                continue
            lead, header = row
            # imaplib splits each FETCH literal and its trailing fields into two entries.
            tail = rows[index + 1] if index + 1 < len(rows) else None
            if not isinstance(tail, bytes) or not tail.endswith(b')'):
                raise RuntimeError('IMAP FETCH header has no closing response')
            matches = re.findall(uid_field, lead + b' ' + tail)
            if len(matches) != 1 or matches[0] not in expected:
                raise RuntimeError('IMAP FETCH header has an unexpected or duplicate UID')
            uid = matches[0]
            expected.remove(uid)
            ids[uid] = BytesHeaderParser().parsebytes(header).get('Message-ID')
        if expected:
            raise RuntimeError('IMAP FETCH did not return every requested header')
    return ids


def observe(account):
    home = Path.home()
    ctx = ssl.create_default_context(cafile=ROOT / 'server-ca.crt')
    ctx.load_cert_chain(home / 'credentials/client.crt', home / 'credentials/client.key')
    seen = {}
    with imaplib.IMAP4_SSL('localhost', 19993, ssl_context=ctx, timeout=15) as imap:
        checked(imap.authenticate('EXTERNAL', lambda _: account.encode('ascii')))
        if checked(imap.select(readonly=True)) != [b'0']:
            raise RuntimeError('expected an empty test inbox')
        (home / 'reader-ready').touch()
        while True:
            # A final refresh after the queue drains catches late extra copies.
            final = DRAINED.exists()
            checked(imap.noop())
            uids = checked(imap.uid('SEARCH', None, 'ALL'))[0].split()
            visible = time.monotonic()
            pending = [uid for uid in uids if uid not in seen]
            for uid, message_id in fetch_message_ids(imap, pending).items():
                seen[uid] = dict(id=message_id, account=account, visible=visible)
            if final:
                final_uids = set(uids)
                for uid, copy in seen.items():
                    copy['present'] = uid in final_uids
                break
            time.sleep(.1)
    return list(seen.values())


def exercise():
    # The two clocks are shared by all processes inside the container. Compute
    # elapsed times with the monotonic clock and use this offset for UTC labels.
    utc_offset = time.time() - time.monotonic()
    with ExitStack() as children:
        readers = []
        for account in ACCOUNTS:
            user = 'client' + account
            process = subprocess.Popen(['runuser', '-u', user, '--', sys.executable,
                                        HERE / 'concurrent_mail.py', 'observe', account],
                                       stdout=subprocess.PIPE, text=True)
            children.callback(process.wait)
            children.callback(process.kill)
            readers.append((process, Path(pwd.getpwnam(user).pw_dir) / 'reader-ready'))
        deadline = time.monotonic() + 15
        while not all(marker.exists() for _, marker in readers):
            if time.monotonic() >= deadline or any(proc.poll() is not None for proc, _ in readers):
                raise RuntimeError('IMAP readers failed to open both inboxes')
            time.sleep(.1)
        print('ready', flush=True)
        with ThreadPoolExecutor(max_workers=SENDERS) as pool:
            start = threading.Barrier(SENDERS)
            batches = [pool.submit(send_batch, sender, start) for sender in range(SENDERS)]
            attempts = [attempt for batch in batches for attempt in batch.result()]

        deadline = time.monotonic() + 120
        while True:
            queue = subprocess.check_output(['postqueue', '-j'], timeout=5)
            if not queue.strip() or time.monotonic() >= deadline:
                break
            time.sleep(.25)
        DRAINED.touch()
        copies = []
        for process, _ in readers:
            output, _ = process.communicate(timeout=60)
            if process.returncode:
                raise RuntimeError('IMAP reader exited before its final snapshot')
            copies.extend(json.loads(output))
    return dict(attempts=attempts, copies=copies, queue_empty=not queue.strip(),
                utc_offset=utc_offset, finished=time.monotonic())


if __name__ == '__main__':
    if sys.argv[1:] == ['run']:
        print(json.dumps(exercise()))
    elif len(sys.argv) == 3 and sys.argv[1] == 'observe' and sys.argv[2] in ACCOUNTS:
        print(json.dumps(observe(sys.argv[2])))
    else:
        sys.exit('expected run or observe ACCOUNT')
