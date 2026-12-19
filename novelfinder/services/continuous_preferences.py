"""Preference updates on the existing controller, with an atomic once marker.

Lock order: existing continuous_cycle.lock, then this controller's RLock.
Both acquisitions are nonblocking. The authoritative migration marker and its
settings are committed by one existing _update/atomic_write_json operation.
This coordinates the resident object/cycle, not uncooperative external writers.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import time
from typing import Any

PREFERENCE_VERSION = 'public-free-research-20261201-v2'
_MIGRATIONS_KEY = 'preference_migrations'
_MISSING = object()


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _state_path(controller: Any, root: Path) -> Path | None:
    expected = root / 'data' / 'learning' / 'continuous_learning_state.json'
    try:
        if Path(controller.state_path).resolve() != expected.resolve():
            return None
        if not all(callable(getattr(controller, name, None)) for name in ('configure', 'settings', '_update')):
            return None
        if not callable(controller._lock.acquire) or not callable(controller._lock.release):
            return None
    except (AttributeError, TypeError, OSError):
        return None
    return expected


def _read(path: Path) -> tuple[bytes, dict[str, Any]]:
    raw = path.read_bytes()
    value = json.loads(raw.decode('utf-8-sig'))
    if not isinstance(value, dict) or not isinstance(value.get('settings'), dict):
        raise ValueError('CONTINUOUS_SETTINGS_CONTRACT')
    return raw, value


def _receipt(path: Path, entry: dict[str, Any], state_bytes: bytes) -> bool:
    """Repairable audit copy. It never determines whether to enable a preference."""
    from novelfinder.services.safe_io import atomic_write_json
    try:
        existing = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        existing = {}
    if isinstance(existing, dict) and existing.get('commit_id') == entry.get('commit_id') and existing.get('status') == 'complete':
        return True
    try:
        atomic_write_json(path, {**entry, 'receipt_at': time.time(),
                                'observed_state_sha256_at_receipt': _sha(state_bytes)}, attempts=3)
        return True
    except OSError:
        return False


def _locked_update(controller: Any, project_root: Path | str, *,
                   desired: dict[str, Any], baseline: dict[str, Any] | None,
                   once: bool) -> dict[str, Any]:
    from filelock import FileLock, Timeout
    from novelfinder.services.safe_io import atomic_write_bytes

    root = Path(project_root).resolve()
    path = _state_path(controller, root)
    if path is None:
        return {'status': 'pending_controller_compatibility', 'changed_keys': []}
    lease_path = root / 'data' / 'runtime' / 'continuous_cycle.lock'
    audit_path = root / 'data' / 'runtime' / (PREFERENCE_VERSION + '.json')
    try:
        lease_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {'status': 'pending_persistence', 'changed_keys': [], 'error_type': type(exc).__name__}
    cycle_lease = FileLock(str(lease_path), timeout=0)
    try:
        cycle_lease.acquire()
    except (Timeout, OSError):
        return {'status': 'pending_cycle_busy', 'changed_keys': []}
    acquired_controller = False
    try:
        acquired_controller = controller._lock.acquire(blocking=False)
        if not acquired_controller:
            return {'status': 'pending_controller_busy', 'changed_keys': []}
        if not controller._lock.acquire(blocking=False):
            return {'status': 'pending_reentrant_lock', 'changed_keys': []}
        controller._lock.release()
        try:
            before_bytes, before = _read(path)
        except (OSError, ValueError, UnicodeError):
            return {'status': 'pending_valid_settings', 'changed_keys': []}
        current = dict(before['settings'])
        history = before.get(_MIGRATIONS_KEY, {})
        if not isinstance(history, dict):
            if once:
                return {'status': 'pending_migration_contract', 'changed_keys': []}
            history = {}  # A metadata problem must not prevent a UI opt-out.
        recorded = history.get(PREFERENCE_VERSION)
        if once and recorded is not None:
            if (not isinstance(recorded, dict) or recorded.get('status') != 'complete'
                    or recorded.get('version') != PREFERENCE_VERSION or not recorded.get('commit_id')):
                return {'status': 'pending_migration_contract', 'changed_keys': []}
            # A user may have turned web off since the atomic commit. Never
            # reapply the preference. Only repair a missing audit copy.
            audit_ok = _receipt(audit_path, recorded, before_bytes)
            return {'status': 'already_recorded', 'changed_keys': [], 'settings': current,
                    'receipt_confirmed': audit_ok, 'marker': str(audit_path)}
        if once and current.get('enabled') is not True:
            return {'status': 'disabled_choice_preserved', 'changed_keys': [], 'settings': current}
        delta = {key: value for key, value in desired.items()
                 if baseline is None or baseline.get(key, _MISSING) != value}
        updated = {**current, **delta}
        changed = sorted(key for key in delta if current.get(key, _MISSING) != updated[key])
        entry: dict[str, Any] | None = None
        next_history = history
        if once:
            stamp = str(time.time_ns())
            backup = root / 'data' / 'backups' / 'continuous_preferences' / ('before-public-web-' + stamp + '.json')
            try:
                atomic_write_bytes(backup, before_bytes, attempts=3)
            except OSError as exc:
                return {'status': 'pending_persistence', 'changed_keys': [], 'error_type': type(exc).__name__}
            entry = {
                'version': PREFERENCE_VERSION, 'status': 'complete',
                'commit_id': str(os.getpid()) + '-' + stamp, 'at': time.time(), 'pid': os.getpid(),
                'backup_path': str(backup), 'before_sha256': _sha(before_bytes),
                'changed_keys': changed, 'selected_preferences': dict(desired),
                'controller_implementation': str(getattr(controller, 'implementation_version', '')),
                'scope': 'same resident controller RLock and existing continuous cycle lease',
                'wake_called': False, 'controller_created': False,
                'research_called': False, 'inference_called': False,
            }
            next_history = {**history, PREFERENCE_VERSION: entry}
        try:
            if once:
                # The existing state API atomically writes BOTH settings and
                # their complete marker. No forced retry can undo a later opt-out.
                if controller._update({'settings': updated, _MIGRATIONS_KEY: next_history}) is not True:
                    raise ValueError('CONTINUOUS_ATOMIC_UPDATE_NOT_CONFIRMED')
            elif changed:
                controller.configure(updated)
            after_bytes, after = _read(path)
            if after.get('settings') != updated:
                raise ValueError('CONTINUOUS_SETTINGS_WRITE_NOT_CONFIRMED')
            expected_other = {key: value for key, value in before.items() if key != 'settings'}
            if once:
                expected_other[_MIGRATIONS_KEY] = next_history
            if {key: value for key, value in after.items() if key != 'settings'} != expected_other:
                raise ValueError('CONTINUOUS_SETTINGS_OTHER_FIELDS_CHANGED')
        except Exception as exc:
            # No separate marker is created on failure. The next attempt reads
            # the atomic state to decide whether the commit happened.
            return {'status': 'write_unconfirmed', 'changed_keys': [], 'error_type': type(exc).__name__}
        audit_ok = _receipt(audit_path, entry, after_bytes) if entry is not None else True
        return {'status': ('applied' if changed else 'unchanged') if audit_ok else 'applied_receipt_pending',
                'changed_keys': changed, 'settings': dict(after['settings']),
                'receipt_confirmed': audit_ok, 'marker': str(audit_path) if once else None}
    finally:
        if acquired_controller:
            controller._lock.release()
        cycle_lease.release()


def apply_public_web_preference_once(controller: Any, project_root: Path | str) -> dict[str, Any]:
    """Apply the authorized preference atomically, without waking the controller."""
    return _locked_update(controller, project_root,
                          desired={'allow_public_web': True, 'allow_api_quotas': False,
                                   'profile': 'balanced'}, baseline=None, once=True)


def save_continuous_ui_delta(controller: Any, project_root: Path | str, *,
                             baseline: dict[str, Any], desired: dict[str, Any]) -> dict[str, Any]:
    """Preserve newer/unknown fields while saving only actual widget changes."""
    return _locked_update(controller, project_root, desired=dict(desired), baseline=dict(baseline), once=False)
