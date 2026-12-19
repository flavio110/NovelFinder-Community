from __future__ import annotations

import json
from pathlib import Path
from typing import Any


VERSION = "A1.13.13A.10.9.15.30.8.2.5"


# ============================================================
# A15.30.8.2.18 native bounded authority hardening
# ============================================================

NATIVE_AUTHORITY_HARDENING_VERSION = (
    "A1.13.13A.10.9.15.30.8.2.18"
)

AUTHORITY_CONSUMPTION_RELATIVE_PATH = (
    "data/work_control/"
    "transactional_safe_apply/"
    "authority_consumed"
)


def _native_parse_authority_time(value):

    from datetime import datetime, timezone

    text = str(
        value
        or ""
    ).strip()

    if not text:

        return None

    try:

        parsed = datetime.fromisoformat(
            text.replace(
                "Z",
                "+00:00",
            )
        )

    except Exception:

        return None

    if parsed.tzinfo is None:

        parsed = parsed.replace(
            tzinfo=timezone.utc
        )

    return parsed.astimezone(
        timezone.utc
    )


def native_authority_binding_status(
    *,
    root,
    work_id,
    target_files,
    generation_baseline_sha256,
    candidate_sha256,
    now=None,
):

    from datetime import datetime, timezone
    from pathlib import Path

    root_path = Path(
        root
    ).resolve()

    authority_path = (
        root_path
        / AUTHORITY_RELATIVE_PATH
    )

    result = {
        "version":
            NATIVE_AUTHORITY_HARDENING_VERSION,

        "authority_file":
            str(
                authority_path
            ),

        "authority_file_present":
            authority_path.is_file(),

        "authorized":
            False,

        "reason":
            None,

        "gates":
            {},
    }

    if not authority_path.is_file():

        result[
            "reason"
        ] = (
            "activation_authority_absent"
        )

        return result

    try:

        import json

        payload = json.loads(
            authority_path.read_text(
                encoding="utf-8-sig"
            )
        )

    except Exception:

        result[
            "reason"
        ] = (
            "activation_authority_invalid_json"
        )

        return result

    requested_targets = [
        str(value or "")
        .replace(
            "\\",
            "/",
        )
        for value in (
            target_files
            or []
        )
    ]

    authority_targets = [
        str(value or "")
        .replace(
            "\\",
            "/",
        )
        for value in (
            payload.get(
                "target_files"
            )
            or []
        )
    ]

    expected_baseline = (
        payload.get(
            "expected_generation_baseline_sha256"
        )
        if isinstance(
            payload.get(
                "expected_generation_baseline_sha256"
            ),
            dict,
        )
        else {}
    )

    expected_candidate = (
        payload.get(
            "expected_candidate_sha256"
        )
        if isinstance(
            payload.get(
                "expected_candidate_sha256"
            ),
            dict,
        )
        else {}
    )

    actual_baseline = (
        generation_baseline_sha256
        if isinstance(
            generation_baseline_sha256,
            dict,
        )
        else {}
    )

    actual_candidate = (
        candidate_sha256
        if isinstance(
            candidate_sha256,
            dict,
        )
        else {}
    )

    expires_at = (
        _native_parse_authority_time(
            payload.get(
                "expires_at"
            )
        )
    )

    current_time = (
        now
        if now is not None
        else datetime.now(
            timezone.utc
        )
    )

    if current_time.tzinfo is None:

        current_time = (
            current_time.replace(
                tzinfo=timezone.utc
            )
        )

    current_time = (
        current_time.astimezone(
            timezone.utc
        )
    )

    target_hash_binding = (
        bool(
            requested_targets
        )
        and
        requested_targets
        ==
        authority_targets
        and
        all(
            str(
                expected_baseline.get(
                    rel
                )
                or ""
            ).casefold()
            ==
            str(
                actual_baseline.get(
                    rel
                )
                or ""
            ).casefold()
            and
            str(
                expected_candidate.get(
                    rel
                )
                or ""
            ).casefold()
            ==
            str(
                actual_candidate.get(
                    rel
                )
                or ""
            ).casefold()
            for rel in requested_targets
        )
    )

    consumed_path = (
        root_path
        / AUTHORITY_CONSUMPTION_RELATIVE_PATH
        / (
            str(
                work_id
                or ""
            )
            + ".json"
        )
    )

    gates = {
        "enabled":
            payload.get(
                "enabled"
            )
            is True,

        "authority":
            payload.get(
                "authority"
            )
            ==
            "a15182_transactional_review_chain",

        "scope":
            payload.get(
                "scope"
            )
            ==
            "reviewed_candidate_only",

        "single_use":
            payload.get(
                "single_use"
            )
            is True,

        "work_id":
            str(
                payload.get(
                    "work_id"
                )
                or ""
            )
            ==
            str(
                work_id
                or ""
            )
            and
            bool(
                str(
                    work_id
                    or ""
                )
            ),

        "target_and_hash_binding":
            target_hash_binding,

        "expires_at_present":
            expires_at
            is not None,

        "not_expired":
            (
                expires_at
                is not None
                and
                current_time
                <
                expires_at
            ),

        "not_previously_consumed":
            not consumed_path.exists(),

        "generator_direct_apply_forbidden":
            payload.get(
                "generator_direct_apply"
            )
            is False,

        "automatic_paid_disabled":
            payload.get(
                "automatic_paid"
            )
            is False,
    }

    result[
        "gates"
    ] = gates

    result[
        "expires_at"
    ] = (
        expires_at.isoformat()
        if expires_at is not None
        else None
    )

    result[
        "consumption_marker"
    ] = str(
        consumed_path
    )

    result[
        "authorized"
    ] = all(
        gates.values()
    )

    if result[
        "authorized"
    ]:

        result[
            "reason"
        ] = (
            "native_authority_valid"
        )

    else:

        result[
            "reason"
        ] = (
            "native_authority_blocked:"
            +
            ",".join(
                key
                for key, value
                in gates.items()
                if not value
            )
        )

    return result


