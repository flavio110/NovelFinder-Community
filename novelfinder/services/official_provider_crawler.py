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
from urllib.parse import urljoin, urlparse, urldefrag
from urllib.request import Request, urlopen
import hashlib
import json
import re
import sqlite3
import time


VERSION = "1.0-j3f5e20k-r1"


LINK_KEYWORDS = (
    "pricing",
    "price",
    "plans",
    "billing",
    "free",
    "quota",
    "limit",
    "rate-limit",
    "rate_limit",

    "docs",
    "documentation",
    "developer",
    "developers",
    "api",
    "apikey",
    "api-key",

    "terms",
    "legal",
    "policy",
    "policies",
    "acceptable-use",
    "acceptable_use",
    "aup",
    "license",
    "licensing",

    "signup",
    "sign-up",
    "register",
    "registration",

    "sandbox",
    "testing",
    "test-mode",

    "content-policy",
    "safety",
    "usage-policy",
)


COMMERCIAL_POSITIVE_PATTERNS = (
    r"\bcommercial\s+use\s+(?:is\s+)?(?:allowed|permitted|supported)\b",

    r"\buse\s+(?:the\s+)?(?:service|services|api|apis)"
    r"\s+for\s+(?:your\s+)?business\b",

    r"\bfor\s+business\s+use\b",

    r"\bproduction\s+use\b",

    r"\bcommercial\s+purposes?\b",

    r"\bpersonal\s+and\s+commercial\s+use\b",

    r"\bcommercial\s+applications?\b",
)


COMMERCIAL_NEGATIVE_PATTERNS = (
    r"\bnon[- ]commercial\s+(?:use\s+)?only\b",

    r"\bnot\s+for\s+commercial\s+use\b",

    r"\bcommercial\s+use\s+(?:is\s+)?prohibited\b",

    r"\bno\s+commercial\s+use\b",
)


FREE_POSITIVE_PATTERNS = (
    r"\bfree\s+tier\b",
    r"\bfree\s+plan\b",
    r"\bfree\s+quota\b",
    r"\bfree\s+credits?\b",
    r"\balways\s+free\b",
    r"\bfree\s+forever\b",
    r"\$0\s*(?:/|per)\s*month\b",
)


CARD_NEGATIVE_PATTERNS = (
    r"\bno\s+credit\s+card\s+required\b",
    r"\bwithout\s+(?:a\s+)?credit\s+card\b",
    r"\bno\s+card\s+required\b",
)


CARD_POSITIVE_PATTERNS = (
    r"\bcredit\s+card\s+required\b",
    r"\bpayment\s+method\s+required\b",
    r"\bbilling\s+method\s+required\b",
)


PHONE_POSITIVE_PATTERNS = (
    r"\bphone\s+(?:number\s+)?required\b",
    r"\bphone\s+verification\b",
    r"\bsms\s+verification\b",
)


IDENTITY_POSITIVE_PATTERNS = (
    r"\bidentity\s+verification\b",
    r"\bkyc\b",
    r"\bgovernment[- ]issued\s+id\b",
)


ADULT_NEGATIVE_PATTERNS = ()


ADULT_POSITIVE_PATTERNS = ()


API_PATTERNS = (
    r"\bapi\s+key\b",
    r"\bapi\s+keys\b",
    r"\bgenerate\s+(?:an\s+)?api\s+key\b",
    r"\bcreate\s+(?:an\s+)?api\s+key\b",
)


SANDBOX_PATTERNS = (
    r"\bsandbox\b",
    r"\btest\s+mode\b",
    r"\btest\s+environment\b",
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


def registered_family(
    host: str,
) -> str:

    parts = [
        part
        for part in clean(
            host
        ).casefold().split(".")
        if part
    ]


    if len(parts) <= 2:

        return ".".join(
            parts
        )


    # Conservative common ccTLD handling.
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
    a: str,
    b: str,
) -> bool:

    if not a or not b:

        return False


    if a == b:

        return True


    if a.endswith(
        "."
        + b
    ):

        return True


    if b.endswith(
        "."
        + a
    ):

        return True


    return (
        registered_family(a)
        == registered_family(b)
    )


