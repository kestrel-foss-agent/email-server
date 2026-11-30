"""Regression checks for counting SMTP attempts and IMAP observations."""
import unittest
from unittest.mock import Mock

from burner_worker import measure
from concurrent_mail import fetch_message_ids


class MailCounts(unittest.TestCase):
    def setUp(self):
        self.attempts = [dict(id=str(i), account=('alice', 'bob')[i % 2], start=1, accepted=2)
                         for i in range(100)]
        self.copies = [dict(id=row['id'], account=row['account'], visible=3, present=True)
                       for row in self.attempts]
        self.evidence = dict(attempts=self.attempts, copies=self.copies, finished=5, queue_empty=True)

    def test_baseline(self):
        self.copies[0]['visible'] = 1.9
        counts, events = measure(self.evidence)
        self.assertTrue(counts['passed'])
        latency = [end - start for op, _, start, end, error in events if op == 'imap_visibility']
        self.assertEqual(latency, [0] + [1] * 99)

    def test_faults_cannot_cancel_each_other(self):
        self.copies.pop()                              # Accepted, absent everywhere
        self.copies[0]['account'] = 'bob'               # Present only in the wrong inbox
        self.copies.extend([dict(self.copies[1]), dict(self.copies[1], account='alice')])
        self.attempts[2].pop('accepted')                # A refused send still appeared
        self.attempts[2].update(end=2, error='refused')
        counts, events = measure(self.evidence)
        self.assertEqual(counts, dict(sent=100, accepted=99, delivered=97, missing=2,
                                      duplicate=2, wrong_inbox=2, unexpected=1,
                                      delivered_by_inbox={'alice': 48, 'bob': 49},
                                      queue_empty=True, passed=False))
        self.assertEqual([e[0] for e in events if e[-1]],
                         ['smtp_send', 'imap_visibility', 'imap_visibility', 'mail_integrity'])

    def test_queue_must_drain(self):
        self.evidence['queue_empty'] = False
        self.assertFalse(measure(self.evidence)[0]['passed'])

    def test_visibility_before_final_scan_is_insufficient(self):
        self.copies[0]['present'] = False
        counts, _ = measure(self.evidence)
        self.assertEqual((counts['delivered'], counts['missing'], counts['passed']), (99, 1, False))


class HeaderBatch(unittest.TestCase):
    def test_no_unseen_uids(self):
        imap = Mock()
        self.assertEqual(fetch_message_ids(imap, []), {})
        imap.uid.assert_not_called()

    def test_returned_uid_not_response_order_identifies_message(self):
        imap = Mock()
        imap.uid.return_value = ('OK', [
            (b'3 (UID 30 BODY[HEADER.FIELDS (MESSAGE-ID)] {31}', b'Message-ID: <thirty@test>\r\n\r\n'),
            b')',
            (b'1 (BODY[HEADER.FIELDS (MESSAGE-ID)] {28}', b'Message-ID: <five@test>\r\n\r\n'),
            b' UID 5)',
        ])
        self.assertEqual(fetch_message_ids(imap, [b'5', b'30']),
                         {b'5': '<five@test>', b'30': '<thirty@test>'})
        imap.uid.assert_called_once_with('FETCH', b'5,30', '(UID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])')

    def test_batch_size_is_capped_at_sixteen(self):
        imap = Mock()

        def response(_operation, sequence, _fields):
            rows = []
            for uid in sequence.split(b','):
                header = b'Message-ID: <' + uid + b'@test>\r\n\r\n'
                rows.extend([(b'1 (UID ' + uid, header), b')'])
            return 'OK', rows

        imap.uid.side_effect = response
        uids = [str(i).encode() for i in range(1, 18)]
        result = fetch_message_ids(imap, uids)
        self.assertEqual(result[b'17'], '<17@test>')
        self.assertEqual(set(result), set(uids))
        self.assertEqual([call.args[1].split(b',') for call in imap.uid.call_args_list],
                         [uids[:16], uids[16:]])

    def test_missing_requested_header_is_not_counted(self):
        imap = Mock()
        imap.uid.return_value = ('OK', [None])
        with self.assertRaisesRegex(RuntimeError, 'did not return every requested header'):
            fetch_message_ids(imap, [b'5'])


if __name__ == '__main__':
    unittest.main()
