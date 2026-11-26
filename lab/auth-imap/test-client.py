"""Run inside one lab user's home. The issuer receives only public material."""
import base64
import datetime as dt
import imaplib
import json
import os
from pathlib import Path
import pty
import select
import socket
import ssl
import subprocess
import sys

from cryptography.hazmat.primitives.asymmetric import ec

from enrollment import HERE, ROOT, SCOPE, SOCKET, challenge, create_credentials, enroll, public_bytes, receive, send

home = Path.home()
keyfile = home / 'identity.pem'
credentials = home / 'credentials'
args = sys.argv[1:]
if args == ['init']:
    os.umask(0o077)
    subprocess.run(['perl', HERE / 'test-agent.pl', 'init', keyfile], check=True)
    sys.exit(0)


def sign(value, approval='approve', identity=keyfile, scope=SCOPE):
    agent, bridge = socket.socketpair()
    controller_fd, terminal_fd = pty.openpty()
    with agent, bridge, os.fdopen(controller_fd, 'r+b', buffering=0) as console, os.fdopen(terminal_fd, 'rb') as term:
        host = subprocess.Popen(['perl', HERE / 'test-agent.pl', 'serve', identity, scope, str(agent.fileno())],
                                pass_fds=(agent.fileno(),), stdin=term, stdout=term)
        try:
            # Only the test supervisor drives the prompt. The bridge inherits its own RPC endpoint.
            if not select.select([console], [], [], 8)[0]:
                raise RuntimeError('no approval prompt')
            prompt = console.readline().decode()
            assert 'overnet.mail.enroll' in prompt and scope in prompt and 'five-minute read-only' in prompt
            console.write(b'yes\n' if approval == 'approve' else b'no\n')
            response = subprocess.run(['perl', HERE / 'sign.pl', scope, value, str(bridge.fileno())],
                                      pass_fds=(bridge.fileno(),), capture_output=True, timeout=10)
            if host.wait(timeout=5) or response.returncode:
                raise ValueError('agent declined')
            return json.loads(response.stdout)
        finally:
            if host.poll() is None:
                host.kill()
                host.wait()


def check_enrollment():
    os.umask(0o077)
    key = ec.generate_private_key(ec.SECP256R1())
    try:
        enroll(key, lambda value: sign(value, 'deny'))
    except ValueError as exc:
        assert str(exc) == 'agent declined'
    else:
        raise AssertionError('agent accepted an unapproved request')
    signed = []
    def authorize(value):
        event = sign(value)
        signed.append(event)
        return event
    cert = create_credentials(credentials, authorize)
    assert dt.timedelta(0) < cert.not_valid_after - dt.datetime.utcnow() <= dt.timedelta(minutes=5)
    # Replay the original proof with the identical public key, on a fresh connection.
    der = public_bytes(cert.public_key())
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect(str(SOCKET))
        with sock.makefile('rwb') as stream:
            receive(stream)
            send(stream, {'event': signed[0], 'spki': base64.b64encode(der).decode()})
            assert receive(stream) == {'error': 'enrollment denied'}
    unknown = home / 'unregistered.pem'
    subprocess.run(['perl', HERE / 'test-agent.pl', 'init', unknown], check=True, stdout=subprocess.DEVNULL)
    for invalid in (lambda v: sign(v, identity=unknown),
                    lambda v: sign(v, scope='imaps://other.invalid'),
                    lambda v: dict(sign(v), sig='0' * 128)):
        try:
            enroll(key, invalid)
        except ValueError as exc:
            assert str(exc) == 'enrollment denied'
        else:
            raise AssertionError('issuer accepted an invalid sign-in')
    # Sign a fresh nonce for our key, then supply a different public key on that connection.
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(10)
        sock.connect(str(SOCKET))
        with sock.makefile('rwb') as stream:
            nonce = receive(stream)['nonce']
            event = sign(challenge(nonce, public_bytes(key.public_key())))
            other = ec.generate_private_key(ec.SECP256R1())
            send(stream, {'event': event, 'spki': base64.b64encode(public_bytes(other.public_key())).decode()})
            assert receive(stream) == {'error': 'enrollment denied'}


def check_imap(me, other):
    ctx = ssl.create_default_context(cafile=str(ROOT / 'server-ca.crt'))
    def connect():
        return imaplib.IMAP4_SSL('localhost', 19993, ssl_context=ctx, timeout=10)
    try:
        with connect() as imap:
            imap.authenticate('EXTERNAL', lambda _: me.encode())
    except (imaplib.IMAP4.error, OSError):
        pass
    else:
        raise AssertionError('login without a client certificate succeeded')
    ctx.load_cert_chain(credentials / 'client.crt', credentials / 'client.key')
    for claimed in [me, other]:
        with connect() as imap:
            assert 'AUTH=EXTERNAL' in imap.capabilities and 'AUTH=PLAIN' not in imap.capabilities, imap.capabilities
            try:
                imap.authenticate('EXTERNAL', lambda _: claimed.encode())
            except imaplib.IMAP4.error:
                if claimed != me:
                    continue
                raise
            assert claimed == me, "Dovecot accepted a different authorization identity"
            assert imap.select(readonly=True) == ('OK', [b'1'])
            status, rows = imap.uid('FETCH', '1', '(BODY.PEEK[])')
            assert status == 'OK'
            body, = [row[1] for row in rows if isinstance(row, tuple)]
            assert b'Subject: Mail for ' + me.encode() + b'\r\n' in body
            assert b'Subject: Mail for ' + other.encode() not in body
            assert imap.select(other, readonly=True)[0] == 'NO'
            assert imap.select(readonly=True)[0] == 'OK'
            assert imap.append('INBOX', None, None, b'new message')[0] == 'NO'


if args == ['enroll']:
    check_enrollment()
elif len(args) == 3 and args[0] == 'read':
    check_imap(*args[1:])
else:
    sys.exit('invalid test-client action')
