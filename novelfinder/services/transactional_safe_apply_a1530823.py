from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable


VERSION = "A1.13.13A.10.9.15.30.8.2.3"

DEFAULT_ENABLED = False


class TransactionalApplyError(RuntimeError):
    pass


class TransactionalApplyDisabled(
    TransactionalApplyError
):
    pass


class CandidateIntegrityError(
    TransactionalApplyError
):
    pass


class GenerationBaselineDrift(
    TransactionalApplyError
):
    pass


class ApplyLeaseBusy(
    TransactionalApplyError
):
    pass


def _sha256(
    path: Path,
) -> str:

    return hashlib.sha256(
        path.read_bytes()
    ).hexdigest()


def _write_json(
    path: Path,
    payload: dict[str, Any],
) -> None:

    path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    tmp = path.with_suffix(
        path.suffix
        + ".tmp."
        + uuid.uuid4().hex[:8]
    )

    tmp.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )

    os.replace(
        tmp,
        path,
    )


def _atomic_replace_bytes(
    destination: Path,
    data: bytes,
) -> None:

    temp = destination.with_name(
        destination.name
        + ".a1530823.tmp."
        + uuid.uuid4().hex[:8]
    )

    temp.write_bytes(
        data
    )

    os.replace(
        temp,
        destination,
    )



_VALIDATION_TRANSACTION_BINDING_SCHEMA = (
    "novelfinder.validation.transaction-binding.v1"
)


def _validation_transaction_binding_sha256(
    *,
    tx_id: str,
    candidate_root: str,
    generation_baseline_sha256: dict[str, Any],
    candidate_sha256: dict[str, Any],
    before_sha256: dict[str, Any],
    after_sha256: dict[str, Any],
    committed_files: list[str],
    validation: dict[str, Any],
) -> str:

    clean_validation = dict(
        validation
    )

    clean_validation.pop(
        "_novelfinder_transaction_binding",
        None,
    )

    normalized_committed_files = sorted(
        {
            str(
                value
                or ""
            )
            .replace(
                "\\",
                "/",
            )
            .strip()
            for value
            in committed_files
            if str(
                value
                or ""
            ).strip()
        }
    )

    payload = {
        "schema":
            _VALIDATION_TRANSACTION_BINDING_SCHEMA,

        "tx_id":
            str(
                tx_id
                or ""
            ),

        "candidate_root":
            str(
                candidate_root
                or ""
            ),

        "generation_baseline_sha256":
            dict(
                generation_baseline_sha256
                or {}
            ),

        "candidate_sha256":
            dict(
                candidate_sha256
                or {}
            ),

        "before_sha256":
            dict(
                before_sha256
                or {}
            ),

        "after_sha256":
            dict(
                after_sha256
                or {}
            ),

        "committed_files":
            normalized_committed_files,

        "validation":
            clean_validation,
    }

    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(
            ",",
            ":",
        ),
        default=str,
    ).encode(
        "utf-8"
    )

    return (
        hashlib.sha256(
            encoded
        )
        .hexdigest()
        .upper()
    )




_TRANSACTION_DUAL_BINDING_SCHEMA = (
    "novelfinder.transaction-dual-binding.v1"
)


def _transaction_identity_sha256(
    *,
    tx_id: str,
    candidate_root: str,
    target_files: list[str],
    generation_baseline_sha256: dict[str, Any],
    before_sha256: dict[str, Any],
    candidate_sha256: dict[str, Any],
) -> str:

    normalized_targets = sorted(
        {
            str(
                value
                or ""
            )
            .replace(
                "\\",
                "/",
            )
            .strip()
            for value
            in target_files
            if str(
                value
                or ""
            ).strip()
        }
    )

    payload = {
        "schema":
            _TRANSACTION_DUAL_BINDING_SCHEMA,

        "tx_id":
            str(
                tx_id
                or ""
            ),

        "candidate_root":
            str(
                candidate_root
                or ""
            ),

        "target_files":
            normalized_targets,

        "generation_baseline_sha256":
            dict(
                generation_baseline_sha256
                or {}
            ),

        "before_sha256":
            dict(
                before_sha256
                or {}
            ),

        "candidate_sha256":
            dict(
                candidate_sha256
                or {}
            ),
    }

    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(
            ",",
            ":",
        ),
        default=str,
    ).encode(
        "utf-8"
    )

    return (
        hashlib.sha256(
            encoded
        )
        .hexdigest()
        .upper()
    )



_JOURNAL_CONTENT_SEAL_SCHEMA = (
    "novelfinder.transaction-journal-seal.v1"
)


def _journal_content_digest_sha256(
    journal: dict[str, Any],
) -> str:

    canonical = dict(
        journal
    )

    canonical.pop(
        "_novelfinder_journal_seal",
        None,
    )

    encoded = json.dumps(
        canonical,
        ensure_ascii=False,
        sort_keys=True,
        separators=(
            ",",
            ":",
        ),
        default=str,
    ).encode(
        "utf-8"
    )

    return (
        hashlib.sha256(
            encoded
        )
        .hexdigest()
        .upper()
    )


def _seal_transaction_journal(
    journal: dict[str, Any],
) -> dict[str, Any]:

    sealed = dict(
        journal
    )

    sealed.pop(
        "_novelfinder_journal_seal",
        None,
    )

    digest = (
        _journal_content_digest_sha256(
            sealed
        )
    )

    sealed[
        "_novelfinder_journal_seal"
    ] = {
        "schema":
            _JOURNAL_CONTENT_SEAL_SCHEMA,

        "algorithm":
            "SHA-256",

        "sha256":
            digest,
    }

    return sealed



def status() -> dict[str, Any]:

    return {
        "version": VERSION,
        "available": True,
        "enabled": DEFAULT_ENABLED,
        "authority": (
            "a15182_transactional_review_chain"
        ),
        "single_writer_lease": True,
        "candidate_sha256_revalidation": True,
        "validation_transaction_binding": True,
        "durable_journal_content_seal": True,
        "state_journal_dual_binding": True,
        "transaction_identity_cross_digest": True,
        "generation_baseline_compare_and_swap": True,
        "recoverable_backup": True,
        "atomic_replace": True,
        "rollback_verification": True,
        "provider_call": False,
        "model_call": False,
        "network_request": False,
    }


def _acquire_lease(
    lease_path: Path,
) -> str:

    lease_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    token = uuid.uuid4().hex

    try:

        fd = os.open(
            str(
                lease_path
            ),
            os.O_CREAT
            | os.O_EXCL
            | os.O_WRONLY,
        )

    except FileExistsError as exc:

        raise ApplyLeaseBusy(
            "TRANSACTIONAL_APPLY_LEASE_BUSY"
        ) from exc

    try:

        data = (
            json.dumps(
                {
                    "token": token,
                    "pid": os.getpid(),
                    "created_at": (
                        datetime.now(
                            timezone.utc
                        ).isoformat()
                    ),
                },
                indent=2,
            )
            + "\n"
        ).encode(
            "utf-8"
        )

        os.write(
            fd,
            data,
        )

    finally:

        os.close(
            fd
        )

    return token


