"""Test-only helpers that exercise the native intake and its persistent ledger."""
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
TOKEN_HEADER = b'X-Overnet-Intake-Token'


def invoke(*args, raw=None, check=True):
    return subprocess.run(['perl', str(HERE / 'intake.pl'), *map(str, args)],
                          input=raw, capture_output=True, timeout=18, check=check)


def initialize(path):
    invoke('init', path)
    return path


def issue(ledger, message, recipients, received_at=1700000000):
    # Seed through the adapter API; do not duplicate the ledger schema here.
    code = '''binmode STDIN;
my $message = do { local $/; <STDIN> };
my ($path, $at, @routes) = @ARGV;
print Overnet::Adapter::Postfix::Intake::issue($path, $message, \\@routes, $at);'''
    result = subprocess.run(['perl', '-MOvernet::Adapter::Postfix::Intake', '-e', code,
                             str(ledger), str(received_at), *recipients],
                            input=message, capture_output=True, timeout=15, check=True)
    token = result.stdout
    if len(token) != 64 or any(byte not in b'0123456789abcdef' for byte in token):
        raise ValueError('Unexpected intake token format')
    return token


def queue_bytes(token, message, queue_id=b'QUEUE-A'):
    return (b'Received: by synthetic.invalid id ' + queue_id + b'\r\n' +
            TOKEN_HEADER + b': ' + token + b'\r\n' + message)


def deliver(ledger, config, recipient, raw, *, check=True):
    return invoke('deliver', ledger, config, recipient, raw=raw, check=check)
