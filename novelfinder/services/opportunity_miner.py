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
from urllib.parse import (
    urljoin,
    urlparse,
    urlunparse,
)
from urllib.request import (
    Request,
    urlopen,
)
import hashlib
import json
import re
import sqlite3
import time


from novelfinder.services.free_resource_hunter import (
    FreeResourceHunter,
    ResourceCandidate,
)


VERSION = "1.0-j3f5e20h"


IGNORED_DOMAINS = {
    "img.shields.io",
    "shields.io",
    "avatars.githubusercontent.com",
    "raw.githubusercontent.com",
    "user-images.githubusercontent.com",
    "youtube.com",
    "youtu.be",
    "twitter.com",
    "x.com",
    "facebook.com",
    "linkedin.com",
    "discord.com",
    "discord.gg",
    "reddit.com",
}


IGNORED_LABELS = {
    "",
    "here",
    "link",
    "website",
    "homepage",
    "documentation",
    "docs",
    "guide",
    "guides",
    "license",
    "readme",
    "submit",
    "compare",
    "hall of fame",
    "english",
    "中文",
    "简体中文",
    "繁體中文",
    "日本語",
    "한국어",
}


IGNORED_PATH_MARKERS = (
    "/issues",
    "/pull/",
    "/pulls",
    "/actions",
    "/releases",
    "/commits",
    "/branches",
    "/tags",
    "/wiki",
    "/discussions",
    "/compare",
    "/submit",
    "/guides",
)


IMAGE_SUFFIXES = (
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
)


OPPORTUNITY_CLASSES = (
    "free_tier_permanent",
    "free_quota_renewable",
    "free_credit_renewable",
    "trial_credit",
    "free_experimental",
    "open_source_local",
    "self_hosted",
    "anonymous_free_access",
    "unknown",
)


REQUIREMENT_CLASSES = (
    "none",
    "email",
    "phone",
    "card",
    "identity",
    "registration",
    "human_review",
    "unknown",
)


SECTION_RULES = (
    (
        "permanent free",
        "free_tier_permanent",
    ),
    (
        "renewable credit",
        "free_credit_renewable",
    ),
    (
        "one-time trial",
        "trial_credit",
    ),
    (
        "trial credit",
        "trial_credit",
    ),
    (
        "experimental",
        "free_experimental",
    ),
    (
        "local / self-hosted",
        "self_hosted",
    ),
    (
        "local/self-hosted",
        "self_hosted",
    ),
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
    ).strip()[
        :limit
    ]


def domain(
    url: str,
) -> str:

    try:

        value = (
            urlparse(
                clean(url)
            )
            .netloc
            .casefold()
        )

        if value.startswith(
            "www."
        ):

            value = value[4:]

        return value

    except Exception:

        return ""


def canonical_url(
    url: str,
) -> str:

    try:

        parsed = urlparse(
            clean(url)
        )

        scheme = (
            parsed.scheme.casefold()
            or "https"
        )

        host = (
            parsed.netloc
            .casefold()
        )

        if host.startswith(
            "www."
        ):

            host = host[4:]

        path = re.sub(
            r"/+",
            "/",
            parsed.path or "/",
        )

        if path != "/":

            path = path.rstrip(
                "/"
            )

        return urlunparse(
            (
                scheme,
                host,
                path,
                "",
                "",
                "",
            )
        )

    except Exception:

        return clean(
            url
        )


def lead_id(
    source_resource_id: str,
    name: str,
    url: str,
) -> str:

    raw = (
        clean(
            source_resource_id
        )
        + "|"
        + clean(
            name
        ).casefold()
        + "|"
        + canonical_url(
            url
        )
    )

    return hashlib.sha256(
        raw.encode(
            "utf-8",
            errors="ignore",
        )
    ).hexdigest()[
        :24
    ]


