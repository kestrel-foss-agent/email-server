"""Private IMAP lab enrollment. One challenge and one decision per local connection."""
import base64
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import signal
import socket
import socketserver
import subprocess
import sys

from cryptography import x509
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

HERE = Path(__file__).resolve().parent
ROOT = Path('/lab/mail-auth')
SOCKET = ROOT / 'issuer' / 'enroll.sock'
SCOPE = 'imaps://localhost:19993'
MAX_FRAME = 16384


def send(stream, value):
    stream.write(json.dumps(value).encode('ascii') + b'\n')
    stream.flush()


def receive(stream):
    data = stream.readline(MAX_FRAME + 1)
    if len(data) > MAX_FRAME or not data.endswith(b'\n'):
        raise ValueError('invalid enrollment frame')
    return json.loads(data)


def public_bytes(key):
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def challenge(nonce, der):
    if not isinstance(nonce, str) or not re.fullmatch('[0-9a-f]{64}', nonce):
        raise ValueError('invalid nonce')
    return 'imap-client-cert-v1:' + nonce + ':' + hashlib.sha256(der).hexdigest()


class Issue(socketserver.StreamRequestHandler):
    def handle(self):
        # A fresh child owns this nonce. Exit after the first answer, even on failure.
        signal.alarm(60)
        nonce = secrets.token_hex(32)
        send(self.wfile, {'nonce': nonce})
        try:
            request = receive(self.rfile)
            der = base64.b64decode(request['spki'], validate=True)
            key = serialization.load_der_public_key(der)
            if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
                raise ValueError('unsupported TLS key')
            if public_bytes(key) != der:
                raise ValueError('invalid TLS key encoding')
            proof = {'scope': SCOPE, 'challenge': challenge(nonce, der), 'event': request['event']}
            result = subprocess.run(['perl', str(HERE / 'verify.pl')], input=json.dumps(proof),
                                    capture_output=True, text=True, check=True, timeout=5)
            mailbox = self.server.accounts[result.stdout.strip()]
            now = dt.datetime.now(dt.timezone.utc)
            cert = (x509.CertificateBuilder()
                    .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, mailbox)]))
                    .issuer_name(self.server.ca.subject).public_key(key)
                    .serial_number(x509.random_serial_number())
                    .not_valid_before(now - dt.timedelta(seconds=5))
                    .not_valid_after(now + dt.timedelta(minutes=5))
                    .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                    .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=True)
                    .sign(self.server.ca_key, hashes.SHA256()))
        except (ValueError, KeyError, TypeError, UnsupportedAlgorithm, subprocess.SubprocessError):
            try:
                send(self.wfile, {'error': 'enrollment denied'})
            except (BrokenPipeError, ConnectionResetError):
                pass  # The client can leave before submitting a proof when approval is denied.
            return
        send(self.wfile, {'certificate': cert.public_bytes(serialization.Encoding.PEM).decode('ascii')})


class Issuer(socketserver.ForkingMixIn, socketserver.UnixStreamServer):
    max_children = 8


def serve():
    with Issuer(str(SOCKET), Issue) as server:
        directory = SOCKET.parent
        server.ca = x509.load_pem_x509_certificate((directory / 'ca.crt').read_bytes())
        server.ca_key = serialization.load_pem_private_key((directory / 'ca.key').read_bytes(), password=None)
        server.accounts = json.loads((directory / 'accounts.json').read_text())
        for pubkey, mailbox in server.accounts.items():
            if not re.fullmatch('[0-9a-f]{64}', pubkey) or not re.fullmatch('[a-z][a-z0-9_]{0,31}', mailbox):
                raise ValueError('invalid provisioned account')
        os.chmod(SOCKET, 0o666)  # Only the issuer can replace this socket in its directory.
        server.serve_forever()


def enroll(key, sign):
    der = public_bytes(key.public_key())
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(65)
        sock.connect(str(SOCKET))
        with sock.makefile('rwb') as stream:
            nonce = receive(stream)['nonce']
            event = sign(challenge(nonce, der))
            send(stream, {'spki': base64.b64encode(der).decode(), 'event': event})
            response = receive(stream)
    if 'certificate' not in response:
        raise ValueError('enrollment denied')
    cert = x509.load_pem_x509_certificate(response['certificate'].encode())
    if public_bytes(cert.public_key()) != der:
        raise ValueError('issued certificate has wrong public key')
    return cert


def create_credentials(directory, sign):
    if directory.exists():
        raise FileExistsError(directory)
    key = ec.generate_private_key(ec.SECP256R1())
    cert = enroll(key, sign)
    directory.mkdir(mode=0o700)
    try:
        (directory / 'client.key').write_bytes(key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        (directory / 'client.crt').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    except OSError:
        for name in ('client.key', 'client.crt'):
            (directory / name).unlink(missing_ok=True)
        directory.rmdir()
        raise
    return cert


if __name__ == '__main__':
    if sys.argv[1:] == ['serve']:
        serve()
    elif len(sys.argv) == 3 and sys.argv[1] == 'enroll':
        os.umask(0o077)
        def sign(value):
            result = subprocess.run(['perl', str(HERE / 'sign.pl'), SCOPE, value],
                                    capture_output=True, check=True, text=True, timeout=55)
            return json.loads(result.stdout)
        create_credentials(Path(sys.argv[2]), sign)
    else:
        sys.exit('usage: enrollment.py serve | enroll NEW_CLIENT_DIRECTORY')