def _release_lease(
    lease_path: Path,
    token: str,
) -> None:

    if not lease_path.exists():
        return

    try:

        data = json.loads(
            lease_path.read_text(
                encoding="utf-8"
            )
        )

    except Exception:

        data = {}

    if (
        str(
            data.get(
                "token"
            )
            or ""
        )
        != token
    ):

        raise TransactionalApplyError(
            "LEASE_TOKEN_MISMATCH"
        )

    lease_path.unlink(
        missing_ok=True
    )



def _pid_alive(
    pid: int,
) -> bool:

    if int(pid or 0) <= 0:
        return False

    try:

        if os.name == "nt":

            import ctypes
            from ctypes import wintypes

            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259

            kernel32 = ctypes.WinDLL(
                "kernel32",
                use_last_error=True,
            )

            kernel32.OpenProcess.argtypes = (
                wintypes.DWORD,
                wintypes.BOOL,
                wintypes.DWORD,
            )

            kernel32.OpenProcess.restype = (
                wintypes.HANDLE
            )

            kernel32.GetExitCodeProcess.argtypes = (
                wintypes.HANDLE,
                ctypes.POINTER(
                    wintypes.DWORD
                ),
            )

            kernel32.GetExitCodeProcess.restype = (
                wintypes.BOOL
            )

            kernel32.CloseHandle.argtypes = (
                wintypes.HANDLE,
            )

            kernel32.CloseHandle.restype = (
                wintypes.BOOL
            )

            handle = kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION,
                False,
                int(pid),
            )

            if not handle:
                return False

            try:

                exit_code = wintypes.DWORD(
                    0
                )

                ok = (
                    kernel32.GetExitCodeProcess(
                        handle,
                        ctypes.byref(
                            exit_code
                        ),
                    )
                )

                if not ok:
                    return False

                return (
                    int(
                        exit_code.value
                    )
                    ==
                    STILL_ACTIVE
                )

            finally:

                kernel32.CloseHandle(
                    handle
                )

        os.kill(
            int(pid),
            0,
        )

        return True

    except PermissionError:
        return True

    except Exception:
        return False


def recover_stale_lease(
    root: Path,
) -> dict[str, Any]:

    root = Path(
        root
    ).resolve()

    tx_root = (
        root
        / "data"
        / "work_control"
        / "transactional_safe_apply"
    )

    lease_path = (
        tx_root
        / "apply.lock"
    )

    result = {
        "version": VERSION,
        "lease_path": str(
            lease_path
        ),
        "lease_present": (
            lease_path.is_file()
        ),
        "stale": False,
        "removed": False,
        "pid_alive": None,
    }

    if not lease_path.is_file():
        return result

    try:

        payload = json.loads(
            lease_path.read_text(
                encoding="utf-8-sig"
            )
        )

    except Exception:

        payload = {}

    pid = int(
        payload.get(
            "pid"
        )
        or 0
    )

    alive = _pid_alive(
        pid
    )

    result[
        "pid"
    ] = pid

    result[
        "pid_alive"
    ] = alive

    if alive:
        return result

    result[
        "stale"
    ] = True

    lease_path.unlink(
        missing_ok=True
    )

    result[
        "removed"
    ] = (
        not lease_path.exists()
    )

    return result


