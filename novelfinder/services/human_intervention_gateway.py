"""Renders a banner when an autonomous action is waiting on human approval,
and the local, per-root store that backs it.

No autonomous-agent queue has been ported yet, so there is never anything
pending — this safely renders nothing rather than raising.

HumanInterventionGateway is the store several "autonomous engineering"
modules (none of them reached by app.py) use for two things: (1) a small
profile of non-secret facts a human already entered (e.g. their real
"primary_email"), read back via best_known_value(secret=False) or
profile(); and (2) per-provider generated secrets (e.g. a signup
password), read/written via best_known_value(secret=True)/save_secret().
request()/pending() let a caller register something that genuinely needs a
human decision (accepting a provider's terms, solving a CAPTCHA) instead of
assuming one; nothing currently resolves a pending request, which is the
safe default — a required=True gate stays blocked until something explicit
does.

Secrets are protected at rest the same way api_credentials.py protects API
keys: DPAPI (CryptProtectData, bound to the current Windows user) when
available, otherwise the file is owner-only (0600) and this store is not
presented as equivalent to DPAPI. This module keeps its own small
DPAPI helper (and its own entropy) instead of importing api_credentials.py's
private one: a different, dynamically-keyed (provider, field_name) store,
not the fixed named-key API registry that module owns.
"""
from __future__ import annotations

import base64
import json
import os
import re
import secrets as _secrets
import stat
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

VERSION = "1.0-human-intervention-gateway"

_FORMAT = "novelfinder-human-gateway-1"
_ENTROPY = b"NovelFinder human intervention gateway v1"
_STATE_FILENAME = "state.json"
_lock = threading.RLock()
_selftest_passed: Optional[bool] = None


def render_human_intervention_gateway(st, project_root: Path) -> None:
    return None


# ── DPAPI (Windows), guarded — mirrors api_credentials.py's proven pattern ──

def _dpapi_available() -> bool:
    return sys.platform == "win32"


