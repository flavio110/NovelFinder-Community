"""Thread-safe session state management for NovelFinder.

Addresses ISSUE-005: 108 session state mutations without synchronization.
Provides locking mechanisms for concurrent access to shared session state.
"""

import threading
from typing import Any, Dict, Optional, TypeVar, Callable
from contextlib import contextmanager

T = TypeVar('T')


class SessionStateManager:
    """Thread-safe wrapper for Streamlit session state.

    Streamlit's session state is not inherently thread-safe for complex
    mutations. This manager provides lock-based synchronization.
    """

    def __init__(self, session_state):
        """Initialize SessionStateManager.

        Args:
            session_state: Streamlit's st.session_state object
        """
        self.session_state = session_state
        self._lock = threading.RLock()  # Reentrant lock
        self._key_locks: Dict[str, threading.RLock] = {}
        self._critical_keys = {
            'youtube_url', '_nf_fast_entry_analyze', 'message', 'progress',
            'economic_system_report_final_100', 'system_doctor_report_stable_rc1',
            'gsi_idle_open', '_nf_continuous_learning_last_ensure'
        }

    def _get_key_lock(self, key: str) -> threading.RLock:
        """Get or create lock for specific key.

        Uses RLock (not Lock) so a thread already holding the lock inside
        atomic_transaction()/locked_access() can safely call get()/set() on
        the same key without deadlocking against itself.
        """
        if key not in self._key_locks:
            with self._lock:
                if key not in self._key_locks:
                    self._key_locks[key] = threading.RLock()
        return self._key_locks[key]

    @contextmanager
    def locked_access(self, key: str):
        """Context manager for thread-safe access to specific key.

        Usage:
            with manager.locked_access('my_key'):
                st.session_state['my_key'] = new_value
        """
        key_lock = self._get_key_lock(key)
        key_lock.acquire()
        try:
            yield
        finally:
            key_lock.release()

    def get(self, key: str, default: Any = None) -> Any:
        """Thread-safe get from session state."""
        key_lock = self._get_key_lock(key)
        with key_lock:
            return self.session_state.get(key, default)

    def set(self, key: str, value: Any) -> None:
        """Thread-safe set to session state."""
        key_lock = self._get_key_lock(key)
        with key_lock:
            self.session_state[key] = value

    def update(self, key: str, update_func: Callable[[Any], Any]) -> Any:
        """Thread-safe update with function.

        Args:
            key: Session state key
            update_func: Function to apply to current value

        Returns:
            New value after update
        """
        key_lock = self._get_key_lock(key)
        with key_lock:
            current = self.session_state.get(key)
            new_value = update_func(current)
            self.session_state[key] = new_value
            return new_value

    def increment(self, key: str, delta: int = 1) -> int:
        """Thread-safe increment of numeric value."""
        def _increment(current):
            return (current or 0) + delta
        return self.update(key, _increment)

    def append(self, key: str, item: Any) -> None:
        """Thread-safe append to list in session state."""
        def _append(current):
            if current is None:
                return [item]
            current.append(item)
            return current
        self.update(key, _append)

    def toggle(self, key: str) -> bool:
        """Thread-safe toggle of boolean value."""
        def _toggle(current):
            return not (current or False)
        return self.update(key, _toggle)

    @contextmanager
    def atomic_transaction(self, keys: list):
        """Context manager for atomic transaction on multiple keys.

        Usage:
            with manager.atomic_transaction(['key1', 'key2']):
                st.session_state['key1'] = value1
                st.session_state['key2'] = value2
                # Both updates happen atomically
        """
        locks = [self._get_key_lock(key) for key in keys]
        # Acquire locks in consistent order to prevent deadlock
        for lock in sorted(locks, key=id):
            lock.acquire()
        try:
            yield
        finally:
            for lock in reversed(sorted(locks, key=id)):
                lock.release()

    def clear_key(self, key: str) -> None:
        """Thread-safe clear/delete of key."""
        key_lock = self._get_key_lock(key)
        with key_lock:
            if key in self.session_state:
                del self.session_state[key]

    def get_all_keys(self) -> list:
        """Get list of all keys in session state."""
        with self._lock:
            return list(self.session_state.keys())

    def is_critical_key(self, key: str) -> bool:
        """Check if key is in critical set requiring synchronization."""
        return key in self._critical_keys

    def __repr__(self) -> str:
        return (f"SessionStateManager("
                f"keys={len(self.get_all_keys())}, "
                f"critical_keys={len(self._critical_keys)})")
