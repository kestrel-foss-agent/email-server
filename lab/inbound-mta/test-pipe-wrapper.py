#!/usr/bin/env python3
"""Local SQLite tests of the lab fault seam; no Postfix or Milter wire claim."""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import intake_fixture as intake

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader('pipe_delivery', str(HERE / 'pipe-delivery'))
spec = importlib.util.spec_from_loader(loader.name, loader)
pipe = importlib.util.module_from_spec(spec)
loader.exec_module(pipe)
spec = importlib.util.spec_from_file_location('postfix_lab', HERE / 'test-postfix.py')
lab = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab)
A, B = lab.A, lab.B


class PipeWrapperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        (self.base / 'faults').mkdir()
        self.config = self.base / 'store.json'
        self.config.write_text(json.dumps({'engine': 'sqlite', 'path': str(self.base / 'store.sqlite')}))
        fixture = subprocess.run(['perl', str(HERE / 'store-fixture.pl'), str(self.config),
                                  'provision', A, 'alice'], capture_output=True, timeout=15)
        self.assertEqual(fixture.returncode, 0,
                         'Store fixture failed: ' + fixture.stderr.decode(errors='replace'))
        self.ledger = intake.initialize(self.base / 'ledger.sqlite')
        self.token = intake.issue(self.ledger, lab.CONTENT, [A, B])
        self.raw = intake.queue_bytes(self.token, lab.CONTENT)

    def rows(self):
        with sqlite3.connect(self.base / 'store.sqlite') as db:
            return db.execute('SELECT mailbox_id, uid, idempotency_key, received_at '
                              'FROM mailbox_entries ORDER BY mailbox_id, uid').fetchall()

    def event(self):
        return json.loads((self.base / 'events.jsonl').read_text().splitlines()[-1])

    def test_postfix_entrypoint_selects_fixed_image_runtime(self):
        # This tests runtime selection, not Store custody. Real Store tests
        # below use the runner's Perl; the Docker job tests the fixed image path.
        def observe_attempt(base, address, raw):
            self.assertEqual(pipe.os.environ['PATH'], '/usr/local/bin:/usr/bin:/bin')
            self.assertEqual((base, address, raw), (Path('/lab/intake'), A, self.raw))
            return 0

        with tempfile.TemporaryFile() as stdin, \
                mock.patch.dict(pipe.os.environ, {'PATH': '/usr/bin:/bin',
                                                  'OVERNET_INBOUND_MTA_LAB': '1'}), \
                mock.patch.object(pipe.sys, 'argv', ['pipe-delivery', A]), \
                mock.patch.object(pipe.Path, 'is_file', return_value=True), \
                mock.patch.object(pipe.sys, 'stdin', stdin), \
                mock.patch.object(pipe, 'attempt', side_effect=observe_attempt) as attempt:
            stdin.write(self.raw)
            stdin.seek(0)
            self.assertEqual(pipe.main(), 0)
            attempt.assert_called_once()

    def test_partial_stdin_defers_before_store(self):
        reader, writer = os.pipe()
        with os.fdopen(writer, 'wb', buffering=0) as producer:
            producer.write(b'partial message')
            # Close eventually even if the deadline regresses; don't hang CI.
            watchdog = threading.Timer(2, producer.close)
            watchdog.start()
            try:
                with os.fdopen(reader, 'rb') as stdin, \
                        mock.patch.dict(pipe.os.environ, {'OVERNET_INBOUND_MTA_LAB': '1'}), \
                        mock.patch.object(pipe.sys, 'argv', ['pipe-delivery', A]), \
                        mock.patch.object(pipe.Path, 'is_file', return_value=True), \
                        mock.patch.object(pipe.sys, 'stdin', stdin), \
                        mock.patch.object(pipe, 'attempt') as attempt, \
                        mock.patch.object(pipe, 'INPUT_TIMEOUT', 0.1):
                    started = time.monotonic()
                    self.assertEqual(pipe.main(), 75)
                    self.assertGreaterEqual(time.monotonic() - started, 0.08)
                    self.assertLess(time.monotonic() - started, 2)
                    attempt.assert_not_called()
            finally:
                watchdog.cancel()
                watchdog.join()
        self.assertEqual(self.rows(), [])

    def test_queue_reader_enforces_exact_maximum(self):
        with tempfile.TemporaryFile() as stdin:
            content = b'x' * pipe.MAX_QUEUE_BYTES
            stdin.write(content)
            stdin.seek(0)
            self.assertEqual(pipe.read_queue_input(stdin.fileno(), 1), content)
            stdin.seek(0, os.SEEK_END)
            stdin.write(b'x')
            stdin.seek(0)
            with self.assertRaisesRegex(ValueError, 'exceeds size'):
                pipe.read_queue_input(stdin.fileno(), 1)

    def test_imported_attempt_preserves_runner_path(self):
        before = pipe.os.environ.get('PATH')
        self.assertEqual(pipe.attempt(self.base, A, self.raw), 0)
        self.assertEqual(pipe.os.environ.get('PATH'), before)
        self.assertEqual(len(self.rows()), 1)

    def test_normal_and_replay_acknowledgements(self):
        self.assertEqual(pipe.attempt(self.base, A, self.raw), 0)
        before = self.rows()
        self.assertEqual(pipe.attempt(self.base, A, self.raw), 0)
        self.assertEqual(self.rows(), before)
        self.assertEqual(before, [('alice', 1, self.token.decode('ascii'), 1700000000)])
        self.assertEqual(self.event()['outcome'], 'acknowledged')
        self.assertEqual(self.event()['message_sha256'], hashlib.sha256(lab.CONTENT).hexdigest())

    def test_lost_pipe_ack_retries_real_store_without_duplicate(self):
        fault = self.base / 'faults' / 'after-alice'
        fault.touch()
        for _ in range(2):
            self.assertEqual(pipe.attempt(self.base, A, self.raw), 75)
            self.assertEqual(self.event()['outcome'], 'committed_ack_lost')
        self.assertEqual(len(self.rows()), 1)
        fault.unlink()
        self.assertEqual(pipe.attempt(self.base, A, self.raw), 0)
        self.assertEqual(len(self.rows()), 1)

    def test_before_and_altered_bytes_cannot_acknowledge(self):
        for mode, outcome in [('before', 'blocked_before_store'), ('alter', 'deferred')]:
            fault = self.base / 'faults' / (mode + '-alice')
            fault.touch()
            self.assertEqual(pipe.attempt(self.base, A, self.raw), 75)
            self.assertEqual(self.event()['outcome'], outcome)
            self.assertEqual(self.rows(), [])
            fault.unlink()

    def test_unknown_route_and_missing_binding_cannot_acknowledge(self):
        self.assertEqual(pipe.attempt(self.base, B, self.raw), 75)
        self.assertEqual(self.event()['outcome'], 'deferred')
        (self.base / 'ledger.sqlite').rename(self.base / 'saved.sqlite')
        self.assertEqual(pipe.attempt(self.base, A, self.raw), 75)
        self.assertEqual(self.rows(), [])
        self.assertFalse((self.base / 'ledger.sqlite').exists())

    def test_invalid_input_and_unlisted_wrapper_recipient_fail_closed(self):
        self.assertEqual(pipe.attempt(self.base, A, b'invalid'), 75)
        self.assertEqual(self.event()['outcome'], 'deferred')
        self.assertEqual(pipe.attempt(self.base, 'no@external.invalid', self.raw), 75)
        self.assertEqual(self.rows(), [])

    def test_pickup_extra_received_cannot_recover_old_binding(self):
        self.assertEqual(pipe.attempt(self.base, A, self.raw), 0)
        before = self.rows()
        requeued = b'Received: by pickup.reference.invalid id REQUEUED\r\n' + self.raw
        self.assertEqual(pipe.attempt(self.base, A, requeued), 75)
        self.assertEqual(self.event()['outcome'], 'deferred')
        self.assertEqual(self.event()['token'], self.token.decode('ascii'))
        self.assertEqual(self.rows(), before)

    def test_main_without_lab_authorization_fails_closed(self):
        with mock.patch.dict(pipe.os.environ, {}, clear=True):
            self.assertEqual(pipe.main(), 75)