def recover_incomplete_transactions(
    root: Path,
) -> dict[str, Any]:

    root = Path(
        root
    ).resolve()

    tx_root = (
        root
        / "data"
        / "work_control"
        / "transactional_safe_apply"
    )

    result: dict[str, Any] = {
        "version": VERSION,
        "status": "RECOVERY_SCAN_COMPLETE",
        "scanned": 0,
        "recovered": 0,

        # A15.30.8.2.32.1.2.2.5.7.1
        #
        # Number of incomplete state.json files reconciled from a
        # separately durable and cryptographically consistent
        # COMMITTED journal.
        "commit_reconciled": 0,

        "already_terminal": 0,
        "unrecoverable": 0,
        "transactions": [],
        "idempotent": True,
    }

    stale_lease = recover_stale_lease(
        root
    )

    result[
        "stale_lease"
    ] = stale_lease

    if not tx_root.exists():

        return result

    terminal = {
        "TRANSACTIONAL_APPLY_COMMITTED",
        "TRANSACTIONAL_APPLY_ROLLED_BACK",
        "TRANSACTIONAL_APPLY_BLOCKED",
        "TRANSACTIONAL_APPLY_DISABLED",
        "RECOVERED_AFTER_PROCESS_DEATH",
    }

    for state_path in sorted(
        tx_root.glob(
            "*/state.json"
        )
    ):

        result[
            "scanned"
        ] += 1

        try:

            state = json.loads(
                state_path.read_text(
                    encoding="utf-8-sig"
                )
            )

        except Exception as exc:

            result[
                "unrecoverable"
            ] += 1

            result[
                "transactions"
            ].append({
                "state": str(
                    state_path
                ),
                "status": (
                    "INVALID_STATE_JSON"
                ),
                "error": (
                    f"{type(exc).__name__}:{exc}"
                ),
            })

            continue

        status_value = str(
            state.get(
                "status"
            )
            or ""
        )

        if status_value in terminal:

            result[
                "already_terminal"
            ] += 1

            continue

        # --------------------------------------------------------
        # A15.30.8.2.32.1.2.2.5.7.1
        #
        # Commit journal authority reconciliation.
        #
        # A process can die in the narrow interval:
        #
        #   1. candidate swap completed
        #   2. final hashes verified
        #   3. validation passed
        #   4. COMMITTED journal durably written
        #   5. process dies
        #   6. final state.json write never occurs
        #
        # In that window state.json can still say SWAP_IN_PROGRESS
        # even though the independent durable commit journal already
        # proves that the transaction completed.
        #
        # The old recovery implementation treated every non-terminal
        # state as rollback authority and therefore could undo a valid
        # committed transaction.
        #
        # New rule:
        #
        #   durable COMMITTED journal
        #       + same tx_id
        #       + same target set
        #       + same candidate hashes
        #       + same before hashes
        #       + validation passed
        #       + live hashes equal committed after_sha256
        #
        #   => COMMIT IS AUTHORITATIVE
        #
        # The recovery reconciles state.json forward to
        # TRANSACTIONAL_APPLY_COMMITTED and MUST NOT restore backup.
        #
        # If a COMMITTED journal exists but fails reconciliation,
        # automatic rollback is deliberately blocked. Contradictory
        # durable evidence requires explicit diagnosis rather than a
        # destructive guess.

        tx_id = str(
            state.get(
                "tx_id"
            )
            or ""
        ).strip()

        commit_root = (
            root
            / "data"
            / "diagnostics"
            / "transactional_safe_apply"
        )

        commit_path = (
            commit_root
            / (
                tx_id
                + ".json"
            )
            if tx_id
            else None
        )

        commit_exists = bool(
            commit_path is not None
            and
            commit_path.is_file()
        )

        if commit_exists:

            commit_payload = None
            commit_error = None

            try:

                # A15.30.8.2.32.1.2.2.5.7.1.1
                #
                # transactional_safe_apply_a1530823 has no
                # module-level _read_json helper.
                #
                # Read the already-durable commit journal with
                # the same JSON semantics used elsewhere in this
                # module instead of falling into fail-closed due
                # to NameError.

                commit_payload = json.loads(
                    commit_path.read_text(
                        encoding="utf-8-sig"
                    )
                )

            except Exception as exc:

                commit_error = (
                    f"{type(exc).__name__}:{exc}"
                )

            commit_valid = isinstance(
                commit_payload,
                dict,
            )

            if commit_valid:

                commit_status = str(
                    commit_payload.get(
                        "status"
                    )
                    or ""
                )

                commit_tx_id = str(
                    commit_payload.get(
                        "tx_id"
                    )
                    or ""
                )

                commit_valid = (
                    commit_status
                    ==
                    "COMMITTED"
                    and
                    commit_tx_id
                    ==
                    tx_id
                )

            state_targets = [
                str(value or "").replace(
                    "\\",
                    "/",
                )
                for value in (
                    state.get(
                        "target_files"
                    )
                    or []
                )
                if str(
                    value
                    or ""
                ).strip()
            ]

            commit_targets = [
                str(value or "").replace(
                    "\\",
                    "/",
                )
                for value in (
                    (
                        commit_payload.get(
                            "committed_files"
                        )
                        if isinstance(
                            commit_payload,
                            dict,
                        )
                        else []
                    )
                    or []
                )
                if str(
                    value
                    or ""
                ).strip()
            ]

            state_candidate = (
                state.get(
                    "candidate_sha256"
                )
                if isinstance(
                    state.get(
                        "candidate_sha256"
                    ),
                    dict,
                )
                else {}
            )

            state_before = (
                state.get(
                    "before_sha256"
                )
                if isinstance(
                    state.get(
                        "before_sha256"
                    ),
                    dict,
                )
                else {}
            )

            commit_candidate = (
                commit_payload.get(
                    "candidate_sha256"
                )
                if (
                    isinstance(
                        commit_payload,
                        dict,
                    )
                    and
                    isinstance(
                        commit_payload.get(
                            "candidate_sha256"
                        ),
                        dict,
                    )
                )
                else {}
            )

            commit_before = (
                commit_payload.get(
                    "before_sha256"
                )
                if (
                    isinstance(
                        commit_payload,
                        dict,
                    )
                    and
                    isinstance(
                        commit_payload.get(
                            "before_sha256"
                        ),
                        dict,
                    )
                )
                else {}
            )

            commit_after = (
                commit_payload.get(
                    "after_sha256"
                )
                if (
                    isinstance(
                        commit_payload,
                        dict,
                    )
                    and
                    isinstance(
                        commit_payload.get(
                            "after_sha256"
                        ),
                        dict,
                    )
                )
                else {}
            )

            validation = (
                commit_payload.get(
                    "validation"
                )
                if (
                    isinstance(
                        commit_payload,
                        dict,
                    )
                    and
                    isinstance(
                        commit_payload.get(
                            "validation"
                        ),
                        dict,
                    )
                )
                else {}
            )

            normalized_targets = set(
                state_targets
            )

            if commit_valid:

                commit_valid = bool(
                    normalized_targets
                    and
                    normalized_targets
                    ==
                    set(
                        commit_targets
                    )
                    and
                    normalized_targets
                    ==
                    {
                        str(key or "").replace(
                            "\\",
                            "/",
                        )
                        for key
                        in commit_after
                    }
                    and
                    normalized_targets
                    ==
                    {
                        str(key or "").replace(
                            "\\",
                            "/",
                        )
                        for key
                        in commit_candidate
                    }
                    and
                    normalized_targets
                    ==
                    {
                        str(key or "").replace(
                            "\\",
                            "/",
                        )
                        for key
                        in state_candidate
                    }
                )

            live_commit_hashes = {}
            commit_mismatch = None

            # ------------------------------------------------
            # A15.30.8.2.32.1.2.2.5.16
            #
            # State and durable journal must independently
            # reproduce the same immutable transaction identity.
            #
            # No journal can become forward-recovery authority
            # unless both evidence surfaces agree.
            # ------------------------------------------------

            if commit_valid:

                state_identity = (
                    state.get(
                        "_novelfinder_transaction_identity"
                    )
                    if isinstance(
                        state.get(
                            "_novelfinder_transaction_identity"
                        ),
                        dict,
                    )
                    else {}
                )

                journal_identity = (
                    commit_payload.get(
                        "_novelfinder_transaction_identity"
                    )
                    if (
                        isinstance(
                            commit_payload,
                            dict,
                        )
                        and
                        isinstance(
                            commit_payload.get(
                                "_novelfinder_transaction_identity"
                            ),
                            dict,
                        )
                    )
                    else {}
                )

                state_identity_schema = str(
                    state_identity.get(
                        "schema"
                    )
                    or ""
                )

                state_identity_algorithm = str(
                    state_identity.get(
                        "algorithm"
                    )
                    or ""
                ).upper()

                state_identity_sha256 = str(
                    state_identity.get(
                        "sha256"
                    )
                    or ""
                ).upper()

                journal_identity_schema = str(
                    journal_identity.get(
                        "schema"
                    )
                    or ""
                )

                journal_identity_algorithm = str(
                    journal_identity.get(
                        "algorithm"
                    )
                    or ""
                ).upper()

                journal_identity_sha256 = str(
                    journal_identity.get(
                        "sha256"
                    )
                    or ""
                ).upper()

                state_generation = (
                    state.get(
                        "generation_baseline_sha256"
                    )
                    if isinstance(
                        state.get(
                            "generation_baseline_sha256"
                        ),
                        dict,
                    )
                    else {}
                )

                commit_generation = (
                    commit_payload.get(
                        "generation_baseline_sha256"
                    )
                    if (
                        isinstance(
                            commit_payload,
                            dict,
                        )
                        and
                        isinstance(
                            commit_payload.get(
                                "generation_baseline_sha256"
                            ),
                            dict,
                        )
                    )
                    else {}
                )

                expected_state_identity_sha256 = (
                    _transaction_identity_sha256(
                        tx_id=tx_id,

                        candidate_root=str(
                            state.get(
                                "candidate_root"
                            )
                            or ""
                        ),

                        target_files=list(
                            state_targets
                        ),

                        generation_baseline_sha256=(
                            state_generation
                        ),

                        before_sha256=(
                            state_before
                        ),

                        candidate_sha256=(
                            state_candidate
                        ),
                    )
                )

                expected_journal_identity_sha256 = (
                    _transaction_identity_sha256(
                        tx_id=str(
                            commit_payload.get(
                                "tx_id"
                            )
                            or ""
                        ),

                        candidate_root=str(
                            commit_payload.get(
                                "candidate_root"
                            )
                            or ""
                        ),

                        target_files=list(
                            commit_targets
                        ),

                        generation_baseline_sha256=(
                            commit_generation
                        ),

                        before_sha256=(
                            commit_before
                        ),

                        candidate_sha256=(
                            commit_candidate
                        ),
                    )
                )

                if not state_identity:

                    commit_valid = False

                    commit_mismatch = (
                        "STATE_TRANSACTION_IDENTITY_MISSING"
                    )

                elif (
                    state_identity_schema
                    !=
                    _TRANSACTION_DUAL_BINDING_SCHEMA
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "STATE_TRANSACTION_IDENTITY_SCHEMA_MISMATCH"
                    )

                elif (
                    state_identity_algorithm
                    !=
                    "SHA-256"
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "STATE_TRANSACTION_IDENTITY_ALGORITHM_MISMATCH"
                    )

                elif (
                    not state_identity_sha256
                    or
                    state_identity_sha256.casefold()
                    !=
                    expected_state_identity_sha256.casefold()
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "STATE_TRANSACTION_IDENTITY_MISMATCH"
                    )

                elif not journal_identity:

                    commit_valid = False

                    commit_mismatch = (
                        "JOURNAL_TRANSACTION_IDENTITY_MISSING"
                    )

                elif (
                    journal_identity_schema
                    !=
                    _TRANSACTION_DUAL_BINDING_SCHEMA
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "JOURNAL_TRANSACTION_IDENTITY_SCHEMA_MISMATCH"
                    )

                elif (
                    journal_identity_algorithm
                    !=
                    "SHA-256"
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "JOURNAL_TRANSACTION_IDENTITY_ALGORITHM_MISMATCH"
                    )

                elif (
                    not journal_identity_sha256
                    or
                    journal_identity_sha256.casefold()
                    !=
                    expected_journal_identity_sha256.casefold()
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "JOURNAL_TRANSACTION_IDENTITY_MISMATCH"
                    )

                elif (
                    expected_state_identity_sha256.casefold()
                    !=
                    expected_journal_identity_sha256.casefold()
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "TRANSACTION_IDENTITY_PAYLOAD_MISMATCH"
                    )

                elif (
                    state_identity_sha256.casefold()
                    !=
                    journal_identity_sha256.casefold()
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "DUAL_TRANSACTION_IDENTITY_MISMATCH"
                    )

            # ------------------------------------------------
            # A15.30.8.2.32.1.2.2.5.15
            #
            # Verify the complete durable journal seal before
            # allowing any forward reconciliation.
            # ------------------------------------------------

            if commit_valid:

                journal_seal = (
                    commit_payload.get(
                        "_novelfinder_journal_seal"
                    )
                    if (
                        isinstance(
                            commit_payload,
                            dict,
                        )
                        and
                        isinstance(
                            commit_payload.get(
                                "_novelfinder_journal_seal"
                            ),
                            dict,
                        )
                    )
                    else {}
                )

                seal_schema = str(
                    journal_seal.get(
                        "schema"
                    )
                    or ""
                )

                seal_algorithm = str(
                    journal_seal.get(
                        "algorithm"
                    )
                    or ""
                ).upper()

                seal_sha256 = str(
                    journal_seal.get(
                        "sha256"
                    )
                    or ""
                ).upper()

                if not journal_seal:

                    commit_valid = False

                    commit_mismatch = (
                        "JOURNAL_CONTENT_SEAL_MISSING"
                    )

                elif (
                    seal_schema
                    !=
                    _JOURNAL_CONTENT_SEAL_SCHEMA
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "JOURNAL_CONTENT_SEAL_SCHEMA_MISMATCH"
                    )

                elif seal_algorithm != "SHA-256":

                    commit_valid = False

                    commit_mismatch = (
                        "JOURNAL_CONTENT_SEAL_ALGORITHM_MISMATCH"
                    )

                else:

                    expected_journal_sha256 = (
                        _journal_content_digest_sha256(
                            commit_payload
                        )
                    )

                    if (
                        not seal_sha256
                        or
                        seal_sha256.casefold()
                        !=
                        expected_journal_sha256.casefold()
                    ):

                        commit_valid = False

                        commit_mismatch = (
                            "JOURNAL_CONTENT_DIGEST_MISMATCH"
                        )

            if commit_valid:

                if (
                    validation.get(
                        "passed"
                    )
                    is not True
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "VALIDATION_NOT_PASSED"
                    )

            if commit_valid:

                validation_binding = (
                    validation.get(
                        "_novelfinder_transaction_binding"
                    )
                    if isinstance(
                        validation.get(
                            "_novelfinder_transaction_binding"
                        ),
                        dict,
                    )
                    else {}
                )

                binding_schema = str(
                    validation_binding.get(
                        "schema"
                    )
                    or ""
                )

                binding_sha256 = str(
                    validation_binding.get(
                        "sha256"
                    )
                    or ""
                ).upper()

                expected_binding_sha256 = (
                    _validation_transaction_binding_sha256(
                        tx_id=tx_id,

                        candidate_root=str(
                            (
                                commit_payload
                                or {}
                            ).get(
                                "candidate_root"
                            )
                            or ""
                        ),

                        generation_baseline_sha256=(
                            (
                                commit_payload
                                or {}
                            ).get(
                                "generation_baseline_sha256"
                            )
                            if isinstance(
                                (
                                    commit_payload
                                    or {}
                                ).get(
                                    "generation_baseline_sha256"
                                ),
                                dict,
                            )
                            else {}
                        ),

                        candidate_sha256=(
                            commit_candidate
                        ),

                        before_sha256=(
                            commit_before
                        ),

                        after_sha256=(
                            commit_after
                        ),

                        committed_files=list(
                            commit_targets
                        ),

                        validation=validation,
                    )
                )

                if (
                    binding_schema
                    !=
                    _VALIDATION_TRANSACTION_BINDING_SCHEMA
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "VALIDATION_TRANSACTION_BINDING_SCHEMA_MISMATCH"
                    )

                elif (
                    not binding_sha256
                    or
                    binding_sha256.casefold()
                    !=
                    expected_binding_sha256.casefold()
                ):

                    commit_valid = False

                    commit_mismatch = (
                        "VALIDATION_TRANSACTION_BINDING_MISMATCH"
                    )

            if commit_valid:

                for rel in sorted(
                    normalized_targets
                ):

                    live = (
                        root
                        / rel
                    ).resolve()

                    try:

                        live.relative_to(
                            root
                        )

                    except Exception:

                        commit_valid = False
                        commit_mismatch = (
                            "COMMIT_TARGET_PATH_ESCAPE:"
                            + rel
                        )
                        break

                    if not live.is_file():

                        commit_valid = False
                        commit_mismatch = (
                            "COMMITTED_LIVE_TARGET_MISSING:"
                            + rel
                        )
                        break

                    live_hash = _sha256(
                        live
                    )

                    live_commit_hashes[
                        rel
                    ] = live_hash

                    expected_after = str(
                        commit_after.get(
                            rel
                        )
                        or ""
                    )

                    expected_commit_candidate = str(
                        commit_candidate.get(
                            rel
                        )
                        or ""
                    )

                    expected_state_candidate = str(
                        state_candidate.get(
                            rel
                        )
                        or ""
                    )

                    expected_commit_before = str(
                        commit_before.get(
                            rel
                        )
                        or ""
                    )

                    expected_state_before = str(
                        state_before.get(
                            rel
                        )
                        or ""
                    )

                    if (
                        not expected_after
                        or
                        live_hash.casefold()
                        !=
                        expected_after.casefold()
                    ):

                        commit_valid = False
                        commit_mismatch = (
                            "LIVE_HASH_NOT_COMMITTED_AFTER:"
                            + rel
                        )
                        break

                    if (
                        expected_commit_candidate.casefold()
                        !=
                        expected_after.casefold()
                    ):

                        commit_valid = False
                        commit_mismatch = (
                            "COMMIT_CANDIDATE_AFTER_MISMATCH:"
                            + rel
                        )
                        break

                    if (
                        expected_state_candidate.casefold()
                        !=
                        expected_after.casefold()
                    ):

                        commit_valid = False
                        commit_mismatch = (
                            "STATE_CANDIDATE_COMMIT_MISMATCH:"
                            + rel
                        )
                        break

                    if (
                        expected_commit_before
                        and
                        expected_state_before
                        and
                        expected_commit_before.casefold()
                        !=
                        expected_state_before.casefold()
                    ):

                        commit_valid = False
                        commit_mismatch = (
                            "BEFORE_HASH_STATE_COMMIT_MISMATCH:"
                            + rel
                        )
                        break

            if commit_valid:

                # Reconcile state forward.
                #
                # Do not perform any target mutation here: live files
                # already match the durable committed hashes.

                state[
                    "status"
                ] = (
                    "TRANSACTIONAL_APPLY_COMMITTED"
                )

                state[
                    "production_mutation"
                ] = True

                state[
                    "rollback_performed"
                ] = False

                state[
                    "rollback_verified"
                ] = False

                state[
                    "candidate_hashes_valid"
                ] = True

                state[
                    "generation_baseline_valid"
                ] = True

                state[
                    "committed_files"
                ] = sorted(
                    normalized_targets
                )

                state[
                    "final_hashes"
                ] = commit_after

                state[
                    "validation"
                ] = validation

                state[
                    "_novelfinder_transaction_identity"
                ] = dict(
                    commit_payload[
                        "_novelfinder_transaction_identity"
                    ]
                )

                state[
                    "journal"
                ] = str(
                    commit_path
                )

                state[
                    "commit_reconciled_after_process_death"
                ] = True

                state[
                    "recovery_reason"
                ] = (
                    "durable_committed_journal_authoritative"
                )

                state[
                    "reconciled_at"
                ] = (
                    datetime.now(
                        timezone.utc
                    ).isoformat()
                )

                _write_json(
                    state_path,
                    state,
                )

                result[
                    "commit_reconciled"
                ] += 1

                result[
                    "transactions"
                ].append({
                    "state":
                        str(
                            state_path
                        ),

                    "status":
                        "TRANSACTIONAL_APPLY_COMMITTED",

                    "recovery_action":
                        "PRESERVE_DURABLE_COMMIT",

                    "journal":
                        str(
                            commit_path
                        ),

                    "files":
                        sorted(
                            normalized_targets
                        ),

                    "final_hashes":
                        live_commit_hashes,
                })

                continue

            # A durable COMMITTED artifact exists but cannot be proven
            # consistent with state and live files.
            #
            # Rollback is unsafe because it could destroy a real commit.
            # Leave production untouched and surface the conflict.

            result[
                "unrecoverable"
            ] += 1

            result[
                "transactions"
            ].append({
                "state":
                    str(
                        state_path
                    ),

                "status":
                    "COMMIT_JOURNAL_CONFLICT",

                "recovery_action":
                    "NO_MUTATION",

                "journal":
                    str(
                        commit_path
                    ),

                "journal_error":
                    commit_error,

                "commit_mismatch":
                    commit_mismatch,
            })

            continue

        backup_root_raw = str(
            state.get(
                "backup_root"
            )
            or ""
        ).strip()

        before_hashes = (
            state.get(
                "before_sha256"
            )
            if isinstance(
                state.get(
                    "before_sha256"
                ),
                dict,
            )
            else {}
        )

        target_files = [
            str(value or "").replace(
                "\\",
                "/",
            )
            for value in (
                state.get(
                    "target_files"
                )
                or []
            )
            if str(
                value
                or ""
            ).strip()
        ]

        if (
            not backup_root_raw
            or not before_hashes
            or not target_files
        ):

            result[
                "unrecoverable"
            ] += 1

            result[
                "transactions"
            ].append({
                "state": str(
                    state_path
                ),
                "status": (
                    "RECOVERY_METADATA_INCOMPLETE"
                ),
            })

            continue

        backup_root = Path(
            backup_root_raw
        ).resolve()

        recovery_ok = True
        restored = []

        for rel in target_files:

            live = (
                root
                / rel
            ).resolve()

            backup = (
                backup_root
                / rel
            ).resolve()

            try:

                live.relative_to(
                    root
                )

                backup.relative_to(
                    backup_root
                )

            except Exception:

                recovery_ok = False
                break

            expected_before = str(
                before_hashes.get(
                    rel
                )
                or ""
            )

            if not backup.is_file():

                recovery_ok = False
                break

            if (
                _sha256(
                    backup
                ).casefold()
                !=
                expected_before.casefold()
            ):

                recovery_ok = False
                break

            # If already restored, this is intentionally a no-op.
            if (
                live.is_file()
                and
                _sha256(
                    live
                ).casefold()
                ==
                expected_before.casefold()
            ):

                restored.append(
                    rel
                )

                continue

            _atomic_replace_bytes(
                live,
                backup.read_bytes(),
            )

            if (
                _sha256(
                    live
                ).casefold()
                !=
                expected_before.casefold()
            ):

                recovery_ok = False
                break

            restored.append(
                rel
            )

        if recovery_ok:

            state[
                "status"
            ] = (
                "RECOVERED_AFTER_PROCESS_DEATH"
            )

            state[
                "production_mutation"
            ] = False

            state[
                "rollback_performed"
            ] = True

            state[
                "rollback_verified"
            ] = True

            state[
                "recovered_files"
            ] = restored

            state[
                "recovered_at"
            ] = (
                datetime.now(
                    timezone.utc
                ).isoformat()
            )

            _write_json(
                state_path,
                state,
            )

            result[
                "recovered"
            ] += 1

            result[
                "transactions"
            ].append({
                "state": str(
                    state_path
                ),
                "status": (
                    "RECOVERED_AFTER_PROCESS_DEATH"
                ),
                "files": restored,
            })

        else:

            result[
                "unrecoverable"
            ] += 1

            result[
                "transactions"
            ].append({
                "state": str(
                    state_path
                ),
                "status": (
                    "RECOVERY_FAILED"
                ),
            })

    return result


