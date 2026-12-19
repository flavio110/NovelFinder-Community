from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import hashlib
import json
import sqlite3


from novelfinder.services.human_intervention_gateway import (
    HumanInterventionGateway,
    generate_password,
    provider_alias,
)

from novelfinder.services.resource_failure_learning import (
    ResourceFailureLearning,
)


VERSION = "1.0-j3f5e20g"


VERIFIED_STATES = {
    "verified",
}


ADULT_ALLOWED_VALUES = {
    "allowed",
    "allow",
    "permitted",
    "supported",
    "yes",
    "true",
    "legal_adult_allowed",
}


ADULT_DENIED_VALUES = {
    "denied",
    "prohibited",
    "blocked",
    "not_allowed",
    "no",
    "false",
}


def utc_now() -> str:

    return datetime.now(
        timezone.utc
    ).isoformat(
        timespec="seconds"
    )


def _clean(
    value: Any,
) -> str:

    return str(
        value or ""
    ).strip()


# J3F5E20G-R2: SQLite connections close on context exit
class _ClosingConnection(sqlite3.Connection):

    def __exit__(
        self,
        exc_type,
        exc_value,
        traceback,
    ):

        try:

            return super().__exit__(
                exc_type,
                exc_value,
                traceback,
            )

        finally:

            self.close()


