from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
import hashlib
import json
import re
import sqlite3


VERSION = "1.0-j3f5e20n-r4"


CODE_PATTERNS = (
    re.compile(
        r"\b(\d{6})\b"
    ),
    re.compile(
        r"\b(\d{4,8})\b"
    ),
)


URL_PATTERN = re.compile(
    r"https://[^\s<>\"']+",
    re.IGNORECASE,
)


class EmailVerificationCoordinator:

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

        self.database = (
            self.data_dir
            / "email_verification.sqlite"
        )

        self.config_path = (
            self.data_dir
            / "email_verification_config.json"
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

        self.data_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        with self._connect() as connection:

            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS
                verification_sessions(
                    session_id TEXT PRIMARY KEY,
                    provider TEXT NOT NULL,
                    provider_domain TEXT NOT NULL,
                    mailbox_address_hash TEXT NOT NULL DEFAULT '',
                    state TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS
                verification_messages(
                    message_fingerprint TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    sender_domain TEXT NOT NULL,
                    subject TEXT NOT NULL DEFAULT '',
                    received_at TEXT NOT NULL DEFAULT '',
                    code_detected INTEGER NOT NULL DEFAULT 0,
                    link_detected INTEGER NOT NULL DEFAULT 0,
                    accepted INTEGER NOT NULL DEFAULT 0,
                    rejection_reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )

            connection.commit()


    def utc_now(self) -> str:

        return datetime.now(
            timezone.utc
        ).isoformat(
            timespec="seconds"
        )


    def config(self) -> dict[str, Any]:

        if not self.config_path.is_file():

            return {}


        try:

            value = json.loads(
                self.config_path.read_text(
                    encoding="utf-8-sig"
                )
            )

        except Exception:

            return {}


        return (
            value
            if isinstance(
                value,
                dict,
            )
            else {}
        )


    def mailbox_status(
        self,
    ) -> dict[str, Any]:

        cfg = self.config()

        mailbox = (
            cfg.get(
                "mailbox"
            )
            or {}
        )

        address = str(
            mailbox.get(
                "address"
            )
            or ""
        ).strip()

        configured = bool(
            mailbox.get(
                "configured"
            )
        )


        if not (
            configured
            and address
            and "@"
            in address
        ):

            return {
                "configured":
                    False,

                "ready":
                    False,

                "reason":
                    "MAILBOX_REQUIRED",
            }


        from novelfinder.services.resource_identity_autonomy_policy import (
            ResourceIdentityAutonomyPolicy,
        )


        identity_policy = (
            policy_dynamic_value('dyn_70ec32ee1e8bbb2b35aa9396', ResourceIdentityAutonomyPolicy(
                self.root
            ))
        )


        if not identity_policy.email_allowed(
            address
        ):

            return {
                "configured":
                    True,

                "ready":
                    False,

                "reason":
                    "MAILBOX_QUARANTINED",
            }


        return {
            "configured":
                True,

            "ready":
                True,

            "reason":
                "READY",
        }


    def create_session(
        self,
        *,
        provider: str,
        provider_domain: str,
    ) -> str:

        status = self.mailbox_status()


        if not status[
            "ready"
        ]:

            raise RuntimeError(
                status[
                    "reason"
                ]
            )


        cfg = self.config()

        mailbox = (
            cfg.get(
                "mailbox"
            )
            or {}
        )

        address = str(
            mailbox.get(
                "address"
            )
            or ""
        ).strip()


        session_id = hashlib.sha256(
            (
                provider.casefold()
                + "|"
                + provider_domain.casefold()
                + "|"
                + address.casefold()
                + "|"
                + self.utc_now()
            ).encode(
                "utf-8"
            )
        ).hexdigest()[:32]


        mailbox_hash = hashlib.sha256(
            address.casefold().encode(
                "utf-8"
            )
        ).hexdigest()


        with self._connect() as connection:

            connection.execute(
                """
                INSERT INTO verification_sessions(
                    session_id,
                    provider,
                    provider_domain,
                    mailbox_address_hash,
                    state,
                    created_at,
                    updated_at
                )
                VALUES(
                    ?,?,?,?,?,?,?
                )
                """,
                (
                    session_id,
                    provider,
                    provider_domain,
                    mailbox_hash,
                    "waiting_for_message",
                    self.utc_now(),
                    self.utc_now(),
                ),
            )

            connection.commit()


        return session_id


    def sender_domain(
        self,
        sender: str,
    ) -> str:

        value = str(
            sender or ""
        ).strip().casefold()


        if "<" in value and ">" in value:

            value = value.split(
                "<",
                1,
            )[1].split(
                ">",
                1,
            )[0]


        if "@" not in value:

            return ""


        return value.rsplit(
            "@",
            1,
        )[1].strip()


    def domain_matches_provider(
        self,
        sender_domain: str,
        provider_domain: str,
    ) -> bool:

        sender = str(
            sender_domain or ""
        ).strip(
            "."
        ).casefold()

        provider = policy_dynamic_value('dyn_2894868ec04e99808f27156c', str(
            provider_domain or ""
        ).strip(
            "."
        ).casefold())


        if not sender or not provider:

            return False


        # console.groq.com -> groq.com
        provider_parts = policy_dynamic_value('dyn_20df9118f6e0c51256149645', provider.split(
            "."
        ))


        if len(
            provider_parts
        ) >= 2:

            family = ".".join(
                provider_parts[-2:]
            )

        else:

            family = provider


        return (
            sender == family
            or sender.endswith(
                "."
                + family
            )
        )


    def extract_code(
        self,
        text: str,
    ) -> str:

        value = str(
            text or ""
        )


        for pattern in CODE_PATTERNS:

            match = pattern.search(
                value
            )


            if match:

                return str(
                    match.group(
                        1
                    )
                )


        return ""


    def extract_links(
        self,
        text: str,
    ) -> list[str]:

        links = []


        for raw in URL_PATTERN.findall(
            str(
                text or ""
            )
        ):

            link = raw.rstrip(
                ".,);]"
            )


            if link not in links:

                links.append(
                    link
                )


        return links


    def verified_provider_links(
        self,
        text: str,
        provider_domain: str,
    ) -> list[str]:

        valid = []


        for link in self.extract_links(
            text
        ):

            try:

                host = (
                    urlparse(
                        link
                    )
                    .hostname
                    or ""
                )

            except Exception:

                continue


            if self.domain_matches_provider(
                host,
                provider_domain,
            ):

                valid.append(
                    link
                )


        return valid


    def evaluate_message(
        self,
        *,
        session_id: str,
        sender: str,
        subject: str,
        body: str,
        provider_domain: str,
        received_at: str = "",
    ) -> dict[str, Any]:

        sender_domain = (
            self.sender_domain(
                sender
            )
        )


        if not self.domain_matches_provider(
            sender_domain,
            provider_domain,
        ):

            return {
                "accepted":
                    False,

                "reason":
                    "SENDER_DOMAIN_MISMATCH",

                "code":
                    "",

                "links":
                    [],
            }


        combined = (
            str(
                subject or ""
            )
            + "\n"
            + str(
                body or ""
            )
        )


        code = self.extract_code(
            combined
        )

        links = self.verified_provider_links(
            combined,
            provider_domain,
        )


        if not code and not links:

            return {
                "accepted":
                    False,

                "reason":
                    "NO_VERIFICATION_ARTIFACT",

                "code":
                    "",

                "links":
                    [],
            }


        fingerprint = hashlib.sha256(
            (
                session_id
                + "|"
                + sender_domain
                + "|"
                + str(
                    subject or ""
                )
                + "|"
                + str(
                    received_at or ""
                )
            ).encode(
                "utf-8"
            )
        ).hexdigest()


        with self._connect() as connection:

            connection.execute(
                """
                INSERT OR IGNORE INTO
                verification_messages(
                    message_fingerprint,
                    session_id,
                    sender_domain,
                    subject,
                    received_at,
                    code_detected,
                    link_detected,
                    accepted,
                    rejection_reason,
                    created_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?
                )
                """,
                (
                    fingerprint,
                    session_id,
                    sender_domain,
                    str(
                        subject or ""
                    )[:500],
                    str(
                        received_at or ""
                    ),
                    int(
                        bool(
                            code
                        )
                    ),
                    int(
                        bool(
                            links
                        )
                    ),
                    1,
                    "",
                    self.utc_now(),
                ),
            )

            connection.commit()


        return {
            "accepted":
                True,

            "reason":
                "VERIFICATION_ARTIFACT_READY",

            "code":
                code,

            "links":
                links,
        }


    def governor_decision(
        self,
        *,
        verification_complete: bool,
    ) -> dict[str, Any]:

        from novelfinder.services.operational_autonomy_governor import (
            OperationalAutonomyGovernor,
        )


        governor = OperationalAutonomyGovernor(
            self.root
        )


        return governor.decide(
            "verification_gate",
            verification_complete=verification_complete,
        )


__all__ = [
    "EmailVerificationCoordinator",
]