def apply_reviewed_candidate(
    *,
    root: Path,
    candidate_root: Path,
    candidate_hashes: dict[str, str],
    generation_baseline_sha256: dict[str, str],
    enabled: bool = DEFAULT_ENABLED,
    validation_hook: Callable[
        [list[Path]],
        dict[str, Any],
    ] | None = None,
) -> dict[str, Any]:

    root = Path(
        root
    ).resolve()

    candidate_root = Path(
        candidate_root
    ).resolve()

    result: dict[str, Any] = {
        "version": VERSION,
        "status": (
            "TRANSACTIONAL_APPLY_DISABLED"
        ),
        "enabled": bool(
            enabled
        ),
        "production_mutation": False,
        "rollback_performed": False,
        "rollback_verified": False,
        "provider_call": False,
        "model_call": False,
        "network_request": False,
    }

    # --------------------------------------------------------
    # Hard gate.
    #
    # Nothing below this line is reachable from A15182 while
    # the production integration passes enabled=False.
    # --------------------------------------------------------

    if not enabled:

        result[
            "apply_blocker"
        ] = (
            "transactional_safe_apply_disabled"
        )

        return result

    expected_candidate_keys = {
        str(
            key
            or ""
        ).replace(
            "\\",
            "/",
        )
        for key
        in candidate_hashes
    }

    expected_baseline_keys = {
        str(
            key
            or ""
        ).replace(
            "\\",
            "/",
        )
        for key
        in generation_baseline_sha256
    }

    if (
        not expected_candidate_keys
        or expected_candidate_keys
        != expected_baseline_keys
    ):

        raise TransactionalApplyError(
            "TRANSACTION_KEYSET_MISMATCH"
        )

    tx_root = (
        root
        / "data"
        / "work_control"
        / "transactional_safe_apply"
    )

    backup_parent = (
        root
        / "backups"
        / "transactional_safe_apply"
    )

    journal_root = (
        root
        / "data"
        / "diagnostics"
        / "transactional_safe_apply"
    )

    lease_path = (
        tx_root
        / "apply.lock"
    )

    tx_id = (
        datetime.now().strftime(
            "%Y%m%d-%H%M%S"
        )
        + "-"
        + uuid.uuid4().hex[:10]
    )

    tx_dir = (
        tx_root
        / tx_id
    )

    tx_dir.mkdir(
        parents=True,
        exist_ok=False,
    )

    lease_token = None

    backups: dict[str, Path] = {}

    original_hashes: dict[str, str] = {}

    live_paths: dict[str, Path] = {}

    candidate_paths: dict[str, Path] = {}

    committed: list[str] = []

    try:

        # ----------------------------------------------------
        # Single writer authority
        # ----------------------------------------------------

        stale_lease_recovery = recover_stale_lease(
            root
        )

        result[
            "stale_lease_recovery"
        ] = stale_lease_recovery

        lease_token = _acquire_lease(
            lease_path
        )

        # ----------------------------------------------------
        # Resolve and validate all paths
        # ----------------------------------------------------

        for rel in sorted(
            expected_candidate_keys
        ):

            live = (
                root
                / rel
            ).resolve()

            candidate = (
                candidate_root
                / rel
            ).resolve()

            try:

                live.relative_to(
                    root
                )

                candidate.relative_to(
                    candidate_root
                )

            except Exception as exc:

                raise TransactionalApplyError(
                    "TRANSACTION_PATH_ESCAPE:"
                    + rel
                ) from exc

            if not live.is_file():

                raise GenerationBaselineDrift(
                    "LIVE_TARGET_MISSING:"
                    + rel
                )

            if not candidate.is_file():

                raise CandidateIntegrityError(
                    "CANDIDATE_MISSING:"
                    + rel
                )

            live_paths[
                rel
            ] = live

            candidate_paths[
                rel
            ] = candidate

        # ----------------------------------------------------
        # Revalidate candidate SHA
        # ----------------------------------------------------

        for rel, candidate in (
            candidate_paths.items()
        ):

            current = _sha256(
                candidate
            )

            expected = str(
                candidate_hashes.get(
                    rel
                )
                or ""
            )

            if (
                current.casefold()
                !=
                expected.casefold()
            ):

                raise CandidateIntegrityError(
                    "CANDIDATE_SHA256_MISMATCH:"
                    + rel
                )

        # ----------------------------------------------------
        # First generation baseline comparison
        # ----------------------------------------------------

        for rel, live in (
            live_paths.items()
        ):

            current = _sha256(
                live
            )

            original_hashes[
                rel
            ] = current

            expected = str(
                generation_baseline_sha256.get(
                    rel
                )
                or ""
            )

            if (
                current.casefold()
                !=
                expected.casefold()
            ):

                raise GenerationBaselineDrift(
                    "GENERATION_BASELINE_DRIFT:"
                    + rel
                )

        # ----------------------------------------------------
        # Backup
        # ----------------------------------------------------

        backup_root = (
            backup_parent
            / tx_id
        )

        for rel, live in (
            live_paths.items()
        ):

            # CAS again immediately before backup.
            if (
                _sha256(
                    live
                ).casefold()
                !=
                generation_baseline_sha256[
                    rel
                ].casefold()
            ):

                raise GenerationBaselineDrift(
                    "PREBACKUP_CAS_DRIFT:"
                    + rel
                )

            backup = (
                backup_root
                / rel
            )

            backup.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            shutil.copy2(
                live,
                backup,
            )

            if (
                _sha256(
                    backup
                ).casefold()
                !=
                original_hashes[
                    rel
                ].casefold()
            ):

                raise TransactionalApplyError(
                    "BACKUP_HASH_MISMATCH:"
                    + rel
                )

            backups[
                rel
            ] = backup

        recovery_state = {
            "version": VERSION,
            "tx_id": tx_id,
            "status": "PREPARED_FOR_SWAP",
            "candidate_root": str(
                candidate_root
            ),
            "backup_root": str(
                backup_root
            ),
            "target_files": sorted(
                live_paths
            ),
            "before_sha256": (
                original_hashes
            ),
            "candidate_sha256": (
                candidate_hashes
            ),
            "generation_baseline_sha256": (
                generation_baseline_sha256
            ),
            "committed_files": [],
            "production_mutation": False,
            "rollback_performed": False,
            "rollback_verified": False,
            "prepared_at": (
                datetime.now(
                    timezone.utc
                ).isoformat()
            ),
        }

        # ----------------------------------------------------
        # A15.30.8.2.32.1.2.2.5.16
        #
        # Create one immutable transaction identity before any
        # production swap. This digest is later copied into the
        # durable COMMITTED journal.
        #
        # It deliberately excludes status, committed_files,
        # after_sha256, validation and timestamps, because those
        # fields evolve during the transaction.
        # ----------------------------------------------------

        transaction_identity_sha256 = (
            _transaction_identity_sha256(
                tx_id=tx_id,

                candidate_root=str(
                    candidate_root
                ),

                target_files=sorted(
                    live_paths
                ),

                generation_baseline_sha256=(
                    generation_baseline_sha256
                ),

                before_sha256=(
                    original_hashes
                ),

                candidate_sha256=(
                    candidate_hashes
                ),
            )
        )

        recovery_state[
            "_novelfinder_transaction_identity"
        ] = {
            "schema":
                _TRANSACTION_DUAL_BINDING_SCHEMA,

            "algorithm":
                "SHA-256",

            "sha256":
                transaction_identity_sha256,
        }

        _write_json(
            tx_dir / "state.json",
            recovery_state,
        )

        # ----------------------------------------------------
        # Compare-and-swap + atomic replacement
        # ----------------------------------------------------

        for rel, live in (
            live_paths.items()
        ):

            # Critical CAS immediately before this file swap.
            if (
                _sha256(
                    live
                ).casefold()
                !=
                generation_baseline_sha256[
                    rel
                ].casefold()
            ):

                raise GenerationBaselineDrift(
                    "PRECOMMIT_CAS_DRIFT:"
                    + rel
                )

            _atomic_replace_bytes(
                live,
                candidate_paths[
                    rel
                ].read_bytes(),
            )

            committed.append(
                rel
            )

            result[
                "production_mutation"
            ] = True

            recovery_state[
                "status"
            ] = "SWAP_IN_PROGRESS"

            recovery_state[
                "production_mutation"
            ] = True

            recovery_state[
                "committed_files"
            ] = list(
                committed
            )

            recovery_state[
                "last_swap_at"
            ] = (
                datetime.now(
                    timezone.utc
                ).isoformat()
            )

            _write_json(
                tx_dir / "state.json",
                recovery_state,
            )

        # ----------------------------------------------------
        # Final SHA verification
        # ----------------------------------------------------

        final_hashes = {}

        for rel, live in (
            live_paths.items()
        ):

            actual = _sha256(
                live
            )

            expected = str(
                candidate_hashes[
                    rel
                ]
            )

            if (
                actual.casefold()
                !=
                expected.casefold()
            ):

                raise TransactionalApplyError(
                    "FINAL_HASH_MISMATCH:"
                    + rel
                )

            final_hashes[
                rel
            ] = actual

        # ----------------------------------------------------
        # Validation hook
        # ----------------------------------------------------

        validation = {
            "passed": True,
            "kind": (
                "hash_only"
            ),
        }

        if validation_hook is not None:

            validation = (
                validation_hook(
                    list(
                        live_paths.values()
                    )
                )
            )

            if not isinstance(
                validation,
                dict,
            ):

                raise TransactionalApplyError(
                    "VALIDATION_RESULT_NOT_DICT"
                )

            if not bool(
                validation.get(
                    "passed"
                )
            ):

                raise TransactionalApplyError(
                    "POST_SWAP_VALIDATION_FAILED"
                )

        # ----------------------------------------------------
        # A15.30.8.2.32.1.2.2.5.14.1
        #
        # Bind validation evidence to this exact transaction.
        #
        # A valid validation object from another transaction
        # must never become commit authority merely because
        # validation["passed"] is True.
        # ----------------------------------------------------

        validation = dict(
            validation
        )

        validation_binding_sha256 = (
            _validation_transaction_binding_sha256(
                tx_id=tx_id,

                candidate_root=str(
                    candidate_root
                ),

                generation_baseline_sha256=(
                    generation_baseline_sha256
                ),

                candidate_sha256=(
                    candidate_hashes
                ),

                before_sha256=(
                    original_hashes
                ),

                after_sha256=(
                    final_hashes
                ),

                committed_files=list(
                    committed
                ),

                validation=validation,
            )
        )

        validation[
            "_novelfinder_transaction_binding"
        ] = {
            "schema":
                _VALIDATION_TRANSACTION_BINDING_SCHEMA,

            "sha256":
                validation_binding_sha256,
        }

        # ----------------------------------------------------
        # Durable commit journal
        # ----------------------------------------------------

        journal = {
            "version": VERSION,
            "tx_id": tx_id,

            "_novelfinder_transaction_identity": dict(
                recovery_state[
                    "_novelfinder_transaction_identity"
                ]
            ),

            "status": "COMMITTED",
            "candidate_root": str(
                candidate_root
            ),
            "generation_baseline_sha256": (
                generation_baseline_sha256
            ),
            "candidate_sha256": (
                candidate_hashes
            ),
            "before_sha256": (
                original_hashes
            ),
            "after_sha256": (
                final_hashes
            ),
            "validation": validation,
            "backup_root": str(
                backup_root
            ),
            "committed_files": (
                committed
            ),
            "committed_at": (
                datetime.now(
                    timezone.utc
                ).isoformat()
            ),
        }


        # ----------------------------------------------------
        # A15.30.8.2.32.1.2.2.5.15
        #
        # Seal the complete authoritative durable journal.
        #
        # The digest covers every journal field except the
        # seal object itself.
        #
        # Any post-commit field mutation therefore invalidates
        # the journal before it can become recovery authority.
        # ----------------------------------------------------

        journal = (
            _seal_transaction_journal(
                journal
            )
        )

        journal_path = (
            journal_root
            / f"{tx_id}.json"
        )

        _write_json(
            journal_path,
            journal,
        )

        result.update({
            "status": (
                "TRANSACTIONAL_APPLY_COMMITTED"
            ),
            "tx_id": tx_id,

            "_novelfinder_transaction_identity": dict(
                recovery_state[
                    "_novelfinder_transaction_identity"
                ]
            ),
            "candidate_hashes_valid": True,
            "generation_baseline_valid": True,
            "committed_files": committed,
            "backup_root": str(
                backup_root
            ),
            "journal": str(
                journal_path
            ),
            "final_hashes": final_hashes,
            "validation": validation,
        })

        result[
            "before_sha256"
        ] = original_hashes

        result[
            "target_files"
        ] = sorted(
            live_paths
        )

        result[
            "candidate_root"
        ] = str(
            candidate_root
        )

        _write_json(
            tx_dir / "state.json",
            result,
        )

        return result

    except Exception as exc:

        result[
            "error"
        ] = (
            f"{type(exc).__name__}:"
            f"{exc}"
        )

        if backups:

            rollback_ok = True

            result[
                "rollback_performed"
            ] = True

            for rel, backup in (
                backups.items()
            ):

                live = (
                    live_paths[
                        rel
                    ]
                )

                try:

                    _atomic_replace_bytes(
                        live,
                        backup.read_bytes(),
                    )

                    if (
                        _sha256(
                            live
                        ).casefold()
                        !=
                        original_hashes[
                            rel
                        ].casefold()
                    ):

                        rollback_ok = False

                except Exception:

                    rollback_ok = False

            result[
                "rollback_verified"
            ] = rollback_ok

            result[
                "production_mutation"
            ] = False

            result[
                "status"
            ] = (
                "TRANSACTIONAL_APPLY_ROLLED_BACK"
                if rollback_ok
                else
                "TRANSACTIONAL_APPLY_ROLLBACK_FAILED"
            )

        else:

            result[
                "status"
            ] = (
                "TRANSACTIONAL_APPLY_BLOCKED"
            )

        if original_hashes:
            result[
                "before_sha256"
            ] = original_hashes

        if backups:
            result[
                "backup_root"
            ] = str(
                next(
                    iter(
                        backups.values()
                    )
                ).parents[
                    len(
                        Path(
                            next(
                                iter(
                                    backups
                                )
                            )
                        ).parts
                    )
                    - 1
                ]
            ) if backups else result.get(
                "backup_root"
            )

        if live_paths:
            result[
                "target_files"
            ] = sorted(
                live_paths
            )

        result[
            "committed_files"
        ] = list(
            committed
        )

        _write_json(
            tx_dir / "state.json",
            result,
        )

        return result

    finally:

        if lease_token is not None:

            _release_lease(
                lease_path,
                lease_token,
            )


