#!/usr/bin/env python3
"""Read the Postfix lab's delivered mail or exercise synthetic SQLite intake through Dovecot IMAP."""
import argparse
import base64
import importlib.util
import json
import os
from pathlib import Path
import pwd
import sys


HERE = Path(__file__).resolve().parent


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prefix', type=Path, required=True,
                        help='installed official Dovecot 2.4.5 prefix')
    parser.add_argument('--plugin-dir', type=Path, required=True,
                        help='directory containing the built read-only plugin')
    parser.add_argument('--delivered-store', type=Path,
                        help='read Alice’s existing Postfix lab mailbox without provisioning a fixture')
    args = parser.parse_args()
    store = json.loads(args.delivered_store.read_text()) if args.delivered_store else None
    original_argv = sys.argv
    try:
        sys.argv = [str(HERE / 'test-readback.py'),
                    '--prefix', str(args.prefix.resolve()),
                    '--plugin-dir', str(args.plugin_dir.resolve()),
                    '--engine', store['engine'] if store else 'sqlite']
        harness = load_module('readonly_intake_readback',
                              HERE.parent / 'readonly-imap' / 'test-readonly.py')
    finally:
        sys.argv = original_argv
    case = harness.ReadOnlyIntegration()
    if store is not None:
        case.prepare_client()
        try:
            store['mailbox_id'] = 'alice'
            if store['engine'] == 'postgres':
                store['user'] = pwd.getpwuid(os.geteuid()).pw_name
            config = case.root / 'delivered.json'
            config.write_text(json.dumps(store))
            client = case.client(config=config, expected=1)
            validity = int(client.response('UIDVALIDITY')[1][0])
            status, rows = client.uid('SEARCH', None, 'ALL')
            case.assertEqual(status, 'OK')
            uid, = map(int, rows[0].split())
            raw = case.body(client, uid)
            client.logout()
            print(json.dumps({'uidvalidity': validity, 'uid': uid, 'raw_b64': base64.b64encode(raw).decode('ascii')}))
        finally:
            case.tearDown()
        return

    intake = load_module('intake_readback', HERE / 'intake.py')
    case.setUp()
    try:
        alice, bob = 'alice@example.test', 'bob@example.test'
        case.fixture('route', recipient=alice)
        bob_config = case.new_config(mailbox='bob', shared=case.config)
        case.fixture('ensure', config=bob_config)
        case.fixture('route', config=bob_config, recipient=bob)
        ledger = intake.Ledger.initialize(case.root / 'intake.sqlite')
        raw = harness.MULTIPART
        token = ledger.issue(raw, [alice, bob], 1700000000)
        queued = (b'Received: by synthetic.invalid id FIRST\r\n' +
                  intake.TOKEN_HEADER.encode('ascii') + b': ' +
                  token.encode('ascii') + b'\r\n' + raw)

        intake.deliver(ledger, case.config, alice, queued)
        client = case.client(expected=1)
        case.assertEqual(case.body(client, 1), raw)
        before = case.snapshot()
        # Treat the first successful acknowledgement as lost. Changing only
        # the excluded synthetic queue trace must not allocate another UID.
        intake.deliver(ledger, case.config, alice,
                       queued.replace(b'id FIRST', b'id RETRY', 1))
        case.assertEqual(case.snapshot(), before)

        intake.deliver(ledger, case.config, bob, queued)
        bob_client = case.client(config=bob_config, expected=1)
        case.assertEqual(case.body(bob_client, 1), raw)
        case.assertEqual(case.snapshot(config=bob_config)[1], 2)
        case.assertEqual(case.snapshot(), before)

        # A separate, byte-identical intake is a distinct delivery. Read it
        # through a fresh standalone IMAP session against the same Store.
        new_token = ledger.issue(raw, [alice], 1700000001)
        new_queued = queued.replace(token.encode('ascii'),
                                    new_token.encode('ascii'), 1)
        intake.deliver(ledger, case.config, alice, new_queued)
        reconnected = case.client(expected=2)
        case.assertEqual(case.body(reconnected, 1), raw)
        case.assertEqual(case.body(reconnected, 2), raw)
        after = case.snapshot()
        case.assertEqual(after[0], before[0])
        case.assertEqual(after[1], 3)
        case.assertEqual(after[2], [(1, 1700000000), (2, 1700000001)])
        case.assertEqual(case.snapshot(config=bob_config)[1], 2)
    finally:
        case.tearDown()
    print('PASS: intake.deliver -> SQLite Store -> Dovecot 2.4.5 standalone IMAP; '
          'exact multipart bytes, replay UID stability, separate recipients, '
          'new identical intake UID 2, reconnect and original timestamps. '
          'No full Postfix integration claim.')


if __name__ == '__main__':
    main()