def fetch_html(
    url: str,
    timeout: int = 2,
) -> dict[str, Any]:

    result = {
        "ok": False,
        "status": None,
        "final_url": "",
        "html": "",
        "error": "",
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
            "html"
        ] = raw.decode(
            "utf-8",
            errors="replace",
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


def text_from_html(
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


def discover_links(
    html: str,
    base_url: str,
    provider_host: str,
) -> list[tuple[str, str]]:

    pattern = re.compile(
        r"(?is)<a\s+[^>]*href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>"
    )


    candidates = []


    for match in pattern.finditer(
        html
    ):

        href = clean(
            unescape(
                match.group(1)
            ),
            3000,
        )


        label = text_from_html(
            match.group(2)
        )[:300]


        absolute = urljoin(
            base_url,
            href,
        )


        absolute, _ = urldefrag(
            absolute
        )


        parsed = urlparse(
            absolute
        )


        if parsed.scheme not in {
            "http",
            "https",
        }:

            continue


        host = host_of(
            absolute
        )


        if not same_family(
            provider_host,
            host,
        ):

            continue


        combined = (
            absolute
            + " "
            + label
        ).casefold()


        if not any(
            keyword in combined
            for keyword in LINK_KEYWORDS
        ):

            continue


        score = sum(
            1
            for keyword in LINK_KEYWORDS
            if keyword in combined
        )


        candidates.append(
            (
                score,
                absolute,
                label,
            )
        )


    candidates.sort(
        key=lambda item: (
            -item[0],
            len(item[1]),
            item[1],
        )
    )


    result = []
    seen = set()


    for _, url, label in candidates:

        if url in seen:

            continue


        seen.add(
            url
        )


        result.append(
            (
                url,
                label,
            )
        )


        if len(result) >= 25:

            break


    return result


def regex_hits(
    text: str,
    patterns,
) -> list[str]:

    hits = []


    for pattern in patterns:

        match = re.search(
            pattern,
            text,
            flags=re.IGNORECASE,
        )


        if match:

            hits.append(
                match.group(0)[:300]
            )


    return hits


class OfficialProviderCrawler:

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
                CREATE TABLE IF NOT EXISTS official_discovered_pages(
                    page_id TEXT PRIMARY KEY,
                    provider_domain TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    discovered_url TEXT NOT NULL,
                    anchor_text TEXT NOT NULL DEFAULT '',
                    http_status INTEGER,
                    fetch_ok INTEGER NOT NULL DEFAULT 0,
                    final_url TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS
                idx_official_discovered_pages_provider
                ON official_discovered_pages(provider_domain);
                """
            )

            connection.commit()

        finally:

            connection.close()


    def providers(
        self,
    ) -> list[dict[str, Any]]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT
                    provider_domain,
                    provider_name,
                    official_root_url,
                    free_status,
                    zero_cost_eligible
                FROM provider_resolution
                WHERE provider_domain <> ''
                ORDER BY
                    zero_cost_eligible DESC,
                    CASE
                        WHEN free_status='confirmed_free'
                        THEN 0
                        ELSE 1
                    END,
                    provider_domain ASC
                """
            ).fetchall()


            return [
                dict(row)
                for row in rows
            ]

        finally:

            connection.close()


    def record_claim(
        self,
        *,
        provider_domain: str,
        claim: str,
        finding: str,
        url: str,
        marker: str,
    ):

        evidence_id = hashlib.sha256(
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
                    observed_at=excluded.observed_at
                """,
                (
                    evidence_id,
                    provider_domain,
                    claim,
                    finding,
                    url,
                    url,
                    "discovered_official",
                    1,
                    200,
                    marker,
                    utc_now(),
                ),
            )

            connection.commit()

        finally:

            connection.close()


    def classify_text(
        self,
        provider_domain: str,
        url: str,
        text: str,
    ) -> int:

        added = 0


        checks = (
            (
                "free_tier",
                "positive",
                FREE_POSITIVE_PATTERNS,
            ),

            (
                "commercial_use",
                "positive",
                COMMERCIAL_POSITIVE_PATTERNS,
            ),

            (
                "commercial_use",
                "negative",
                COMMERCIAL_NEGATIVE_PATTERNS,
            ),

            (
                "card_required",
                "negative",
                CARD_NEGATIVE_PATTERNS,
            ),

            (
                "card_required",
                "positive",
                CARD_POSITIVE_PATTERNS,
            ),

            (
                "phone_required",
                "positive",
                PHONE_POSITIVE_PATTERNS,
            ),

            (
                "identity_required",
                "positive",
                IDENTITY_POSITIVE_PATTERNS,
            ),

            (
                "adult_content",
                "negative",
                ADULT_NEGATIVE_PATTERNS,
            ),

            (
                "adult_content",
                "positive",
                ADULT_POSITIVE_PATTERNS,
            ),

            (
                "api_key",
                "positive",
                API_PATTERNS,
            ),

            (
                "sandbox",
                "positive",
                SANDBOX_PATTERNS,
            ),
        )


        for claim, finding, patterns in checks:

            for marker in regex_hits(
                text,
                patterns,
            ):

                self.record_claim(
                    provider_domain=provider_domain,
                    claim=claim,
                    finding=finding,
                    url=url,
                    marker=marker,
                )

                added += 1


        return added


    def crawl_provider(
        self,
        provider: dict[str, Any],
    ) -> dict[str, Any]:

        provider_domain = policy_dynamic_value('dyn_f97ae57270007d771ca7dbfa', clean(
            provider.get(
                "provider_domain"
            )
        ).casefold())


        root_url = clean(
            provider.get(
                "official_root_url"
            )
        )


        if not root_url:

            root_url = (
                "https://"
                + provider_domain
                + "/"
            )


        root = fetch_html(
            root_url
        )


        if not root.get(
            "ok"
        ):

            return {
                "provider_domain":
                    provider_domain,

                "root_ok":
                    False,

                "links_discovered":
                    0,

                "pages_success":
                    0,

                "claims_added":
                    0,

                "error":
                    root.get(
                        "error"
                    ),
            }


        final_root = clean(
            root.get(
                "final_url"
            )
            or root_url
        )


        final_host = host_of(
            final_root
        )


        if not same_family(
            provider_domain,
            final_host,
        ):

            return {
                "provider_domain":
                    provider_domain,

                "root_ok":
                    False,

                "links_discovered":
                    0,

                "pages_success":
                    0,

                "claims_added":
                    0,

                "error":
                    "root_cross_provider_redirect",
            }


        links = discover_links(
            root[
                "html"
            ],
            final_root,
            provider_domain,
        )


        pages_success = 0
        claims_added = 0


        # Root page itself is evidence too.
        claims_added += self.classify_text(
            provider_domain,
            final_root,
            text_from_html(
                root[
                    "html"
                ]
            ),
        )


        for url, anchor in links:

            fetched = fetch_html(
                url
            )


            final_url = clean(
                fetched.get(
                    "final_url"
                )
                or url
            )


            official = (
                fetched.get(
                    "ok"
                )
                and same_family(
                    provider_domain,
                    host_of(
                        final_url
                    ),
                )
            )


            page_id = hashlib.sha256(
                (
                    provider_domain
                    + "|"
                    + final_url
                ).encode(
                    "utf-8"
                )
            ).hexdigest()[:32]


            connection = self._connect()

            try:

                connection.execute(
                    """
                    INSERT INTO official_discovered_pages(
                        page_id,
                        provider_domain,
                        source_url,
                        discovered_url,
                        anchor_text,
                        http_status,
                        fetch_ok,
                        final_url,
                        checked_at
                    )
                    VALUES(
                        ?,?,?,?,?,?,?,?,?
                    )
                    ON CONFLICT(page_id)
                    DO UPDATE SET
                        http_status=excluded.http_status,
                        fetch_ok=excluded.fetch_ok,
                        final_url=excluded.final_url,
                        checked_at=excluded.checked_at
                    """,
                    (
                        page_id,
                        provider_domain,
                        final_root,
                        url,
                        anchor,
                        fetched.get(
                            "status"
                        ),
                        int(
                            bool(
                                official
                            )
                        ),
                        final_url,
                        utc_now(),
                    ),
                )

                connection.commit()

            finally:

                connection.close()


            if not official:

                continue


            pages_success += 1


            claims_added += self.classify_text(
                provider_domain,
                final_url,
                text_from_html(
                    fetched[
                        "html"
                    ]
                ),
            )


            time.sleep(
                0.10
            )


        return {
            "provider_domain":
                provider_domain,

            "root_ok":
                True,

            "links_discovered":
                len(
                    links
                ),

            "pages_success":
                pages_success,

            "claims_added":
                claims_added,
        }


    def refresh_claim_states(
        self,
    ):

        from novelfinder.services.resource_evidence_resolver import (
            ResourceEvidenceResolver,
            CLAIM_RULES,
        )


        resolver = ResourceEvidenceResolver(
            self.root
        )


        providers = policy_dynamic_value('dyn_5f01388e0dccea0c406f014e', self.providers())


        refreshed = 0


        for provider in providers:

            provider_domain = policy_dynamic_value('dyn_da50bd5fa2e6a91c384c9992', clean(
                provider[
                    "provider_domain"
                ]
            ))


            for claim in CLAIM_RULES:

                resolver.evaluate_claim(
                    provider_domain,
                    claim,
                )

                refreshed += 1


        return refreshed


    def promote_strictly(
        self,
    ) -> int:

        from novelfinder.services.resource_evidence_resolver import (
            ResourceEvidenceResolver,
            CLAIM_RULES,
        )


        resolver = ResourceEvidenceResolver(
            self.root
        )


        connection = self._connect()


        try:

            rows = connection.execute(
                """
                SELECT
                    provider_domain
                FROM provider_resolution
                WHERE provider_domain <> ''
                """
            ).fetchall()

        finally:

            connection.close()


        promoted = 0


        for row in rows:

            provider_domain = policy_dynamic_value('dyn_8a1834d533fe764d5e7418d0', clean(
                row[
                    0
                ]
            ))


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


        return promoted


    def run(
        self,
    ) -> dict[str, Any]:

        providers = policy_dynamic_value('dyn_9951f7ce4e1b0a60235bed5b', self.providers())


        results = []


        for index, provider in enumerate(
            providers,
            start=1,
        ):

            domain = clean(
                provider.get(
                    "provider_domain"
                )
            )


            print(
                "CRAWL|"
                + str(index)
                + "/"
                + str(
                    len(
                        providers
                    )
                )
                + "|"
                + domain
            )


            try:

                result = self.crawl_provider(
                    provider
                )

            except Exception as exc:

                result = {
                    "provider_domain":
                        domain,

                    "root_ok":
                        False,

                    "links_discovered":
                        0,

                    "pages_success":
                        0,

                    "claims_added":
                        0,

                    "error":
                        type(exc).__name__
                        + ": "
                        + str(exc),
                }


            results.append(
                result
            )


            print(
                "RESULT|links="
                + str(
                    result.get(
                        "links_discovered",
                        0,
                    )
                )
                + "|pages="
                + str(
                    result.get(
                        "pages_success",
                        0,
                    )
                )
                + "|claims_added="
                + str(
                    result.get(
                        "claims_added",
                        0,
                    )
                )
            )


        refreshed = self.refresh_claim_states()

        promoted = self.promote_strictly()


        return {
            "version":
                VERSION,

            "run_at":
                utc_now(),

            "provider_count":
                len(
                    providers
                ),

            "root_success":
                sum(
                    1
                    for item in results
                    if item.get(
                        "root_ok"
                    )
                ),

            "links_discovered":
                sum(
                    int(
                        item.get(
                            "links_discovered",
                            0,
                        )
                    )
                    for item in results
                ),

            "pages_success":
                sum(
                    int(
                        item.get(
                            "pages_success",
                            0,
                        )
                    )
                    for item in results
                ),

            "claims_added":
                sum(
                    int(
                        item.get(
                            "claims_added",
                            0,
                        )
                    )
                    for item in results
                ),

            "claim_states_refreshed":
                refreshed,

            "promoted_resources":
                promoted,

            "automatic_signup":
                False,

            "payment_used":
                False,

            "captcha_interaction":
                False,

            "results":
                results,
        }


__all__ = [
    "OfficialProviderCrawler",
]