def isolated_selftest(
    fixture_root: Path,
) -> dict[str, Any]:

    fixture_root = Path(
        fixture_root
    ).resolve()

    if fixture_root.exists():

        shutil.rmtree(
            fixture_root
        )

    fixture_root.mkdir(
        parents=True,
        exist_ok=False,
    )

    live_a = (
        fixture_root
        / "a.txt"
    )

    live_b = (
        fixture_root
        / "b.txt"
    )

    candidate_root = (
        fixture_root
        / "candidate"
    )

    candidate_a = (
        candidate_root
        / "a.txt"
    )

    candidate_b = (
        candidate_root
        / "b.txt"
    )

    candidate_root.mkdir(
        parents=True,
        exist_ok=True,
    )

    original_a = b"A=100\n"
    original_b = b"B=200\n"

    candidate_bytes_a = b"A=101\n"
    candidate_bytes_b = b"B=201\n"

    live_a.write_bytes(
        original_a
    )

    live_b.write_bytes(
        original_b
    )

    candidate_a.write_bytes(
        candidate_bytes_a
    )

    candidate_b.write_bytes(
        candidate_bytes_b
    )

    baseline = {
        "a.txt": _sha256(
            live_a
        ),
        "b.txt": _sha256(
            live_b
        ),
    }

    candidate_hashes = {
        "a.txt": _sha256(
            candidate_a
        ),
        "b.txt": _sha256(
            candidate_b
        ),
    }

    disabled = apply_reviewed_candidate(
        root=fixture_root,
        candidate_root=candidate_root,
        candidate_hashes=candidate_hashes,
        generation_baseline_sha256=baseline,
        enabled=False,
    )

    disabled_pass = (
        disabled.get(
            "status"
        )
        ==
        "TRANSACTIONAL_APPLY_DISABLED"
        and
        live_a.read_bytes()
        == original_a
        and
        live_b.read_bytes()
        == original_b
    )

    clean = apply_reviewed_candidate(
        root=fixture_root,
        candidate_root=candidate_root,
        candidate_hashes=candidate_hashes,
        generation_baseline_sha256=baseline,
        enabled=True,
    )

    clean_pass = (
        clean.get(
            "status"
        )
        ==
        "TRANSACTIONAL_APPLY_COMMITTED"
        and
        live_a.read_bytes()
        ==
        candidate_bytes_a
        and
        live_b.read_bytes()
        ==
        candidate_bytes_b
    )

    live_a.write_bytes(
        original_a
    )

    live_b.write_bytes(
        original_b
    )

    baseline = {
        "a.txt": _sha256(
            live_a
        ),
        "b.txt": _sha256(
            live_b
        ),
    }

    def fail_validation(
        _paths: list[Path],
    ) -> dict[str, Any]:

        return {
            "passed": False,
            "forced": True,
        }

    rollback = apply_reviewed_candidate(
        root=fixture_root,
        candidate_root=candidate_root,
        candidate_hashes=candidate_hashes,
        generation_baseline_sha256=baseline,
        enabled=True,
        validation_hook=fail_validation,
    )

    rollback_pass = (
        rollback.get(
            "status"
        )
        ==
        "TRANSACTIONAL_APPLY_ROLLED_BACK"
        and
        rollback.get(
            "rollback_verified"
        )
        is True
        and
        live_a.read_bytes()
        ==
        original_a
        and
        live_b.read_bytes()
        ==
        original_b
    )

    live_b.write_bytes(
        b"B=999\n"
    )

    drift = apply_reviewed_candidate(
        root=fixture_root,
        candidate_root=candidate_root,
        candidate_hashes=candidate_hashes,
        generation_baseline_sha256=baseline,
        enabled=True,
    )

    drift_pass = (
        drift.get(
            "status"
        )
        ==
        "TRANSACTIONAL_APPLY_BLOCKED"
        and
        "GENERATION_BASELINE_DRIFT"
        in str(
            drift.get(
                "error"
            )
            or ""
        )
    )

    result = {
        "disabled_gate_pass": (
            disabled_pass
        ),
        "clean_commit_pass": (
            clean_pass
        ),
        "rollback_pass": (
            rollback_pass
        ),
        "baseline_drift_pass": (
            drift_pass
        ),
    }

    result[
        "passed"
    ] = all(
        result.values()
    )

    return result
