from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from datetime import datetime, timezone
from html import unescape
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
import hashlib
import json
import re
import sqlite3
import time


VERSION = "1.0-j3f5e20k-r3"


CARD_NOT_REQUIRED_PATTERNS = (
    r"\bno\s+credit\s+card\s+required\b",
    r"\bno\s+credit\s+card\s+needed\b",
    r"\bwithout\s+(?:a\s+)?credit\s+card\b",
    r"\bno\s+card\s+required\b",
    r"\bstart\s+(?:for\s+)?free\s+without\s+(?:a\s+)?credit\s+card\b",
    r"\btry\s+(?:it\s+)?free\s+without\s+(?:a\s+)?credit\s+card\b",
)


CARD_REQUIRED_PATTERNS = (
    r"\bcredit\s+card\s+(?:is\s+)?required\b",
    r"\brequires?\s+(?:a\s+)?credit\s+card\b",
    r"\bpayment\s+method\s+(?:is\s+)?required\b",
    r"\bbilling\s+method\s+(?:is\s+)?required\b",
    r"\bcard\s+on\s+file\s+(?:is\s+)?required\b",
)


PHONE_REQUIRED_PATTERNS = (
    r"\bphone\s+number\s+(?:is\s+)?required\b",
    r"\bphone\s+verification\s+(?:is\s+)?required\b",
    r"\bsms\s+verification\s+(?:is\s+)?required\b",
)


PHONE_NOT_REQUIRED_PATTERNS = (
    r"\bno\s+phone\s+number\s+required\b",
    r"\bno\s+phone\s+verification\s+required\b",
)


IDENTITY_REQUIRED_PATTERNS = (
    r"\bidentity\s+verification\s+(?:is\s+)?required\b",
    r"\bkyc\s+(?:is\s+)?required\b",
    r"\bgovernment[- ]issued\s+id\s+(?:is\s+)?required\b",
)


IDENTITY_NOT_REQUIRED_PATTERNS = (
    r"\bno\s+identity\s+verification\s+required\b",
    r"\bno\s+kyc\s+required\b",
)


SIGNUP_PATHS = (
    "",
    "/pricing",
    "/plans",
    "/signup",
    "/sign-up",
    "/register",
    "/registration",
    "/billing",
    "/account",
    "/faq",
    "/help",
    "/docs",
    "/documentation",
)


def utc_now() -> str:

    return datetime.now(
        timezone.utc
    ).isoformat(
        timespec="seconds"
    )


def clean(
    value: Any,
    limit: int = 50,
) -> str:

    return str(
        value or ""
    ).strip()[:limit]


def host_of(
    url: str,
) -> str:

    try:

        host = (
            urlparse(
                clean(url)
            )
            .netloc
            .casefold()
        )


        if host.startswith(
            "www."
        ):

            host = host[4:]


        return host


    except Exception:

        return ""


def family(
    host: str,
) -> str:

    parts = [
        item
        for item in clean(
            host
        ).casefold().split(".")
        if item
    ]


    if len(parts) <= 2:

        return ".".join(
            parts
        )


    if (
        len(parts[-1]) == 2
        and parts[-2] in {
            "co",
            "com",
            "net",
            "org",
            "gov",
            "ac",
        }
        and len(parts) >= 3
    ):

        return ".".join(
            parts[-3:]
        )


    return ".".join(
        parts[-2:]
    )


def same_family(
    first: str,
    second: str,
) -> bool:

    if not first or not second:

        return False


    if first == second:

        return True


    if first.endswith(
        "."
        + second
    ):

        return True


    if second.endswith(
        "."
        + first
    ):

        return True


    return (
        family(first)
        == family(second)
    )


def strip_html(
    html: str,
) -> str:

    value = re.sub(
        r"(?is)<script.*?>.*?</script>",
        " ",
        html,
    )

    value = re.sub(
        r"(?is)<style.*?>.*?</style>",
        " ",
        value,
    )

    value = re.sub(
        r"(?s)<[^>]+>",
        " ",
        value,
    )


    value = unescape(
        value
    )


    return re.sub(
        r"\s+",
        " ",
        value,
    ).strip()


