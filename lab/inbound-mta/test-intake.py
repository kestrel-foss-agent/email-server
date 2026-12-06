#!/usr/bin/env python3
"""Reference backend tests for the standalone Postfix adapter and real Store."""
import concurrent.futures
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest

import intake_fixture as intake

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
A, B = 'alice@synthetic.invalid', 'bob@synthetic.invalid'
MESSAGE = (b'From: sender@synthetic.invalid\r\nSubject:\tbytes\r\n'
           b'X-Fold: one\r\n\ttwo\r\nReceived: sender supplied\r\n'
           b'\r\n.dot\r\n\x00\xffbinary\r\n')


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.path = self.base / 'ledger.sqlite'
        self.ledger = intake.initialize(self.path)
        self.config = self.base / 'store.json'
        self.db = self.base / 'store.sqlite'
        self.config.write_text(json.dumps({'engine': 'sqlite', 'path': str(self.db)}))

    def issue(self, recipients=(A,), message=MESSAGE):
        return intake.issue(self.ledger, message, recipients)

    def provision(self, addresses=(A, B)):
        code = '''use Overnet::Mail::Store;
my $s = Overnet::Mail::Store->new(path => shift @ARGV);
for my $r (@ARGV) {
  my ($box) = split /@/, $r;
  $s->ensure_mailbox(mailbox_id => $box);
  $s->register_recipient(recipient => $r, mailbox_id => $box);
}'''
        subprocess.run(['perl', '-I' + str(ROOT / 'lib'), '-e', code, str(self.db),
                        *addresses], check=True, capture_output=True, timeout=15)

    def rows(self):
        with sqlite3.connect(self.db) as db:
            return db.execute('SELECT mailbox_id, uid, idempotency_key, received_at '
                              'FROM mailbox_entries ORDER BY mailbox_id, uid').fetchall()

    def deliver(self, token, address=A, **kwargs):
        return intake.deliver(self.ledger, self.config, address, intake.queue_bytes(token, MESSAGE), **kwargs)


class StoreTests(Fixture):
    def setUp(self):
        super().setUp()
        self.provision()

    def test_valid_binding_unknown_store_route_defers_without_custody(self):
        unknown = 'unprovisioned@synthetic.invalid'
        token = self.issue((unknown,))
        result = self.deliver(token, unknown, check=False)
        self.assertEqual(result.returncode, 75)
        self.assertEqual(result.stdout, b'')
        self.assertEqual(result.stderr, b'Temporary intake failure\n')
        self.assertEqual(self.rows(), [])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM blossom_blob_data').fetchone()[0], 0)
            self.assertIsNone(db.execute('SELECT mailbox_id FROM recipient_routes WHERE recipient=?',
                                         (unknown,)).fetchone())

    def test_real_store_exact_bytes_and_reopen_retry(self):
        token = self.issue()
        self.deliver(token)
        before = self.rows()
        intake.deliver(self.ledger, self.config, A, intake.queue_bytes(token, MESSAGE, b'REQUEUED'))
        self.assertEqual(self.rows(), before)
        self.assertEqual(len(before), 1)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT body FROM blossom_blob_data').fetchall(), [(MESSAGE,)])
        self.deliver(self.issue())
        self.assertEqual(len(self.rows()), 2)

    def test_multi_recipient_partial_failure(self):
        token = self.issue((A, B))
        self.deliver(token, A)
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TRIGGER fail_b BEFORE INSERT ON mailbox_entries WHEN NEW.mailbox_id = '" +
                       B.split("@")[0] + "' BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END")
        b_result = self.deliver(token, B, check=False)
        self.assertEqual((b_result.returncode, b_result.stdout), (75, b''))
        self.assertEqual(len(self.rows()), 1)
        with sqlite3.connect(self.db) as db:
            db.execute('DROP TRIGGER fail_b')
        self.deliver(token, B)
        self.deliver(token, A)
        self.assertEqual([row[0] for row in self.rows()], ['alice', 'bob'])

    def test_concurrent_issuance_preserves_each_independent_delivery(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            tokens = list(pool.map(lambda _: self.issue(), range(8)))
        self.assertEqual(len(set(tokens)), 8)
        for token in tokens:
            self.deliver(token)
        self.assertEqual(len(self.rows()), 8)
        self.assertEqual({row[2].encode('ascii') for row in self.rows()}, set(tokens))

    def test_concurrent_duplicate_delivery_is_one_receipt(self):
        token = self.issue()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self.deliver(token), range(8)))
        self.assertEqual(len(self.rows()), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