def request_text(
    url: str,
    timeout: int = 2,
) -> dict[str, Any]:

    result = {
        "ok":
            False,

        "status":
            None,

        "url":
            url,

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
                    "text/html,text/plain,"
                    "application/xhtml+xml,"
                    "application/json;q=0.8,*/*;q=0.5",
            },
        )


        with urlopen(
            request,
            timeout=timeout,
        ) as response:

            raw = response.read(
                3_000_000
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


def github_repo_parts(
    url: str,
) -> tuple[
    str,
    str,
] | None:

    parsed = urlparse(
        clean(url)
    )

    host = (
        parsed.netloc
        .casefold()
        .removeprefix(
            "www."
        )
    )

    if host != "github.com":

        return None


    parts = [
        item
        for item in parsed.path.split(
            "/"
        )
        if item
    ]


    if len(parts) < 2:

        return None


    return (
        parts[0],
        parts[1].removesuffix(
            ".git"
        ),
    )


def fetch_github_readme(
    url: str,
) -> dict[str, Any]:

    parts = github_repo_parts(
        url
    )

    if not parts:

        return request_text(
            url
        )


    owner, repository = parts


    for branch in (
        "main",
        "master",
    ):

        raw_url = (
            "https://raw.githubusercontent.com/"
            + owner
            + "/"
            + repository
            + "/"
            + branch
            + "/README.md"
        )

        result = request_text(
            raw_url
        )

        if (
            result[
                "ok"
            ]
            and result[
                "text"
            ].strip()
        ):

            result[
                "source_kind"
            ] = "github_readme"

            result[
                "repository_url"
            ] = (
                "https://github.com/"
                + owner
                + "/"
                + repository
            )

            return result


    fallback = policy_dynamic_value('dyn_094df81a78d05dce3a43546a', request_text(
        url
    ))

    fallback[
        "source_kind"
    ] = 'github_html'

    return fallback


def strip_html(
    text: str,
) -> str:

    value = re.sub(
        r"(?is)<script.*?>.*?</script>",
        " ",
        text,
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


def markdown_links(
    text: str,
) -> list[
    tuple[
        str,
        str,
        str,
    ]
]:

    results = []


    pattern = re.compile(
        r"\[([^\]\n]{1,200})\]"
        r"\((https?://[^)\s]+)"
        r"(?:\s+[\"'][^\"']*[\"'])?\)",
        re.IGNORECASE,
    )


    for match in pattern.finditer(
        text
    ):

        label = clean(
            match.group(1),
            200,
        )

        url = clean(
            match.group(2),
            2000,
        )

        start = max(
            0,
            match.start() - 350,
        )

        context = clean(
            text[
                start:
                match.end() + 350
            ],
            1000,
        )

        results.append(
            (
                label,
                url,
                context,
            )
        )


    return results


def html_links(
    text: str,
    base_url: str,
) -> list[
    tuple[
        str,
        str,
        str,
    ]
]:

    results = []


    pattern = re.compile(
        r"(?is)<a\\s+[^>]*href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>"
    )


    for match in pattern.finditer(
        text
    ):

        href = clean(
            unescape(
                match.group(1)
            ),
            2000,
        )

        href = urljoin(
            base_url,
            href,
        )


        label = strip_html(
            match.group(2)
        )


        start = max(
            0,
            match.start() - 300,
        )

        context = strip_html(
            text[
                start:
                match.end() + 300
            ]
        )[
            :1000
        ]


        results.append(
            (
                label,
                href,
                context,
            )
        )


    return results


def classify_opportunity(
    context: str,
) -> str:

    low = clean(
        context,
        2000,
    ).casefold()


    for marker, selected in SECTION_RULES:

        if marker in low:

            return selected


    if (
        "free forever"
        in low
        or "permanent free"
        in low
        or "ongoing free"
        in low
    ):

        return "free_tier_permanent"


    if (
        "requests/day"
        in low
        or "rpd"
        in low
        or "daily limit"
        in low
    ):

        return "free_quota_renewable"


    if (
        "free credit"
        in low
        and (
            "/month"
            in low
            or "monthly"
            in low
            or "renews"
            in low
        )
    ):

        return "free_credit_renewable"


    if (
        "one-time"
        in low
        or "signup credit"
        in low
    ):

        return "trial_credit"


    if (
        "self-hosted"
        in low
        or "offline"
        in low
        or "runs locally"
        in low
    ):

        return "self_hosted"


    return "unknown"


def classify_requirement(
    context: str,
) -> str:

    low = clean(
        context,
        2000,
    ).casefold()


    if (
        "credit card required"
        in low
        or "bank card"
        in low
        or "card on file"
        in low
        or "payment method required"
        in low
    ):

        return "card"


    if (
        "identity verification"
        in low
        or "kyc"
        in low
    ):

        return "identity"


    if (
        "phone verification"
        in low
        or "sms verification"
        in low
    ):

        return "phone"


    if (
        "registration"
        in low
        or "sign up"
        in low
        or "signup"
        in low
    ):

        return "registration"


    if (
        "no credit card"
        in low
        and (
            "no signup"
            in low
            or "anonymous"
            in low
        )
    ):

        return "none"


    return "unknown"


def valid_external_link(
    *,
    source_url: str,
    label: str,
    url: str,
) -> bool:

    value = canonical_url(
        url
    )

    parsed = urlparse(
        value
    )


    if parsed.scheme not in {
        "http",
        "https",
    }:

        return False


    host = domain(
        value
    )


    if not host:

        return False


    if host in IGNORED_DOMAINS:

        return False


    low_path = (
        parsed.path
        or ""
    ).casefold()


    if low_path.endswith(
        IMAGE_SUFFIXES
    ):

        return False


    if any(
        marker in low_path
        for marker in IGNORED_PATH_MARKERS
    ):

        return False


    low_label = clean(
        label,
        200,
    ).casefold()


    if low_label in IGNORED_LABELS:

        return False


    # GitHub opportunities must be a repository root,
    # not a file/issue/branch inside a repository.
    if host == "github.com":

        parts = [
            item
            for item in parsed.path.split(
                "/"
            )
            if item
        ]

        if len(parts) != 2:

            return False


    if canonical_url(
        source_url
    ) == value:

        return False


    return True


def provider_name(
    label: str,
    url: str,
) -> str:

    value = clean(
        label,
        200,
    )

    if (
        value
        and value.casefold()
        not in IGNORED_LABELS
        and len(value) <= 120
    ):

        value = re.sub(
            r"\s+",
            " ",
            value,
        ).strip()

        return value


    host = domain(
        url
    )


    first = (
        host.split(
            "."
        )[0]
        if host
        else "unknown"
    )


    return (
        first
        .replace(
            "-",
            " "
        )
        .replace(
            "_",
            " "
        )
        .title()
    )


class OpportunityMiner:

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

        self.hunter = FreeResourceHunter(
            self.database
        )

        self._init_tables()


    def _connect(self):

        connection = sqlite3.connect(
            self.database,
            timeout=30,
        )

        connection.row_factory = (
            sqlite3.Row
        )

        return connection


    def _init_tables(self):

        connection = self._connect()

        try:

            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS opportunity_leads(
                    lead_id TEXT PRIMARY KEY,
                    source_resource_id TEXT NOT NULL,
                    source_name TEXT NOT NULL DEFAULT '',
                    source_url TEXT NOT NULL DEFAULT '',
                    provider_name TEXT NOT NULL,
                    opportunity_url TEXT NOT NULL,
                    opportunity_domain TEXT NOT NULL,
                    opportunity_class TEXT NOT NULL DEFAULT 'unknown',
                    requirement_class TEXT NOT NULL DEFAULT 'unknown',
                    context TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'discovered',
                    hunter_resource_id TEXT NOT NULL DEFAULT '',
                    discovered_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS
                idx_opportunity_leads_source
                ON opportunity_leads(source_resource_id);

                CREATE INDEX IF NOT EXISTS
                idx_opportunity_leads_domain
                ON opportunity_leads(opportunity_domain);

                CREATE INDEX IF NOT EXISTS
                idx_opportunity_leads_status
                ON opportunity_leads(status);

                CREATE TABLE IF NOT EXISTS opportunity_source_runs(
                    run_id TEXT PRIMARY KEY,
                    source_resource_id TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_kind TEXT NOT NULL DEFAULT '',
                    fetch_ok INTEGER NOT NULL DEFAULT 0,
                    http_status INTEGER,
                    extracted_count INTEGER NOT NULL DEFAULT 0,
                    useful_count INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '',
                    started_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL
                );
                """
            )

            connection.commit()

        finally:

            connection.close()


    def discovery_sources(
        self,
        limit: int = 50,
    ) -> list[
        dict[str, Any]
    ]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT
                    r.*,
                    a.resource_role,
                    a.authority
                FROM resources r
                INNER JOIN resource_authority a
                    ON a.resource_id=r.resource_id
                WHERE a.resource_role='discovery_source'
                ORDER BY
                    CASE
                        WHEN r.domain='github.com'
                        THEN 0
                        ELSE 1
                    END,
                    r.score DESC,
                    r.discovered_at ASC
                LIMIT ?
                """,
                (
                    max(
                        1,
                        int(limit),
                    ),
                ),
            ).fetchall()

            return [
                dict(row)
                for row in rows
            ]

        finally:

            connection.close()


    def existing_resource(
        self,
        opportunity_url: str,
    ) -> dict[str, Any] | None:

        target = canonical_url(
            opportunity_url
        )

        target_domain = domain(
            opportunity_url
        )

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT *
                FROM resources
                WHERE domain=?
                   OR lower(trim(url))=lower(trim(?))
                ORDER BY
                    CASE
                        WHEN lower(trim(url))=lower(trim(?))
                        THEN 0
                        ELSE 1
                    END,
                    score DESC
                LIMIT 20
                """,
                (
                    target_domain,
                    opportunity_url,
                    opportunity_url,
                ),
            ).fetchall()


            for row in rows:

                item = dict(
                    row
                )

                if canonical_url(
                    item.get(
                        "url"
                    )
                    or ""
                ) == target:

                    return item


            return None

        finally:

            connection.close()


    def store_lead(
        self,
        *,
        source: dict[str, Any],
        name: str,
        opportunity_url: str,
        context: str,
    ) -> dict[str, Any]:

        source_resource_id = policy_dynamic_value('dyn_5896a0e9141160792ac9bfb6', clean(
            source.get(
                "resource_id"
            ),
            200,
        ))

        source_name = clean(
            source.get(
                "name"
            ),
            600,
        )

        source_url = clean(
            source.get(
                "url"
            )
            or source.get(
                "evidence_url"
            ),
            3000,
        )

        candidate_name = provider_name(
            name,
            opportunity_url,
        )

        normalized_url = canonical_url(
            opportunity_url
        )

        candidate_domain = domain(
            normalized_url
        )

        selected_class = classify_opportunity(
            context
        )

        requirement = classify_requirement(
            context
        )

        identity = lead_id(
            source_resource_id,
            candidate_name,
            normalized_url,
        )

        timestamp = utc_now()


        existing = self.existing_resource(
            normalized_url
        )


        status = "discovered"

        hunter_resource_id = ''


        if existing is not None:

            status = (
                "existing_resource"
            )

            hunter_resource_id = policy_dynamic_value('dyn_eaa26922646b288e39796014', clean(
                existing.get(
                    "resource_id"
                ),
                200,
            ))

        else:

            candidate = ResourceCandidate(
                name=candidate_name,
                url=normalized_url,
                provider=candidate_name,
                category="other",

                # Discovery evidence is not enough to
                # verify any free offer.
                free_type="unknown",

                description=(
                    "Opportunity Miner lead. "
                    "Classificação preliminar: "
                    + selected_class
                    + ". Requisito preliminar: "
                    + requirement
                    + ". Fonte: "
                    + source_name
                    + "."
                ),

                license_name="",
                commercial_use="unknown",
                adult_content_policy="unknown",
                api_available=False,
                api_key_required=False,

                registration_required=(
                    requirement
                    in {
                        "registration",
                        "email",
                        "phone",
                        "card",
                        "identity",
                        "human_review",
                    }
                ),

                local_capable=(
                    selected_class
                    in {
                        "open_source_local",
                        "self_hosted",
                    }
                ),

                open_source=False,
                free_limit="",

                source_query=(
                    "opportunity_miner:"
                    + source_name
                ),

                source_engine=(
                    "j3f5e20h_opportunity_miner"
                ),

                evidence_url=source_url,
                discovered_at=timestamp,
                last_verified_at="",

                verification_status=(
                    "unverified"
                ),

                signup_state=(
                    "discovered"
                ),
            )


            hunter_resource_id = (
                policy_dynamic_value('dyn_45e275c957d46807521968f8', self.hunter.upsert(
                    candidate
                ))
            )

            status = (
                "hunter_candidate_created"
            )


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO opportunity_leads(
                    lead_id,
                    source_resource_id,
                    source_name,
                    source_url,
                    provider_name,
                    opportunity_url,
                    opportunity_domain,
                    opportunity_class,
                    requirement_class,
                    context,
                    status,
                    hunter_resource_id,
                    discovered_at,
                    updated_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )
                ON CONFLICT(lead_id)
                DO UPDATE SET
                    provider_name=excluded.provider_name,
                    opportunity_url=excluded.opportunity_url,
                    opportunity_domain=excluded.opportunity_domain,
                    opportunity_class=excluded.opportunity_class,
                    requirement_class=excluded.requirement_class,
                    context=excluded.context,
                    status=excluded.status,
                    hunter_resource_id=excluded.hunter_resource_id,
                    updated_at=excluded.updated_at
                """,
                (
                    identity,
                    source_resource_id,
                    source_name,
                    source_url,
                    candidate_name,
                    normalized_url,
                    candidate_domain,
                    selected_class,
                    requirement,
                    clean(
                        context,
                        4000,
                    ),
                    status,
                    hunter_resource_id,
                    timestamp,
                    timestamp,
                ),
            )

            connection.commit()

        finally:

            connection.close()


        return {
            "lead_id":
                identity,

            "name":
                candidate_name,

            "url":
                normalized_url,

            "domain":
                candidate_domain,

            "opportunity_class":
                selected_class,

            "requirement":
                requirement,

            "status":
                status,

            "hunter_resource_id":
                hunter_resource_id,
        }


    def mine_source(
        self,
        source: dict[str, Any],
        *,
        max_leads: int = 100,
    ) -> dict[str, Any]:

        source_url = clean(
            source.get(
                "url"
            )
            or source.get(
                "evidence_url"
            ),
            3000,
        )

        source_id = clean(
            source.get(
                "resource_id"
            ),
            200,
        )

        run_id = hashlib.sha256(
            (
                source_id
                + "|"
                + utc_now()
            ).encode(
                "utf-8"
            )
        ).hexdigest()[
            :24
        ]

        started = utc_now()


        if github_repo_parts(
            source_url
        ):

            fetched = fetch_github_readme(
                source_url
            )

            source_kind = fetched.get(
                "source_kind",
                "github",
            )

        else:

            fetched = request_text(
                source_url
            )

            source_kind = "html"


        extracted = []


        if fetched[
            "ok"
        ]:

            if source_kind == "github_readme":

                extracted = markdown_links(
                    fetched[
                        "text"
                    ]
                )

            else:

                extracted = html_links(
                    fetched[
                        "text"
                    ],
                    fetched[
                        "final_url"
                    ]
                    or source_url,
                )


        unique = {}

        for label, link, context in extracted:

            if not valid_external_link(
                source_url=source_url,
                label=label,
                url=link,
            ):

                continue


            normalized = canonical_url(
                link
            )


            if normalized not in unique:

                unique[
                    normalized
                ] = (
                    label,
                    normalized,
                    context,
                )


            if len(
                unique
            ) >= max(
                1,
                int(
                    max_leads
                ),
            ):

                break


        stored = []


        for label, link, context in unique.values():

            try:

                stored.append(
                    self.store_lead(
                        source=source,
                        name=label,
                        opportunity_url=link,
                        context=context,
                    )
                )

            except Exception as exc:

                stored.append(
                    {
                        "name":
                            provider_name(
                                label,
                                link,
                            ),

                        "url":
                            link,

                        "status":
                            "store_failed",

                        "error":
                            (
                                type(exc).__name__
                                + ": "
                                + str(exc)
                            ),
                    }
                )


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO opportunity_source_runs(
                    run_id,
                    source_resource_id,
                    source_url,
                    source_kind,
                    fetch_ok,
                    http_status,
                    extracted_count,
                    useful_count,
                    error,
                    started_at,
                    completed_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?
                )
                """,
                (
                    run_id,
                    source_id,
                    source_url,
                    source_kind,
                    int(
                        fetched[
                            "ok"
                        ]
                    ),
                    fetched.get(
                        "status"
                    ),
                    len(
                        extracted
                    ),
                    len(
                        stored
                    ),
                    clean(
                        fetched.get(
                            "error"
                        ),
                        3000,
                    ),
                    started,
                    utc_now(),
                ),
            )

            connection.commit()

        finally:

            connection.close()


        return {
            "run_id":
                run_id,

            "source_resource_id":
                source_id,

            "source_name":
                clean(
                    source.get(
                        "name"
                    ),
                    600,
                ),

            "source_url":
                source_url,

            "source_kind":
                source_kind,

            "fetch_ok":
                fetched[
                    "ok"
                ],

            "http_status":
                fetched.get(
                    "status"
                ),

            "extracted_count":
                len(
                    extracted
                ),

            "useful_count":
                len(
                    stored
                ),

            "error":
                fetched.get(
                    "error"
                ),

            "leads":
                stored,
        }


    def mine_all(
        self,
        *,
        source_limit: int = 50,
        per_source_limit: int = 50,
        delay_seconds: float = 0.75,
    ) -> dict[str, Any]:

        sources = self.discovery_sources(
            source_limit
        )

        runs = []


        for index, source in enumerate(
            sources,
            start=1,
        ):

            print(
                "SOURCE|"
                + str(index)
                + "/"
                + str(
                    len(
                        sources
                    )
                )
                + "|"
                + clean(
                    source.get(
                        "name"
                    ),
                    300,
                )
            )


            result = self.mine_source(
                source,
                max_leads=per_source_limit,
            )

            runs.append(
                result
            )


            print(
                "RESULT|fetch="
                + (
                    "SIM"
                    if result[
                        "fetch_ok"
                    ]
                    else "NAO"
                )
                + "|extracted="
                + str(
                    result[
                        "extracted_count"
                    ]
                )
                + "|stored="
                + str(
                    result[
                        "useful_count"
                    ]
                )
            )


            if delay_seconds > 0:

                time.sleep(
                    delay_seconds
                )


        all_leads = [
            lead
            for run in runs
            for lead in run[
                "leads"
            ]
        ]


        return {
            "version":
                VERSION,

            "run_at":
                utc_now(),

            "source_count":
                len(
                    sources
                ),

            "source_fetch_success":
                sum(
                    1
                    for run in runs
                    if run[
                        "fetch_ok"
                    ]
                ),

            "raw_links_extracted":
                sum(
                    run[
                        "extracted_count"
                    ]
                    for run in runs
                ),

            "leads_processed":
                len(
                    all_leads
                ),

            "new_hunter_candidates":
                sum(
                    1
                    for lead in all_leads
                    if lead.get(
                        "status"
                    )
                    == "hunter_candidate_created"
                ),

            "existing_resources":
                sum(
                    1
                    for lead in all_leads
                    if lead.get(
                        "status"
                    )
                    == "existing_resource"
                ),

            "store_failures":
                sum(
                    1
                    for lead in all_leads
                    if lead.get(
                        "status"
                    )
                    == "store_failed"
                ),

            "external_signup":
                False,

            "payment_used":
                False,

            "automatic_verification":
                False,

            "runs":
                runs,
        }


def mine_opportunities(
    root: Path | str,
    *,
    source_limit: int = 50,
    per_source_limit: int = 50,
) -> dict[str, Any]:

    miner = OpportunityMiner(
        root
    )

    return miner.mine_all(
        source_limit=source_limit,
        per_source_limit=per_source_limit,
    )


__all__ = [
    "OpportunityMiner",
    "mine_opportunities",
]