def fetch(
    url: str,
    timeout: int = 2,
) -> dict[str, Any]:

    result = {
        "ok":
            False,

        "status":
            None,

        "final_url":
            "",

        "text":
            "",

        "error":
            "",
    }


    try:

        request = Request(
            url,
            headers={
                "User-Agent":
                    "Mozilla/5.0 "
                    "(Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 "
                    "(KHTML, like Gecko) "
                    "Chrome/142 Safari/537.36",

                "Accept":
                    "text/html,"
                    "application/xhtml+xml,"
                    "text/plain;q=0.9,"
                    "*/*;q=0.5",
            },
        )


        with urlopen(
            request,
            timeout=timeout,
        ) as response:

            raw = response.read(
                1_500_000
            )

            result[
                "status"
            ] = getattr(
                response,
                "status",
                None,
            )

            result[
                "final_url"
            ] = response.geturl()


        result[
            "text"
        ] = strip_html(
            raw.decode(
                "utf-8",
                errors="replace",
            )
        )


        result[
            "ok"
        ] = True


    except (
        HTTPError,
        URLError,
        TimeoutError,
        OSError,
    ) as exc:

        result[
            "error"
        ] = (
            type(exc).__name__
            + ": "
            + str(exc)
        )


        if isinstance(
            exc,
            HTTPError,
        ):

            result[
                "status"
            ] = exc.code


    return result


def matches(
    text: str,
    patterns,
) -> list[str]:

    result = []


    for pattern in patterns:

        match = re.search(
            pattern,
            text,
            flags=re.IGNORECASE,
        )


        if match:

            result.append(
                match.group(0)[:300]
            )


    return result