class QueueObservationTests(unittest.TestCase):
    def row(self, identifier='ABC1', size=42):
        return {'queue_id': identifier, 'sender': '', 'arrival_time': 1,
                'message_size': size, 'recipients': [{'address': A}]}

    def observe(self, rows):
        output = b'\n'.join(json.dumps(row).encode() for row in rows)
        with mock.patch.object(lab, 'control', return_value=output):
            return lab.queue_rows()

    def test_duplicate_scan_is_one_identity(self):
        self.assertEqual(len(self.observe([self.row(), self.row()])), 1)

    def test_conflicting_duplicate_fails(self):
        with self.assertRaises(AssertionError):
            self.observe([self.row(), self.row(size=43)])

    def test_different_ids_never_deduplicate(self):
        self.assertEqual(len(self.observe([self.row(), self.row('ABC2')])), 2)

    def test_requeue_allows_only_same_replacement_across_polls(self):
        original = {'old': self.row('old')}
        a = {'A': self.row('A')}
        observer = lab.RequeueObservation('old')
        self.assertIsNone(observer.observe(original))
        self.assertIsNone(observer.observe({**original, **a}))
        self.assertIsNone(observer.observe({}))
        self.assertIsNone(observer.observe(original))
        self.assertEqual(observer.observe(a), a)

    def test_requeue_different_later_replacement_fails(self):
        observer = lab.RequeueObservation('old')
        self.assertIsNone(observer.observe({'old': self.row('old'), 'A': self.row('A')}))
        self.assertIsNone(observer.observe({}))
        with self.assertRaisesRegex(AssertionError, 'ID changed'):
            observer.observe({'B': self.row('B')})

    def test_requeue_two_replacements_in_one_scan_fail(self):
        observer = lab.RequeueObservation('old')
        with self.assertRaisesRegex(AssertionError, 'extra queue IDs'):
            observer.observe({'old': self.row('old'), 'A': self.row('A'), 'B': self.row('B')})

    def test_incomplete_scan_cannot_finish_before_store_receipt(self):
        with mock.patch.object(lab, 'snapshot', return_value={'mailboxes': {}}), \
                mock.patch.object(lab, 'queue_rows', return_value={}):
            self.assertFalse(lab.drained({'alice': 1}))


if __name__ == '__main__':
    unittest.main(verbosity=2)
