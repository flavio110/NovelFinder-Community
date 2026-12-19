"""Reconcile durable queue ACKs with the work index; never apply code.

Existing transaction seals are verified, not extended. A historical reviewed
candidate or hash-only commit cannot close a productive work item.
"""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json


def _inside(base, value):
    path = Path(value).resolve()
    path.relative_to(base.resolve())
    return path


def reconcile_completed_ack(root, store, ack_path):
    from .transactional_safe_apply_a1530823 import _journal_content_digest_sha256

    root = Path(root).resolve()
    try:
        ack_path = _inside(root / 'data/work_control/codex_solo_queue/completed', ack_path)
        ack = json.loads(ack_path.read_text(encoding='utf-8-sig'))
        if ack.get('queue_state') != 'completed' or ack.get('requested_action') != 'review_validated_candidate':
            return {'status': 'NOT_PRODUCTIVE_ACK'}
        promotion = (ack.get('result') or {}).get('promotion') or {}
        review = promotion.get('review') or {}
        transaction = review.get('transactional_apply') or {}
        work_id = str(ack.get('work_id') or '')
        if not work_id or promotion.get('committed') is not True or transaction.get('status') != 'TRANSACTIONAL_APPLY_COMMITTED':
            return {'status': 'COMMIT_NOT_PROVEN'}
        if promotion.get('work_id') != work_id or review.get('work_id') != work_id:
            return {'status': 'WORK_ID_MISMATCH'}
        journal_path = _inside(root / 'data/diagnostics/transactional_safe_apply', transaction['journal'])
        journal = json.loads(journal_path.read_text(encoding='utf-8-sig'))
        seal = journal.get('_novelfinder_journal_seal') or {}
        if seal.get('sha256', '').upper() != _journal_content_digest_sha256(journal).upper():
            return {'status': 'JOURNAL_SEAL_INVALID'}
        tx_id = str(transaction.get('tx_id') or '')
        if not tx_id or journal.get('tx_id') != tx_id or journal.get('status') != 'COMMITTED':
            return {'status': 'JOURNAL_COMMIT_MISMATCH'}
        validation = journal.get('validation') or {}
        if (validation.get('passed') is not True or validation.get('kind') != 'required_functional_tests'
                or int(validation.get('executed') or 0) <= 0 or int(validation.get('failures') or 0) != 0):
            return {'status': 'AWAITING_FUNCTIONAL_VALIDATION'}
        receipt_path = _inside(root, ack['receipt'])
        receipt = json.loads(receipt_path.read_text(encoding='utf-8-sig'))
        candidate = _inside(root, ack['candidate'])
        if (receipt.get('work_id') != work_id or Path(journal['candidate_root']).resolve() != candidate
                or receipt.get('candidate_sha256') != journal.get('candidate_sha256')
                or not journal.get('candidate_sha256')):
            return {'status': 'CANDIDATE_RECEIPT_MISMATCH'}
        for rel, expected in journal['candidate_sha256'].items():
            live = _inside(root, root / rel)
            if hashlib.sha256(live.read_bytes()).hexdigest().lower() != str(expected).lower():
                return {'status': 'LIVE_CODE_CHANGED'}
        evidence = {'tx_id': tx_id, 'ack': str(ack_path), 'journal': str(journal_path),
                    'input_fingerprint': str(ack.get('input_fingerprint') or ''),
                    'source': str(ack.get('source') or ''), 'validation': validation}
        if not evidence['input_fingerprint'] or not evidence['source']:
            return {'status': 'TASK_IDENTITY_INCOMPLETE'}
        now = datetime.now(timezone.utc).isoformat(timespec='seconds')
        with store._connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT * FROM work_items WHERE work_id=?', (work_id,)).fetchone()
            if row is None:
                return {'status': 'WORK_NOT_FOUND'}
            if row['input_fingerprint'] != evidence['input_fingerprint'] or row['source'] != evidence['source']:
                return {'status': 'TASK_INPUT_CHANGED'}
            metadata = json.loads(row['metadata_json'] or '{}')
            previous = metadata.get('_code_completion') or {}
            if row['state'] == 'done' and previous.get('tx_id') == tx_id:
                return {'status': 'ALREADY_RECONCILED', 'work_id': work_id, 'tx_id': tx_id}
            if previous.get('tx_id') == tx_id:
                return {'status': 'COMPLETION_SUPERSEDED'}
            if row['state'] in {'done', 'obsolete', 'cancelled'}:
                return {'status': 'TERMINAL_STATE_PRESERVED'}
            evidence['error_hash'] = str(row['error_hash'] or '')
            metadata['_code_completion'] = evidence
            conn.execute("UPDATE work_items SET state='done',metadata_json=?,updated_at=?,last_action_at=?,terminal_at=? WHERE work_id=?",
                         (json.dumps(metadata), now, now, now, work_id))
            conn.execute('INSERT INTO events(work_id,event_type,payload_json,created_at) VALUES(?,?,?,?)',
                         (work_id, 'code_completion_reconciled', json.dumps(evidence), now))
        return {'status': 'BACKLOG_COMPLETED', 'work_id': work_id, 'tx_id': tx_id}
    except Exception as exc:
        return {'status': 'ACK_RECONCILIATION_DEFERRED', 'error_type': type(exc).__name__}


def reconcile_completed_queue(root, runtime):
    """Replay ACKs after restart or a DB failure; state/event writes are atomic."""
    counts = {}
    for path in sorted(runtime.queue.completed.glob('*.json')):
        result = reconcile_completed_ack(root, runtime.supervisor.store, path)
        status = result['status']
        counts[status] = counts.get(status, 0) + 1
    return counts