class ZeroCostSignupResolver:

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


    def _connect(self):

        connection = sqlite3.connect(
            self.database,
            timeout=30,
        )

        connection.row_factory = (
            sqlite3.Row
        )

        return connection


    def candidates(
        self,
    ) -> list[dict[str, Any]]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT DISTINCT
                    p.provider_domain,
                    p.provider_name,
                    p.official_root_url,

                    f.state AS free_state,
                    c.state AS commercial_state,

                    COALESCE(
                        card.state,
                        'unknown'
                    ) AS card_state

                FROM provider_resolution p

                JOIN provider_claim_state f
                  ON f.provider_domain=p.provider_domain
                 AND f.claim='free_tier'

                JOIN provider_claim_state c
                  ON c.provider_domain=p.provider_domain
                 AND c.claim='commercial_use'

                LEFT JOIN provider_claim_state card
                  ON card.provider_domain=p.provider_domain
                 AND card.claim='card_required'

                WHERE f.state='positive'
                  AND c.state='positive'
                  AND COALESCE(
                        card.state,
                        'unknown'
                      ) <> 'negative'

                ORDER BY
                    CASE
                        WHEN p.zero_cost_eligible=1
                        THEN 0
                        ELSE 1
                    END,
                    p.provider_domain
                """
            ).fetchall()


            return [
                dict(row)
                for row in rows
            ]


        finally:

            connection.close()


    def existing_pages(
        self,
        provider_domain: str,
    ) -> list[str]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT DISTINCT
                    final_url
                FROM official_discovered_pages
                WHERE provider_domain=?
                  AND fetch_ok=1
                  AND final_url <> ''
                ORDER BY final_url
                """,
                (
                    provider_domain,
                ),
            ).fetchall()


            return [
                clean(
                    row[
                        0
                    ]
                )
                for row in rows
                if clean(
                    row[
                        0
                    ]
                )
            ]


        finally:

            connection.close()


    def record(
        self,
        *,
        provider_domain: str,
        claim: str,
        finding: str,
        url: str,
        marker: str,
        status: int | None,
    ):

        identity = hashlib.sha256(
            (
                provider_domain
                + "|"
                + claim
                + "|"
                + finding
                + "|"
                + url
                + "|"
                + marker
            ).encode(
                "utf-8"
            )
        ).hexdigest()[:32]


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO claim_evidence(
                    evidence_id,
                    provider_domain,
                    claim,
                    finding,
                    source_url,
                    final_url,
                    page_type,
                    official,
                    http_status,
                    marker,
                    observed_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?
                )
                ON CONFLICT(evidence_id)
                DO UPDATE SET
                    http_status=excluded.http_status,
                    observed_at=excluded.observed_at
                """,
                (
                    identity,
                    provider_domain,
                    claim,
                    finding,
                    url,
                    url,
                    "signup_requirement",
                    1,
                    status,
                    marker,
                    utc_now(),
                ),
            )

            connection.commit()


        finally:

            connection.close()


    def urls(
        self,
        provider: dict[str, Any],
    ) -> list[str]:

        provider_domain = policy_dynamic_value('dyn_2d053f09730217dede44099e', clean(
            provider[
                "provider_domain"
            ]
        ))


        root = clean(
            provider.get(
                "official_root_url"
            )
        )


        if not root:

            root = (
                "https://"
                + provider_domain
                + "/"
            )


        values = []


        values.extend(
            self.existing_pages(
                provider_domain
            )
        )


        for suffix in SIGNUP_PATHS:

            values.append(
                urljoin(
                    root,
                    suffix,
                )
            )


        seen = set()
        output = []


        for url in values:

            url = clean(
                url
            )


            if not url:

                continue


            if url in seen:

                continue


            seen.add(
                url
            )


            output.append(
                url
            )


        return output[:40]


    def resolve_provider(
        self,
        provider: dict[str, Any],
    ) -> dict[str, Any]:

        provider_domain = policy_dynamic_value('dyn_30e01ca9bb7aaf7569d2f6b1', clean(
            provider[
                "provider_domain"
            ]
        ))


        pages_attempted = 0
        pages_success = 0
        evidence_added = 0


        for url in self.urls(
            provider
        ):

            pages_attempted += 1


            fetched = fetch(
                url
            )


            if not fetched.get(
                "ok"
            ):

                continue


            final_url = clean(
                fetched.get(
                    "final_url"
                )
                or url
            )


            if not same_family(
                provider_domain,
                host_of(
                    final_url
                ),
            ):

                continue


            pages_success += 1


            text = clean(
                fetched.get(
                    "text"
                ),
                500000,
            )


            checks = (
                (
                    "card_required",
                    "negative",
                    CARD_NOT_REQUIRED_PATTERNS,
                ),

                (
                    "card_required",
                    "positive",
                    CARD_REQUIRED_PATTERNS,
                ),

                (
                    "phone_required",
                    "negative",
                    PHONE_NOT_REQUIRED_PATTERNS,
                ),

                (
                    "phone_required",
                    "positive",
                    PHONE_REQUIRED_PATTERNS,
                ),

                (
                    "identity_required",
                    "negative",
                    IDENTITY_NOT_REQUIRED_PATTERNS,
                ),

                (
                    "identity_required",
                    "positive",
                    IDENTITY_REQUIRED_PATTERNS,
                ),
            )


            for claim, finding, patterns in checks:

                for marker in matches(
                    text,
                    patterns,
                ):

                    self.record(
                        provider_domain=provider_domain,
                        claim=claim,
                        finding=finding,
                        url=final_url,
                        marker=marker,
                        status=fetched.get(
                            "status"
                        ),
                    )

                    evidence_added += 1


            time.sleep(
                0.08
            )


        return {
            "provider_domain":
                provider_domain,

            "pages_attempted":
                pages_attempted,

            "pages_success":
                pages_success,

            "evidence_added":
                evidence_added,
        }


    def run(
        self,
    ) -> dict[str, Any]:

        candidates = self.candidates()

        results = []


        for index, provider in enumerate(
            candidates,
            start=1,
        ):

            domain = clean(
                provider[
                    "provider_domain"
                ]
            )


            print(
                "CHECK|"
                + str(index)
                + "/"
                + str(
                    len(
                        candidates
                    )
                )
                + "|"
                + domain
            )


            result = self.resolve_provider(
                provider
            )


            results.append(
                result
            )


            print(
                "RESULT|pages="
                + str(
                    result[
                        "pages_success"
                    ]
                )
                + "|evidence="
                + str(
                    result[
                        "evidence_added"
                    ]
                )
            )


        from novelfinder.services.resource_evidence_resolver import (
            ResourceEvidenceResolver,
            CLAIM_RULES,
        )


        resolver = ResourceEvidenceResolver(
            self.root
        )


        all_providers = policy_dynamic_value('dyn_a1d503761e4cf872d835662b', set(
            clean(
                item[
                    "provider_domain"
                ]
            )
            for item in candidates
        ))


        for provider_domain in all_providers:

            for claim in CLAIM_RULES:

                resolver.evaluate_claim(
                    provider_domain,
                    claim,
                )


        promoted = 0


        for provider_domain in all_providers:

            claims = {
                claim:
                    resolver.evaluate_claim(
                        provider_domain,
                        claim,
                    )
                for claim in CLAIM_RULES
            }


            promoted += resolver.promote_if_authoritative(
                provider_domain,
                claims,
            )


        return {
            "version":
                VERSION,

            "run_at":
                utc_now(),

            "candidate_count":
                len(
                    candidates
                ),

            "pages_success":
                sum(
                    item[
                        "pages_success"
                    ]
                    for item in results
                ),

            "evidence_added":
                sum(
                    item[
                        "evidence_added"
                    ]
                    for item in results
                ),

            "promoted_resources":
                promoted,

            "automatic_signup":
                False,

            "payment_used":
                False,

            "results":
                results,
        }


__all__ = [
    "ZeroCostSignupResolver",
]