def _dpapi_call(function_name: str, data: bytes) -> bytes:
    import ctypes
    from ctypes import wintypes

    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = getattr(crypt32, function_name)
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    def blob(payload: bytes) -> tuple[Any, Any]:
        buffer = ctypes.create_string_buffer(payload, len(payload))
        return DataBlob(len(payload), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer

    data_in, keep_data = blob(data)
    entropy, keep_entropy = blob(_ENTROPY)
    data_out = DataBlob()
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN
    if function_name == "CryptProtectData":
        function.argtypes = [ctypes.POINTER(DataBlob), wintypes.LPCWSTR, ctypes.POINTER(DataBlob), ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
        ok = function(ctypes.byref(data_in), "NovelFinder", ctypes.byref(entropy), None, None, flags, ctypes.byref(data_out))
    else:
        function.argtypes = [ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.POINTER(DataBlob), ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(DataBlob)]
        ok = function(ctypes.byref(data_in), None, ctypes.byref(entropy), None, None, flags, ctypes.byref(data_out))
    del keep_data, keep_entropy
    if not ok:
        raise OSError(ctypes.get_last_error(), f"{function_name} falhou")
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(data_out.pbData, ctypes.c_void_p))


def _dpapi_protect(data: bytes) -> bytes:
    return _dpapi_call("CryptProtectData", data)


def _dpapi_unprotect(data: bytes) -> bytes:
    return _dpapi_call("CryptUnprotectData", data)


def _protection_mode() -> str:
    return "dpapi-user" if _dpapi_available() else "posix-0600"


def _ensure_protection_works() -> None:
    """Round-trip a random value through DPAPI once per process before any
    secret is written; on failure the secret is not stored (never falls
    back to writing it in clear)."""
    global _selftest_passed
    if not _dpapi_available():
        return
    if _selftest_passed is None:
        probe = _secrets.token_bytes(32)
        try:
            _selftest_passed = _dpapi_unprotect(_dpapi_protect(probe)) == probe
        except Exception:
            _selftest_passed = False
    if not _selftest_passed:
        raise RuntimeError(
            "A proteção DPAPI do Windows não funcionou nesta sessão; o segredo não foi salvo "
            "(ele nunca é gravado em texto simples)."
        )


def _encode_secret(value: str) -> dict[str, str]:
    if _dpapi_available():
        _ensure_protection_works()
        return {"dpapi": base64.b64encode(_dpapi_protect(value.encode("utf-8"))).decode("ascii")}
    return {"value": value}


def _decode_secret(entry: Any) -> str:
    """The secret, or "" when absent or it exists but cannot be recovered
    here (a DPAPI blob from another Windows user/machine)."""
    if not isinstance(entry, dict):
        return ""
    if "dpapi" in entry:
        if not _dpapi_available():
            return ""
        try:
            return _dpapi_unprotect(base64.b64decode(str(entry["dpapi"]))).decode("utf-8")
        except Exception:
            return ""
    value = entry.get("value")
    return value if isinstance(value, str) else ""


# ── free functions used directly by callers ─────────────────────────────────

def generate_password(length: int = 24) -> str:
    """A fresh random password for a new provider signup. Never reused,
    never derived from anything guessable; includes at least one of each
    common character class so it clears typical site complexity rules."""
    length = max(16, int(length))
    lower, upper, digits = "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ", "0123456789"
    symbols = "!@#$%^&*()-_=+"
    required = [_secrets.choice(lower), _secrets.choice(upper), _secrets.choice(digits), _secrets.choice(symbols)]
    pool = lower + upper + digits + symbols
    chars = required + [_secrets.choice(pool) for _ in range(length - len(required))]
    _secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def provider_alias(primary_email: str, provider: str) -> str:
    """A per-provider alias of an already-known real address, using
    standard '+' sub-addressing (RFC 5233) — mail still arrives at the same
    real mailbox on any provider that supports it (Gmail, Outlook/Microsoft
    365, ProtonMail, FastMail...). Never fabricates a new address: if
    primary_email is not a plausible local@domain, returns "" instead of
    guessing."""
    match = re.match(r"^([^@\s]+)@([^@\s]+)$", str(primary_email or "").strip())
    if not match:
        return ""
    local, domain = match.groups()
    slug = re.sub(r"[^a-z0-9]+", "", str(provider or "").strip().casefold()) or "provider"
    return f"{local}+{slug}@{domain}"


def _new_request_id() -> str:
    return "req_" + _secrets.token_hex(12)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ── the gateway itself ───────────────────────────────────────────────────────

class HumanInterventionGateway:
    """Local, per-root store for the human-approval profile/secrets/pending
    requests described in the module docstring. All reads/writes go through
    a single JSON file under ``<root>/data/human_intervention_gateway/``."""

    def __init__(self, root: Path | str) -> None:
        self.root = Path(root)
        self._state_path = self.root / "data" / "human_intervention_gateway" / _STATE_FILENAME

    def _load(self) -> dict[str, Any]:
        empty = {"format": _FORMAT, "profile": {}, "secrets": {}, "requests": {}}
        if not self._state_path.exists():
            return empty
        try:
            raw = json.loads(self._state_path.read_text(encoding="utf-8-sig"))
        except Exception:
            return empty
        if not isinstance(raw, dict):
            return empty
        raw.setdefault("profile", {})
        raw.setdefault("secrets", {})
        raw.setdefault("requests", {})
        return raw

    def _save(self, state: dict[str, Any]) -> None:
        state["format"] = _FORMAT
        path = self._state_path
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, temporary = tempfile.mkstemp(prefix=_STATE_FILENAME + ".", suffix=".tmp", dir=str(path.parent))
        try:
            try:
                os.chmod(temporary, stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(state, stream, indent=2, ensure_ascii=False)
                stream.flush()
                os.fsync(stream.fileno())
            from novelfinder.services.safe_io import atomic_replace_file

            atomic_replace_file(Path(temporary), path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)

    @staticmethod
    def _key(provider: str, field_name: str) -> str:
        return f"{str(provider or '').strip()}|{str(field_name or '').strip()}"

    def profile(self) -> dict[str, Any]:
        """Non-secret, provider-agnostic facts a human already entered
        (e.g. "primary_email"). Empty on a fresh install — nothing here
        invents or promotes a value on its own."""
        with _lock:
            return {"values": dict(self._load().get("profile") or {})}

    def best_known_value(self, *, provider: str, field_name: str, secret: bool) -> str:
        """"" when nothing is known, never a placeholder. secret=True looks
        up a per-provider generated secret (save_secret); secret=False looks
        up the shared profile by field_name — a real identity fact such as
        an email address is the same across providers, so it is not saved
        per provider, only aliased per provider by provider_alias()."""
        with _lock:
            state = self._load()
            if secret:
                return _decode_secret((state.get("secrets") or {}).get(self._key(provider, field_name)))
            value = (state.get("profile") or {}).get(str(field_name or "").strip())
            return value if isinstance(value, str) else ""

    def load_secret(self, provider: str, field_name: str) -> str:
        """Read one previously saved provider secret; never generate a value."""
        return self.best_known_value(provider=provider, field_name=field_name, secret=True)

    def save_secret(self, provider: str, field_name: str, value: str) -> None:
        with _lock:
            state = self._load()
            secrets_map = dict(state.get("secrets") or {})
            secrets_map[self._key(provider, field_name)] = _encode_secret(str(value or ""))
            state["secrets"] = secrets_map
            self._save(state)

    def request(
        self,
        *,
        provider: str,
        resource_id: str,
        field_name: str,
        field_type: str,
        prompt: str,
        reason: str,
        required: bool = True,
        reusable: bool = False,
    ) -> str:
        """Register something that needs an explicit human decision.
        reusable=True: a previously *resolved* request for the same
        (provider, field_name) satisfies this one too (its request_id is
        returned) — for a decision meant to be remembered, not re-asked.
        reusable=False (e.g. a terms-acceptance gate meant to be re-confirmed
        every time): only collapses with an existing still-*pending* request
        for the same (provider, field_name, resource_id), so repeated calls
        don't pile up duplicate entries while the human hasn't acted yet."""
        with _lock:
            state = self._load()
            requests_map = dict(state.get("requests") or {})
            provider, field_name, resource_id = str(provider or ""), str(field_name or ""), str(resource_id or "")
            if reusable:
                for existing_id, item in requests_map.items():
                    if item.get("status") == "resolved" and item.get("provider") == provider \
                            and item.get("field_name") == field_name:
                        return existing_id
            for existing_id, item in requests_map.items():
                if item.get("status") == "pending" and item.get("provider") == provider \
                        and item.get("field_name") == field_name and item.get("resource_id") == resource_id:
                    return existing_id
            request_id = _new_request_id()
            requests_map[request_id] = {
                "request_id": request_id,
                "provider": provider,
                "resource_id": resource_id,
                "field_name": field_name,
                "field_type": str(field_type or ""),
                "prompt": str(prompt or ""),
                "reason": str(reason or ""),
                "required": bool(required),
                "reusable": bool(reusable),
                "status": "pending",
                "created_at": _utc_now(),
                "resolved_at": "",
            }
            state["requests"] = requests_map
            self._save(state)
            return request_id

    def pending(self) -> list[dict[str, Any]]:
        """Every request still waiting on a human decision. Nothing in this
        codebase resolves one yet, so a required=True request stays
        blocking — the safe default — until something explicit does."""
        with _lock:
            requests_map = self._load().get("requests") or {}
            return [dict(item) for item in requests_map.values() if item.get("status") == "pending"]
