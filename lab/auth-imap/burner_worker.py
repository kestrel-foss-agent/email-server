"""Translate the isolated mail lab's observations into Burner v1 metric events."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import socket
import subprocess


def measure(evidence):
    attempts = evidence['attempts']
    copies = defaultdict(list)
    for copy in evidence['copies']:
        copies[copy['id']].append(copy)
    accepted = {msg['id']: msg for msg in attempts if 'accepted' in msg}
    if len({msg['id'] for msg in attempts}) != len(attempts):
        raise ValueError('sender reused a Message-ID')
    counts = dict(sent=len(attempts), accepted=len(accepted), delivered=0, missing=0,
                  duplicate=sum(len(group) - 1 for group in copies.values()),
                  wrong_inbox=0, unexpected=0)
    by_inbox = Counter(alice=0, bob=0)
    events = []
    for msg in attempts:
        events.append(('smtp_send', msg['id'], msg['start'], msg.get('accepted', msg.get('end')),
                       msg.get('error')))
    for ident, group in copies.items():
        if ident not in accepted:
            counts['unexpected'] += len(group)
        else:
            counts['wrong_inbox'] += sum(copy['account'] != accepted[ident]['account'] for copy in group)
    for ident, msg in accepted.items():
        observed = [copy['visible'] for copy in copies[ident]
                    if copy['account'] == msg['account'] and copy['present']]
        if observed:
            counts['delivered'] += 1
            by_inbox[msg['account']] += 1
            # A client can see its message before the sending thread receives the SMTP 250.
            end = max(msg['accepted'], min(observed))
        else:
            counts['missing'] += 1
            end = evidence['finished']
        events.append(('imap_visibility', ident, msg['accepted'], end, None if observed else 'missing'))
    passed = (counts == dict(sent=100, accepted=100, delivered=100, missing=0, duplicate=0,
                             wrong_inbox=0, unexpected=0)
              and by_inbox == {'alice': 50, 'bob': 50} and evidence['queue_empty'])
    events.append(('mail_integrity', None, evidence['finished'], evidence['finished'],
                   None if passed else 'mail counts or final queue state failed'))
    return dict(**counts, delivered_by_inbox=dict(by_inbox), queue_empty=evidence['queue_empty'],
                passed=passed), events


def utc(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def main():
    worker = json.loads(Path(os.environ['OVERNET_BURNER_WORKER_INPUT']).read_text())
    root = Path(worker['run_dir'])
    name = (root / 'mail-container').read_text().strip()
    command = ['docker', 'exec', name, '/usr/bin/python3', '/src/lab/auth-imap/concurrent_mail.py', 'run']
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        if process.stdout.readline().strip() != 'ready':
            raise RuntimeError('mail workload did not become ready')
        (root / worker['ready_file']).touch()
        output, _ = process.communicate()
        if process.returncode:
            raise RuntimeError(f'mail workload exited with status {process.returncode}')
    evidence = json.loads(output)
    counts, events = measure(evidence)
    common = dict(metric_version=1, run_id=worker['run_id'], worker_id=worker['worker_id'],
                  host=socket.gethostname(), role=worker['role'], phase='main')
    offset = evidence['utc_offset']
    with (root / worker['metric_stream']).open('x') as stream:
        for operation, ident, start, end, error in events:
            event = dict(common, operation=operation, started_at=utc(start + offset),
                         finished_at=utc(end + offset), duration_ms=round((end - start) * 1000, 3),
                         status='error' if error else 'success')
            if ident:
                event['message_id'] = ident
            if error:
                event['error'] = error
            stream.write(json.dumps(event) + '\n')
    path = root / 'artifacts' / 'report-extensions.json'
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps({'mail_delivery': counts}) + '\n')
    temporary.replace(path)


if __name__ == '__main__':
    main()
