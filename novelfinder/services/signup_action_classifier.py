from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import hashlib
import json
import sqlite3


VERSION = "1.0-j3f5e20m-r2"

PROVIDER_DOMAIN = "console.groq.com"

SERVICES_AGREEMENT = (
    "https://console.groq.com/docs/legal/services-agreement"
)

PRIVACY_POLICY = "https://console.groq.com/docs/legal/privacy-policy"

COOKIE_POLICY = "https://console.groq.com/docs/legal/cookie-policy"


def utc_now() -> str:

    return datetime.now(
        timezone.utc
    ).isoformat(
        timespec="seconds"
    )


class SignupActionClassifier:

    def __init__(
        self,
        root: Path | str,
    ):

        self.root = Path(
            root
        )

        self.database = (
            self.root
            / "data"
            / "free_resource_hunter"
            / "resources.sqlite"
        )

        self._init_db()


    def _connect(self):

        connection = sqlite3.connect(
            self.database,
            timeout=30,
        )

        connection.row_factory = (
            sqlite3.Row
        )

        return connection


    def _init_db(self):

        connection = self._connect()

        try:

            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS signup_action_classification(
                    classification_id TEXT PRIMARY KEY,
                    provider_domain TEXT NOT NULL,
                    element_id TEXT NOT NULL,
                    action_class TEXT NOT NULL,
                    action_name TEXT NOT NULL,
                    consequential INTEGER NOT NULL DEFAULT 0,
                    human_approval_required INTEGER NOT NULL DEFAULT 0,
                    safe_to_observe INTEGER NOT NULL DEFAULT 1,
                    safe_to_execute_automatically INTEGER NOT NULL DEFAULT 0,
                    reasoning TEXT NOT NULL,
                    classified_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signup_legal_gate(
                    provider_domain TEXT PRIMARY KEY,
                    services_agreement_url TEXT NOT NULL,
                    privacy_policy_url TEXT NOT NULL,
                    cookie_policy_url TEXT NOT NULL,
                    acceptance_required INTEGER NOT NULL DEFAULT 1,
                    human_approval_required INTEGER NOT NULL DEFAULT 1,
                    approval_state TEXT NOT NULL DEFAULT 'pending',
                    automatic_acceptance INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                """
            )

            connection.commit()

        finally:

            connection.close()


    def latest_elements(
        self,
    ) -> list[dict[str, Any]]:

        connection = self._connect()

        try:

            run = connection.execute(
                """
                SELECT run_id
                FROM signup_surface_runs
                WHERE provider_domain=?
                ORDER BY observed_at DESC
                LIMIT 1
                """,
                (
                    PROVIDER_DOMAIN,
                ),
            ).fetchone()


            if run is None:

                raise RuntimeError(
                    "SIGNUP_SURFACE_RUN_MISSING"
                )


            rows = connection.execute(
                """
                SELECT *
                FROM signup_surface_elements
                WHERE run_id=?
                ORDER BY observed_at, element_id
                """,
                (
                    run[
                        "run_id"
                    ],
                ),
            ).fetchall()


            return [
                dict(row)
                for row in rows
            ]


        finally:

            connection.close()


    def classify(
        self,
        element: dict[str, Any],
    ) -> dict[str, Any]:

        tag = str(
            element.get(
                "tag_name",
                ""
            )
        ).casefold()

        element_type = str(
            element.get(
                "type_value",
                ""
            )
        ).casefold()

        text = str(
            element.get(
                "text_value",
                ""
            )
        ).strip()

        text_lower = text.casefold()

        href = str(
            element.get(
                "href",
                ""
            )
        ).casefold()


        result = {
            "action_class":
                "passive_control",

            "action_name":
                text or tag,

            "consequential":
                False,

            "human_approval_required":
                False,

            "safe_to_observe":
                True,

            "safe_to_execute_automatically":
                False,

            "reasoning":
                "Observed DOM control; no automatic action authorized.",
        }


        if (
            tag == "input"
            and element_type == "email"
        ):

            result.update(
                {
                    "action_class":
                        "identity_input",

                    "action_name":
                        "email",

                    "reasoning":
                        (
                            "Required email identity field. "
                            "May be populated only during an "
                            "authorized signup execution."
                        ),
                }
            )


        elif (
            tag == "button"
            and text_lower
            == "continue with email"
        ):

            result.update(
                {
                    "action_class":
                        "signup_submit",

                    "action_name":
                        "continue_with_email",

                    "consequential":
                        True,

                    "human_approval_required":
                        False,

                    "safe_to_execute_automatically":
                        True,

                    "reasoning":
                        (
                            "Normal signup submission is operationally "
                            "automatic. A separate legal, verification, "
                            "financial or destructive gate may still "
                            "stop execution when encountered."
                        ),
                }
            )


        elif (
            tag == "button"
            and text_lower
            == "continue with google"
        ):

            result.update(
                {
                    "action_class":
                        "oauth_start",

                    "action_name":
                        "google",

                    "consequential":
                        True,

                    "human_approval_required":
                        False,

                    "safe_to_execute_automatically":
                        True,

                    "reasoning":
                        (
                            "OAuth start is an operational action and "
                            "may execute automatically. Any provider "
                            "verification or legal gate remains separate."
                        ),
                }
            )


        elif (
            tag == "button"
            and text_lower
            == "continue with github"
        ):

            result.update(
                {
                    "action_class":
                        "oauth_start",

                    "action_name":
                        "github",

                    "consequential":
                        True,

                    "human_approval_required":
                        False,

                    "safe_to_execute_automatically":
                        True,

                    "reasoning":
                        (
                            "OAuth start is an operational action and "
                            "may execute automatically. Any provider "
                            "verification or legal gate remains separate."
                        ),
                }
            )


        elif (
            tag == "button"
            and text_lower
            == "continue with sso"
        ):

            result.update(
                {
                    "action_class":
                        "sso_start",

                    "action_name":
                        "sso",

                    "consequential":
                        True,

                    "human_approval_required":
                        True,

                    "reasoning":
                        (
                            "Starts SSO authentication flow. "
                            "Observer must not launch it."
                        ),
                }
            )


        elif (
            tag == "button"
            and text_lower
            == "accept all"
        ):

            result.update(
                {
                    "action_class":
                        "cookie_consent",

                    "action_name":
                        "accept_all",

                    "consequential":
                        True,

                    "human_approval_required":
                        True,

                    "reasoning":
                        (
                            "Cookie preference decision. "
                            "Not part of account creation and "
                            "must not be treated as signup submit."
                        ),
                }
            )


        elif (
            tag == "button"
            and text_lower
            == "reject all"
        ):

            result.update(
                {
                    "action_class":
                        "cookie_consent",

                    "action_name":
                        "reject_all",

                    "consequential":
                        True,

                    "human_approval_required":
                        True,

                    "reasoning":
                        (
                            "Cookie preference decision. "
                            "Not part of account creation."
                        ),
                }
            )


        elif (
            tag == "button"
            and text_lower
            == "customize my choices"
        ):

            result.update(
                {
                    "action_class":
                        "cookie_preferences",

                    "action_name":
                        "customize",

                    "consequential":
                        False,

                    "human_approval_required":
                        True,

                    "reasoning":
                        (
                            "Opens cookie preference interface."
                        ),
                }
            )


        elif (
            tag == "a"
            and (
                "services-agreement"
                in href
                or text_lower
                == "services agreement"
            )
        ):

            result.update(
                {
                    "action_class":
                        "legal_document",

                    "action_name":
                        "services_agreement",

                    "safe_to_execute_automatically":
                        True,

                    "reasoning":
                        (
                            "Reading the legal document is "
                            "non-consequential; accepting it is not."
                        ),
                }
            )


        elif (
            tag == "a"
            and (
                "privacy-policy"
                in href
                or text_lower
                == "privacy policy"
            )
        ):

            result.update(
                {
                    "action_class":
                        "legal_document",

                    "action_name":
                        "privacy_policy",

                    "safe_to_execute_automatically":
                        True,

                    "reasoning":
                        (
                            "Reading the privacy policy is "
                            "non-consequential."
                        ),
                }
            )


        elif (
            tag == "a"
            and (
                "cookie-policy"
                in href
                or text_lower
                == "cookie policy"
            )
        ):

            result.update(
                {
                    "action_class":
                        "legal_document",

                    "action_name":
                        "cookie_policy",

                    "safe_to_execute_automatically":
                        True,

                    "reasoning":
                        (
                            "Reading the cookie policy is "
                            "non-consequential."
                        ),
                }
            )


        return result


    def run(
        self,
    ) -> dict[str, Any]:

        elements = self.latest_elements()

        classifications = []


        connection = self._connect()

        try:

            for element in elements:

                classification = self.classify(
                    element
                )


                classification_id = hashlib.sha256(
                    (
                        PROVIDER_DOMAIN
                        + "|"
                        + str(
                            element[
                                "element_id"
                            ]
                        )
                        + "|"
                        + classification[
                            "action_class"
                        ]
                        + "|"
                        + classification[
                            "action_name"
                        ]
                    ).encode(
                        "utf-8"
                    )
                ).hexdigest()[:32]


                connection.execute(
                    """
                    INSERT INTO signup_action_classification(
                        classification_id,
                        provider_domain,
                        element_id,
                        action_class,
                        action_name,
                        consequential,
                        human_approval_required,
                        safe_to_observe,
                        safe_to_execute_automatically,
                        reasoning,
                        classified_at
                    )
                    VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?
                    )
                    ON CONFLICT(classification_id)
                    DO UPDATE SET
                        consequential=excluded.consequential,
                        human_approval_required=excluded.human_approval_required,
                        safe_to_observe=excluded.safe_to_observe,
                        safe_to_execute_automatically=excluded.safe_to_execute_automatically,
                        reasoning=excluded.reasoning,
                        classified_at=excluded.classified_at
                    """,
                    (
                        classification_id,
                        PROVIDER_DOMAIN,
                        element[
                            "element_id"
                        ],
                        classification[
                            "action_class"
                        ],
                        classification[
                            "action_name"
                        ],
                        int(
                            classification[
                                "consequential"
                            ]
                        ),
                        int(
                            classification[
                                "human_approval_required"
                            ]
                        ),
                        int(
                            classification[
                                "safe_to_observe"
                            ]
                        ),
                        int(
                            classification[
                                "safe_to_execute_automatically"
                            ]
                        ),
                        classification[
                            "reasoning"
                        ],
                        utc_now(),
                    ),
                )


                classifications.append(
                    {
                        "element":
                            element,

                        "classification":
                            classification,
                    }
                )


            connection.execute(
                """
                INSERT INTO signup_legal_gate(
                    provider_domain,
                    services_agreement_url,
                    privacy_policy_url,
                    cookie_policy_url,
                    acceptance_required,
                    human_approval_required,
                    approval_state,
                    automatic_acceptance,
                    updated_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?
                )
                ON CONFLICT(provider_domain)
                DO UPDATE SET
                    services_agreement_url=excluded.services_agreement_url,
                    privacy_policy_url=excluded.privacy_policy_url,
                    cookie_policy_url=excluded.cookie_policy_url,
                    acceptance_required=excluded.acceptance_required,
                    human_approval_required=excluded.human_approval_required,
                    automatic_acceptance=excluded.automatic_acceptance,
                    updated_at=excluded.updated_at
                """,
                (
                    PROVIDER_DOMAIN,
                    SERVICES_AGREEMENT,
                    PRIVACY_POLICY,
                    COOKIE_POLICY,
                    1,
                    1,
                    "pending",
                    0,
                    utc_now(),
                ),
            )


            connection.commit()


        finally:

            connection.close()


        signup_submit = [
            item
            for item in classifications
            if item[
                "classification"
            ][
                "action_class"
            ]
            == "signup_submit"
        ]


        oauth = [
            item
            for item in classifications
            if item[
                "classification"
            ][
                "action_class"
            ]
            == "oauth_start"
        ]


        cookie = [
            item
            for item in classifications
            if item[
                "classification"
            ][
                "action_class"
            ]
            in {
                "cookie_consent",
                "cookie_preferences",
            }
        ]


        legal = [
            item
            for item in classifications
            if item[
                "classification"
            ][
                "action_class"
            ]
            == "legal_document"
        ]


        return {
            "version":
                VERSION,

            "provider":
                "Groq",

            "provider_domain":
                PROVIDER_DOMAIN,

            "signup_submit_count":
                len(
                    signup_submit
                ),

            "oauth_action_count":
                len(
                    oauth
                ),

            "cookie_action_count":
                len(
                    cookie
                ),

            "legal_document_count":
                len(
                    legal
                ),

            "terms_gate": {
                "acceptance_required":
                    True,

                "human_approval_required":
                    True,

                "approval_state":
                    "pending",

                "automatic_acceptance":
                    False,
            },

            "signup_submit":
                signup_submit,

            "oauth_actions":
                oauth,

            "cookie_actions":
                cookie,

            "legal_documents":
                legal,

            "email_submit_automatic":
                False,

            "oauth_automatic":
                False,

            "terms_automatic":
                False,

            "account_created":
                False,

            "form_submitted":
                False,

            "credentials_entered":
                False,

            "classified_at":
                utc_now(),
        }


__all__ = [
    "SignupActionClassifier",
]