def consume_native_single_use_authority(
    *,
    root,
    work_id,
    target_files,
    generation_baseline_sha256,
    candidate_sha256,
    now=None,
):

    import json
    import os
    from datetime import datetime, timezone
    from pathlib import Path

    validation = (
        native_authority_binding_status(
            root=root,
            work_id=work_id,
            target_files=target_files,
            generation_baseline_sha256=(
                generation_baseline_sha256
            ),
            candidate_sha256=(
                candidate_sha256
            ),
            now=now,
        )
    )

    if not validation.get(
        "authorized"
    ):

        return {
            "version":
                NATIVE_AUTHORITY_HARDENING_VERSION,

            "consumed":
                False,

            "authorized":
                False,

            "reason":
                validation.get(
                    "reason"
                ),

            "validation":
                validation,
        }

    marker = Path(
        validation[
            "consumption_marker"
        ]
    )

    marker.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    payload = {
        "version":
            NATIVE_AUTHORITY_HARDENING_VERSION,

        "work_id":
            str(
                work_id
            ),

        "target_files":
            list(
                target_files
                or []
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

        "consumed":
            True,

        "consumed_at":
            datetime.now(
                timezone.utc
            ).isoformat(),
    }

    encoded = (
        json.dumps(
            payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n"
    ).encode(
        "utf-8"
    )

    flags = (
        os.O_CREAT
        |
        os.O_EXCL
        |
        os.O_WRONLY
    )

    try:

        fd = os.open(
            str(
                marker
            ),
            flags,
            0o600,
        )

    except FileExistsError:

        return {
            "version":
                NATIVE_AUTHORITY_HARDENING_VERSION,

            "consumed":
                False,

            "authorized":
                False,

            "reason":
                "authority_already_consumed",

            "validation":
                validation,

            "consumption_marker":
                str(
                    marker
                ),
        }

    try:

        with os.fdopen(
            fd,
            "wb",
            closefd=True,
        ) as handle:

            handle.write(
                encoded
            )

            handle.flush()

            os.fsync(
                handle.fileno()
            )

    except Exception:

        try:

            marker.unlink(
                missing_ok=True
            )

        finally:

            raise

    return {
        "version":
            NATIVE_AUTHORITY_HARDENING_VERSION,

        "consumed":
            True,

        "authorized":
            True,

        "reason":
            "native_single_use_authority_consumed",

        "validation":
            validation,

        "consumption_marker":
            str(
                marker
            ),
    }


# A15.30.8.2.12 shadow candidate marker.
# No runtime authority is granted by this constant.
SHADOW_PROMOTION_PROOF = "A1.13.13A.10.9.15.30.8.2.12"

AUTHORITY_RELATIVE_PATH = (
    Path("data")
    / "work_control"
    / "transactional_safe_apply"
    / "activation_authority.json"
)


def status(
    root: Path,
) -> dict[str, Any]:

    root = Path(
        root
    ).resolve()

    path = (
        root
        / AUTHORITY_RELATIVE_PATH
    )

    result: dict[str, Any] = {
        "version": VERSION,
        "authority_file": str(
            path
        ),
        "authority_file_present": (
            path.is_file()
        ),
        "requested_enabled": False,
        "authorized": False,
        "enabled": False,
        "reason": (
            "activation_authority_absent"
        ),
    }

    if not path.is_file():

        return result

    try:

        payload = json.loads(
            path.read_text(
                encoding="utf-8-sig"
            )
        )

    except Exception as exc:

        result[
            "reason"
        ] = (
            "activation_authority_invalid_json:"
            + type(exc).__name__
        )

        return result

    if not isinstance(
        payload,
        dict,
    ):

        result[
            "reason"
        ] = (
            "activation_authority_not_object"
        )

        return result

    requested = bool(
        payload.get(
            "enabled"
        )
    )

    result[
        "requested_enabled"
    ] = requested

    result[
        "authority_version"
    ] = str(
        payload.get(
            "version"
        )
        or ""
    )

    result[
        "authority"
    ] = str(
        payload.get(
            "authority"
        )
        or ""
    )

    result[
        "scope"
    ] = str(
        payload.get(
            "scope"
        )
        or ""
    )

    if not requested:

        result[
            "reason"
        ] = (
            "activation_authority_disabled"
        )

        return result

    if (
        result[
            "authority"
        ]
        !=
        "a15182_transactional_review_chain"
    ):

        result[
            "reason"
        ] = (
            "activation_authority_identity_mismatch"
        )

        return result

    if (
        result[
            "scope"
        ]
        !=
        "reviewed_candidate_only"
    ):

        result[
            "reason"
        ] = (
            "activation_scope_invalid"
        )

        return result

    result[
        "authorized"
    ] = True

    # status().enabled represents whether the explicit local
    # authority switch itself is valid and ON. Candidate-specific
    # gates are still evaluated only by evaluate().
    result[
        "enabled"
    ] = True

    result[
        "reason"
    ] = (
        "activation_authority_valid"
    )

    return result


def evaluate(
    *,
    root: Path,
    candidate_hashes_valid: bool,
    generation_baseline_hashes_present: bool,
    generation_baseline_hashes_valid: bool,
    generation_baseline_drift_files: list[str],
    resource_policy_match: bool,
    historical_resource_policy_conflict: bool,
    provider_paid: bool,
    queue_paid_authority: bool,
) -> dict[str, Any]:

    authority = status(
        root
    )

    gates = {
        "candidate_hashes_valid": bool(
            candidate_hashes_valid
        ),
        "generation_baseline_hashes_present": bool(
            generation_baseline_hashes_present
        ),
        "generation_baseline_hashes_valid": bool(
            generation_baseline_hashes_valid
        ),
        "generation_baseline_drift_files_empty": (
            len(
                list(
                    generation_baseline_drift_files
                    or []
                )
            )
            == 0
        ),
        "resource_policy_match": bool(
            resource_policy_match
        ),
        "historical_resource_policy_conflict_absent": (
            not bool(
                historical_resource_policy_conflict
            )
        ),
        "paid_provider_authorized": (
            not bool(
                provider_paid
            )
            or bool(
                queue_paid_authority
            )
        ),
    }

    gates_pass = all(
        gates.values()
    )

    enabled = bool(
        authority.get(
            "authorized"
        )
        and authority.get(
            "requested_enabled"
        )
        and gates_pass
    )

    if not authority.get(
        "authorized"
    ):

        blocker = str(
            authority.get(
                "reason"
            )
            or
            "activation_authority_missing"
        )

    elif not gates_pass:

        failed = [
            key
            for key, value
            in gates.items()
            if not value
        ]

        blocker = (
            "activation_precondition_failed:"
            + ",".join(
                failed
            )
        )

    else:

        blocker = None

    return {
        "version": VERSION,
        "authority": authority,
        "gates": gates,
        "gates_pass": gates_pass,
        "enabled": enabled,
        "apply_blocker": blocker,
        "single_apply_authority": (
            "a15182_only"
        ),
        "candidate_generation_authority": (
            False
        ),
        "provider_call": False,
        "model_call": False,
        "network_request": False,
    }


def isolated_selftest(
    fixture_root: Path,
) -> dict[str, Any]:

    fixture_root = Path(
        fixture_root
    ).resolve()

    authority_path = (
        fixture_root
        / AUTHORITY_RELATIVE_PATH
    )

    authority_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    absent = evaluate(
        root=fixture_root,
        candidate_hashes_valid=True,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=True,
        generation_baseline_drift_files=[],
        resource_policy_match=True,
        historical_resource_policy_conflict=False,
        provider_paid=False,
        queue_paid_authority=False,
    )

    absent_pass = (
        absent.get(
            "enabled"
        )
        is False
    )

    authority_path.write_text(
        json.dumps(
            {
                "version": VERSION,
                "enabled": False,
                "authority": (
                    "a15182_transactional_review_chain"
                ),
                "scope": (
                    "reviewed_candidate_only"
                ),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    explicit_disabled = evaluate(
        root=fixture_root,
        candidate_hashes_valid=True,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=True,
        generation_baseline_drift_files=[],
        resource_policy_match=True,
        historical_resource_policy_conflict=False,
        provider_paid=False,
        queue_paid_authority=False,
    )

    explicit_disabled_pass = (
        explicit_disabled.get(
            "enabled"
        )
        is False
    )

    authority_path.write_text(
        json.dumps(
            {
                "version": VERSION,
                "enabled": True,
                "authority": (
                    "a15182_transactional_review_chain"
                ),
                "scope": (
                    "reviewed_candidate_only"
                ),
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    all_green = evaluate(
        root=fixture_root,
        candidate_hashes_valid=True,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=True,
        generation_baseline_drift_files=[],
        resource_policy_match=True,
        historical_resource_policy_conflict=False,
        provider_paid=False,
        queue_paid_authority=False,
    )

    all_green_pass = (
        all_green.get(
            "enabled"
        )
        is True
    )

    drift = evaluate(
        root=fixture_root,
        candidate_hashes_valid=True,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=False,
        generation_baseline_drift_files=[
            "example.py"
        ],
        resource_policy_match=True,
        historical_resource_policy_conflict=False,
        provider_paid=False,
        queue_paid_authority=False,
    )

    drift_pass = (
        drift.get(
            "enabled"
        )
        is False
    )

    candidate_invalid = evaluate(
        root=fixture_root,
        candidate_hashes_valid=False,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=True,
        generation_baseline_drift_files=[],
        resource_policy_match=True,
        historical_resource_policy_conflict=False,
        provider_paid=False,
        queue_paid_authority=False,
    )

    candidate_invalid_pass = (
        candidate_invalid.get(
            "enabled"
        )
        is False
    )

    historical_conflict = evaluate(
        root=fixture_root,
        candidate_hashes_valid=True,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=True,
        generation_baseline_drift_files=[],
        resource_policy_match=True,
        historical_resource_policy_conflict=True,
        provider_paid=False,
        queue_paid_authority=False,
    )

    historical_conflict_pass = (
        historical_conflict.get(
            "enabled"
        )
        is False
    )

    paid_without_authority = evaluate(
        root=fixture_root,
        candidate_hashes_valid=True,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=True,
        generation_baseline_drift_files=[],
        resource_policy_match=True,
        historical_resource_policy_conflict=False,
        provider_paid=True,
        queue_paid_authority=False,
    )

    paid_without_authority_pass = (
        paid_without_authority.get(
            "enabled"
        )
        is False
    )

    paid_with_authority = evaluate(
        root=fixture_root,
        candidate_hashes_valid=True,
        generation_baseline_hashes_present=True,
        generation_baseline_hashes_valid=True,
        generation_baseline_drift_files=[],
        resource_policy_match=True,
        historical_resource_policy_conflict=False,
        provider_paid=True,
        queue_paid_authority=True,
    )

    paid_with_authority_pass = (
        paid_with_authority.get(
            "enabled"
        )
        is True
    )

    result = {
        "authority_absent_blocks": (
            absent_pass
        ),
        "explicit_disabled_blocks": (
            explicit_disabled_pass
        ),
        "all_green_authorizes": (
            all_green_pass
        ),
        "baseline_drift_blocks": (
            drift_pass
        ),
        "candidate_invalid_blocks": (
            candidate_invalid_pass
        ),
        "historical_conflict_blocks": (
            historical_conflict_pass
        ),
        "paid_without_queue_authority_blocks": (
            paid_without_authority_pass
        ),
        "paid_with_queue_authority_passes": (
            paid_with_authority_pass
        ),
    }

    result[
        "passed"
    ] = all(
        result.values()
    )

    return result