class ResourceSignupOrchestrator:

    def __init__(
        self,
        root: Path | str,
    ):

        self.root = Path(
            root
        )

        self.data_dir = (
            self.root
            / "data"
            / "free_resource_hunter"
        )

        self.resource_db = (
            policy_dynamic_value('dyn_db67aef83e6d6a32cf1d90df', self.data_dir
            / "resources.sqlite")
        )

        self.signup_db = (
            self.data_dir
            / "signup_orchestrator.sqlite"
        )

        self.data_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.gateway = HumanInterventionGateway(
            self.root
        )

        # R1.4: specialized website/provider learning reuses the same
        # signup_orchestrator.sqlite database. It learns from failures without
        # adding static failure rules to the reasoning layer.
        self.failure_learning = ResourceFailureLearning(
            self.root
        )

        self._init_db()


    def _connect_signup(self):

        connection = sqlite3.connect(
            self.signup_db,
            timeout=30,
            factory=_ClosingConnection,
        )

        connection.row_factory = (
            sqlite3.Row
        )

        return connection


    def _connect_resources(self):

        connection = sqlite3.connect(
            self.resource_db,
            timeout=30,
            factory=_ClosingConnection,
        )

        connection.row_factory = (
            sqlite3.Row
        )

        return connection


    def _init_db(self):

        with self._connect_signup() as connection:

            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS signup_plans(
                    plan_id TEXT PRIMARY KEY,
                    resource_id TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    resource_name TEXT NOT NULL,
                    capability TEXT NOT NULL DEFAULT '',
                    adult_mode INTEGER NOT NULL DEFAULT 0,
                    email_alias TEXT NOT NULL DEFAULT '',
                    password_saved INTEGER NOT NULL DEFAULT 0,
                    state TEXT NOT NULL DEFAULT 'prepared',
                    blocking_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS
                idx_signup_plans_resource
                ON signup_plans(resource_id);

                CREATE INDEX IF NOT EXISTS
                idx_signup_plans_state
                ON signup_plans(state);

                CREATE TABLE IF NOT EXISTS signup_events(
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    plan_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

            connection.commit()


    def resource(
        self,
        resource_id: str,
    ) -> dict[str, Any]:

        if not self.resource_db.is_file():

            raise RuntimeError(
                "RESOURCE_DATABASE_MISSING"
            )

        with self._connect_resources() as connection:

            row = connection.execute(
                """
                SELECT *
                FROM resources
                WHERE resource_id=?
                """,
                (
                    resource_id,
                ),
            ).fetchone()

        if row is None:

            raise KeyError(
                resource_id
            )

        return dict(
            row
        )


    def _plan_id(
        self,
        resource_id: str,
        capability: str,
        adult_mode: bool,
    ) -> str:

        payload = (
            str(resource_id)
            + "|"
            + str(capability)
            + "|"
            + str(
                int(
                    adult_mode
                )
            )
        )

        return hashlib.sha256(
            payload.encode(
                "utf-8"
            )
        ).hexdigest()[
            :24
        ]


    def _event(
        self,
        plan_id: str,
        event_type: str,
        detail: str = "",
    ):

        with self._connect_signup() as connection:

            connection.execute(
                """
                INSERT INTO signup_events(
                    plan_id,
                    event_type,
                    detail,
                    created_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    plan_id,
                    event_type,
                    detail,
                    utc_now(),
                ),
            )

            connection.commit()


    def _adult_decision(
        self,
        resource: dict[str, Any],
    ) -> tuple[
        bool,
        str,
    ]:

        policy = policy_dynamic_value('dyn_447c10ece87cf920cfac8431', _clean(
            resource.get(
                "adult_content_policy"
            )
        ).casefold())

        if not policy:

            return (
                False,
                "adult_policy_unknown",
            )

        if policy in policy_dynamic_value('dyn_410fc6389e0b0f0c60582171', ADULT_ALLOWED_VALUES):

            return (
                True,
                "",
            )

        if policy in policy_dynamic_value('dyn_4c077f279d9b0442beb6e069', ADULT_DENIED_VALUES):

            return (
                False,
                "adult_policy_denied",
            )

        return (
            False,
            "adult_policy_unverified",
        )


    def eligibility(
        self,
        resource_id: str,
        *,
        adult_mode: bool = False,
        capability: str = "unknown",
    ) -> dict[str, Any]:

        resource = policy_dynamic_value('dyn_b4f51611e650c66ce428150e', self.resource(
            resource_id
        ))

        verification = _clean(
            resource.get(
                "verification_status"
            )
        ).casefold()

        free_type = _clean(
            resource.get(
                "free_type"
            )
        ).casefold()

        commercial = _clean(
            resource.get(
                "commercial_use"
            )
        ).casefold()

        reasons = []


        if verification not in VERIFIED_STATES:

            reasons.append(
                "resource_not_verified"
            )


        if free_type in {
            "",
            "unknown",
        }:

            reasons.append(
                "free_status_not_verified"
            )


        if commercial in {
            "prohibited",
            "denied",
            "not_allowed",
        }:

            reasons.append(
                "commercial_use_denied"
            )

        elif commercial not in {
            "allowed",
            "allow",
            "permitted",
            "supported",
            "yes",
            "true",
        }:

            reasons.append(
                "commercial_use_not_verified"
            )


        if adult_mode:

            allowed, adult_reason = (
                self._adult_decision(
                    resource
                )
            )

            if not allowed:

                reasons.append(
                    adult_reason
                )


        return {
            "resource_id":
                resource_id,

            "provider":
                _clean(
                    resource.get(
                        "provider"
                    )
                ),

            "resource_name":
                _clean(
                    resource.get(
                        "name"
                    )
                ),

            "capability":
                _clean(
                    capability
                ),

            "adult_mode":
                bool(
                    adult_mode
                ),

            "eligible":
                not reasons,

            "blocking_reasons":
                reasons,

            "verification_status":
                verification,

            "free_type":
                free_type,

            "commercial_use":
                commercial,

            "adult_content_policy":
                _clean(
                    resource.get(
                        "adult_content_policy"
                    )
                ),
        }


    def prepare_signup(
        self,
        resource_id: str,
        *,
        adult_mode: bool = False,
        capability: str = "unknown",
    ) -> dict[str, Any]:

        resource = policy_dynamic_value('dyn_75331a02800f53a754312ec7', self.resource(
            resource_id
        ))

        eligibility = self.eligibility(
            resource_id,
            adult_mode=adult_mode,
            capability=capability,
        )

        provider = (
            policy_dynamic_value('dyn_59de4bded036429a5e0f1607', _clean(
                resource.get(
                    "provider"
                )
            )
            or _clean(
                resource.get(
                    "name"
                )
            )
            or "unknown-provider")
        )

        name = _clean(
            resource.get(
                "name"
            )
        )

        plan_id = self._plan_id(
            resource_id,
            capability,
            adult_mode,
        )


        profile = self.gateway.profile()

        values = profile.get(
            "values"
        )

        if not isinstance(
            values,
            dict,
        ):

            values = {}


        primary_email = _clean(
            values.get(
                "primary_email"
            )
        )

        # Provider +alias compatibility has not yet
        # been authoritatively verified.
        # Fail safe by using the saved primary email.
        alias = primary_email


        password = ""

        try:

            password = self.gateway.load_secret(
                provider,
                "signup_password",
            )

        except Exception:

            password = ""


        if (
            eligibility[
                "eligible"
            ]
            and not password
        ):

            password = generate_password()

            self.gateway.save_secret(
                provider,
                "signup_password",
                password,
            )


        state = (
            "ready"
            if eligibility[
                "eligible"
            ]
            else "blocked"
        )


        blocking_reason = ",".join(
            eligibility[
                "blocking_reasons"
            ]
        )


        timestamp = utc_now()


        with self._connect_signup() as connection:

            connection.execute(
                """
                INSERT INTO signup_plans(
                    plan_id,
                    resource_id,
                    provider,
                    resource_name,
                    capability,
                    adult_mode,
                    email_alias,
                    password_saved,
                    state,
                    blocking_reason,
                    created_at,
                    updated_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?,?
                )
                ON CONFLICT(plan_id)
                DO UPDATE SET
                    provider=excluded.provider,
                    resource_name=excluded.resource_name,
                    email_alias=excluded.email_alias,
                    password_saved=excluded.password_saved,
                    state=excluded.state,
                    blocking_reason=excluded.blocking_reason,
                    updated_at=excluded.updated_at
                """,
                (
                    plan_id,
                    resource_id,
                    provider,
                    name,
                    _clean(
                        capability
                    ),
                    int(
                        adult_mode
                    ),
                    alias,
                    int(
                        bool(
                            password
                        )
                    ),
                    state,
                    blocking_reason,
                    timestamp,
                    timestamp,
                ),
            )

            connection.commit()


        self._event(
            plan_id,
            "signup_plan_prepared",
            state,
        )


        return {
            "plan_id":
                plan_id,

            "state":
                state,

            "eligible":
                eligibility[
                    "eligible"
                ],

            "blocking_reasons":
                eligibility[
                    "blocking_reasons"
                ],

            "provider":
                provider,

            "resource_name":
                name,

            "email_alias":
                alias,

            "password_saved":
                bool(
                    password
                ),

            "full_name_available":
                bool(
                    _clean(
                        values.get(
                            "full_name"
                        )
                    )
                ),

            "country_available":
                bool(
                    _clean(
                        values.get(
                            "country"
                        )
                    )
                ),

            "primary_email_available":
                bool(
                    primary_email
                ),

            "adult_mode":
                bool(
                    adult_mode
                ),

            "capability":
                _clean(
                    capability
                ),
        }


    def require_field(
        self,
        plan_id: str,
        *,
        provider: str,
        resource_id: str,
        field_name: str,
        field_type: str,
        prompt: str,
        reason: str = "",
        reusable: bool = False,
    ) -> str:

        existing = self.gateway.best_known_value(
            provider=provider,
            field_name=field_name,
            secret=(
                field_type
                in {
                    "password",
                    "api_key",
                    "token",
                    "recovery_code",
                }
            ),
        )


        if existing:

            self._event(
                plan_id,
                "field_reused",
                field_name,
            )

            return "already_available"


        request_id = self.gateway.request(
            provider=provider,
            resource_id=resource_id,
            field_name=field_name,
            field_type=field_type,
            prompt=prompt,
            reason=reason,
            required=True,
            reusable=reusable,
        )


        with self._connect_signup() as connection:

            connection.execute(
                """
                UPDATE signup_plans
                SET
                    state='waiting_human',
                    updated_at=?
                WHERE plan_id=?
                """,
                (
                    utc_now(),
                    plan_id,
                ),
            )

            connection.commit()


        self._event(
            plan_id,
            "human_field_requested",
            field_name,
        )


        return request_id


    def pending_plans(
        self,
    ) -> list[dict[str, Any]]:

        with self._connect_signup() as connection:

            rows = connection.execute(
                """
                SELECT *
                FROM signup_plans
                WHERE state IN(
                    'ready',
                    'waiting_human',
                    'blocked'
                )
                ORDER BY updated_at DESC
                """
            ).fetchall()

        return [
            dict(row)
            for row in rows
        ]


    def mark_registration_result(
        self,
        plan_id: str,
        *,
        success: bool,
        detail: str = "",
    ):

        state = (
            "registered"
            if success
            else "registration_failed"
        )

        with self._connect_signup() as connection:

            plan = connection.execute(
                """
                SELECT *
                FROM signup_plans
                WHERE plan_id=?
                """,
                (
                    plan_id,
                ),
            ).fetchone()

            connection.execute(
                """
                UPDATE signup_plans
                SET
                    state=?,
                    updated_at=?
                WHERE plan_id=?
                """,
                (
                    state,
                    utc_now(),
                    plan_id,
                ),
            )

            connection.commit()


        self._event(
            plan_id,
            state,
            detail,
        )


        if plan is not None:

            provider = policy_dynamic_value('dyn_d046766373e49bec794c54b0', _clean(
                plan[
                    "provider"
                ]
            ) or "unknown-provider")

            context = {
                "plan_id":
                    plan_id,

                "resource_id":
                    _clean(
                        plan[
                            "resource_id"
                        ]
                    ),

                "capability":
                    _clean(
                        plan[
                            "capability"
                        ]
                    ),
            }

            if success:

                self.failure_learning.observe_success(
                    provider=provider,
                    stage="registration",
                    detail=detail or state,
                    context=context,
                )

            else:

                self.failure_learning.observe_failure(
                    provider=provider,
                    stage="registration",
                    error_type="registration_failed",
                    error_text=detail or state,
                    context=context,
                )


    def learning_context(
        self,
        plan_id: str,
        *,
        detail: str = "",
    ) -> dict[str, Any]:

        with self._connect_signup() as connection:

            plan = connection.execute(
                """
                SELECT *
                FROM signup_plans
                WHERE plan_id=?
                """,
                (
                    plan_id,
                ),
            ).fetchone()

        if plan is None:
            raise KeyError(
                plan_id
            )

        provider = policy_dynamic_value('dyn_dd57ef6553f18236a568ed39', _clean(
            plan[
                "provider"
            ]
        ) or "unknown-provider")

        failure = self.failure_learning.observe_failure(
            provider=provider,
            stage="registration",
            error_type="registration_obstacle",
            error_text=detail or "registration_obstacle",
            context={
                "plan_id":
                    plan_id,

                "resource_id":
                    _clean(
                        plan[
                            "resource_id"
                        ]
                    ),

                "capability":
                    _clean(
                        plan[
                            "capability"
                        ]
                    ),
            },
        )

        return self.failure_learning.adaptive_plan(
            str(
                failure[
                    "case_id"
                ]
            )
        )



__all__ = [
    "ResourceSignupOrchestrator",
]
