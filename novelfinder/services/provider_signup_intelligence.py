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
from urllib.parse import urlparse, urljoin
from urllib.request import Request, urlopen
import hashlib
import json
import re
import secrets
import sqlite3
import string
import time


from novelfinder.services.human_intervention_gateway import (
    HumanInterventionGateway,
    generate_password,
    provider_alias,
)


VERSION = "1.0-j3f5e20i"


ZERO_COST_ONLY = True


FREE_MARKERS = (
    "free tier",
    "free plan",
    "free forever",
    "always free",
    "free of charge",
    "no cost",
    "free quota",
    "free credits",
    "free credit",
    "$0/month",
    "$0 / month",
)


NO_CARD_MARKERS = (
    "no credit card required",
    "no credit card",
    "no card required",
    "without a credit card",
)


CARD_REQUIRED_MARKERS = (
    "credit card required",
    "payment method required",
    "billing method required",
    "bank card required",
    "card on file",
    "requires a bank card",
)


PHONE_MARKERS = (
    "phone verification",
    "sms verification",
    "mobile verification",
    "phone number required",
)


IDENTITY_MARKERS = (
    "identity verification",
    "verify your identity",
    "kyc",
    "government-issued id",
)


COMMERCIAL_ALLOW = ()


COMMERCIAL_DENY = ()


ADULT_ALLOW = ()


ADULT_DENY = ()


COMMON_PATHS = (
    "",
    "/pricing",
    "/plans",
    "/docs",
    "/documentation",
    "/terms",
    "/terms-of-service",
    "/acceptable-use",
    "/aup",
    "/privacy",
    "/signup",
    "/register",
)


PERSONAL_FIELDS = {
    "phone",
    "phone_number",
    "mobile",
    "mobile_number",

    "date_of_birth",
    "birth_date",
    "birthday",
    "dob",

    "address",
    "street",
    "street_address",
    "city",
    "postal_code",
    "zip",
    "zipcode",

    "cpf",
    "ssn",
    "tax_id",
    "tax_number",

    "passport",
    "passport_number",
    "document",
    "document_number",
    "government_id",

    "credit_card",
    "card_number",
    "cvv",
    "bank_account",

    "captcha",
    "sms_code",
    "two_factor_code",
    "2fa_code",

    "terms_acceptance",
}


GENERATED_FIELDS = {
    "username",
    "user_name",

    "project_name",
    "project_slug",

    "app_name",
    "application_name",

    "display_name",

    "project_description",
    "application_description",

    "use_case",
    "usage_reason",

    "team_name",
    "workspace_name",

    "client_name",
}


PROFILE_FIELDS = {
    "full_name",
    "name",

    "email",
    "primary_email",

    "country",

    "company",
    "organization",
}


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


def strip_html(
    value: str,
) -> str:

    value = re.sub(
        r"(?is)<script.*?>.*?</script>",
        " ",
        value,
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
        "url":
            url,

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
        )[
            :500000
        ]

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


def markers(
    text: str,
    candidates,
) -> list[str]:

    low = text.casefold()

    return [
        item
        for item in candidates
        if item in low
    ]


def provider_slug(
    provider: str,
) -> str:

    value = re.sub(
        r"[^a-z0-9]+",
        "-",
        clean(
            provider
        ).casefold(),
    ).strip(
        "-"
    )

    return value[
        :40
    ] or "provider"


def safe_username(
    email: str,
    provider: str,
) -> str:

    local = clean(
        email
    ).split(
        "@",
        1,
    )[0]


    local = re.sub(
        r"[^A-Za-z0-9._-]+",
        "",
        local,
    )


    suffix = provider_slug(
        provider
    )


    result = (
        local
        + "-"
        + suffix
    )


    return result[
        :48
    ]


def project_slug() -> str:

    return "novelfinder"


def neutral_value(
    field_name: str,
    *,
    provider: str,
    profile: dict[str, Any],
) -> str:

    key = clean(
        field_name
    ).casefold()


    values = profile.get(
        "values"
    )


    if not isinstance(
        values,
        dict,
    ):

        values = {}


    email = clean(
        values.get(
            "primary_email"
        )
        or values.get(
            "email"
        )
    )


    full_name = clean(
        values.get(
            "full_name"
        )
        or values.get(
            "name"
        )
    )


    if key in {
        "username",
        "user_name",
    }:

        return safe_username(
            email,
            provider,
        )


    if key in {
        "project_name",
        "app_name",
        "application_name",
        "client_name",
    }:

        return "NovelFinder"


    if key == "project_slug":

        return project_slug()


    if key == "display_name":

        return (
            full_name
            or "NovelFinder"
        )


    if key in {
        "workspace_name",
        "team_name",
    }:

        return "NovelFinder"


    if key in {
        "project_description",
        "application_description",
    }:

        return (
            "NovelFinder multilingual AI workflow "
            "for translation, dubbing, research, "
            "media processing and content automation."
        )


    if key in {
        "use_case",
        "usage_reason",
    }:

        return (
            "Multilingual AI research, translation, "
            "dubbing, transcription and media processing."
        )


    return ""


class ProviderSignupIntelligence:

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
            / "resources.sqlite"
        )

        self.data_dir.mkdir(
            parents=True,
            exist_ok=True,
        )

        self.gateway = HumanInterventionGateway(
            self.root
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
                CREATE TABLE IF NOT EXISTS provider_resolution(
                    provider_domain TEXT PRIMARY KEY,
                    provider_name TEXT NOT NULL DEFAULT '',
                    official_root_url TEXT NOT NULL DEFAULT '',
                    pricing_url TEXT NOT NULL DEFAULT '',
                    docs_url TEXT NOT NULL DEFAULT '',
                    terms_url TEXT NOT NULL DEFAULT '',
                    signup_url TEXT NOT NULL DEFAULT '',

                    free_status TEXT NOT NULL DEFAULT 'unknown',
                    card_required TEXT NOT NULL DEFAULT 'unknown',
                    phone_required TEXT NOT NULL DEFAULT 'unknown',
                    identity_required TEXT NOT NULL DEFAULT 'unknown',

                    commercial_use TEXT NOT NULL DEFAULT 'unknown',
                    adult_policy TEXT NOT NULL DEFAULT 'unknown',

                    zero_cost_eligible INTEGER NOT NULL DEFAULT 0,
                    signup_eligible INTEGER NOT NULL DEFAULT 0,

                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    resolved_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS provider_evidence(
                    evidence_id TEXT PRIMARY KEY,
                    provider_domain TEXT NOT NULL,
                    url TEXT NOT NULL,
                    page_type TEXT NOT NULL DEFAULT '',
                    http_status INTEGER,
                    fetch_ok INTEGER NOT NULL DEFAULT 0,
                    free_markers TEXT NOT NULL DEFAULT '[]',
                    no_card_markers TEXT NOT NULL DEFAULT '[]',
                    card_markers TEXT NOT NULL DEFAULT '[]',
                    phone_markers TEXT NOT NULL DEFAULT '[]',
                    identity_markers TEXT NOT NULL DEFAULT '[]',
                    commercial_allow TEXT NOT NULL DEFAULT '[]',
                    commercial_deny TEXT NOT NULL DEFAULT '[]',
                    adult_allow TEXT NOT NULL DEFAULT '[]',
                    adult_deny TEXT NOT NULL DEFAULT '[]',
                    error TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signup_field_resolution(
                    resolution_id TEXT PRIMARY KEY,
                    provider_name TEXT NOT NULL,
                    field_name TEXT NOT NULL,
                    resolution_type TEXT NOT NULL,
                    value_source TEXT NOT NULL,
                    human_required INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    resolved_at TEXT NOT NULL
                );
                """
            )

            connection.commit()

        finally:

            connection.close()


    def candidate_domains(
        self,
        limit: int = 50,
    ) -> list[dict[str, Any]]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT
                    opportunity_domain,
                    MIN(provider_name) AS provider_name,
                    MIN(opportunity_url) AS opportunity_url,
                    COUNT(*) AS lead_count
                FROM opportunity_leads
                WHERE opportunity_domain <> ''
                  AND opportunity_domain <> 'github.com'
                  AND opportunity_domain NOT LIKE '%.github.com'
                GROUP BY opportunity_domain
                ORDER BY
                    lead_count DESC,
                    opportunity_domain ASC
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


    def resolve_provider(
        self,
        item: dict[str, Any],
    ) -> dict[str, Any]:

        host = clean(
            item.get(
                "opportunity_domain"
            )
        ).casefold()


        provider = policy_dynamic_value('dyn_033f94d1f423c66f273e198e', clean(
            item.get(
                "provider_name"
            )
            or host
        ))


        source_url = clean(
            item.get(
                "opportunity_url"
            )
        )


        parsed = urlparse(
            source_url
        )


        scheme = (
            parsed.scheme
            if parsed.scheme
            in {
                "http",
                "https",
            }
            else "https"
        )


        root_url = (
            scheme
            + "://"
            + host
            + "/"
        )


        pages = []


        for path in COMMON_PATHS:

            url = urljoin(
                root_url,
                path,
            )


            fetched = fetch(
                url
            )


            final_host = domain(
                fetched.get(
                    "final_url"
                )
                or url
            )


            # Official evidence must remain on the same
            # provider domain or a direct subdomain.
            same_authority = (
                final_host == host
                or final_host.endswith(
                    "."
                    + host
                )
                or host.endswith(
                    "."
                    + final_host
                )
            )


            if not same_authority:

                fetched[
                    "ok"
                ] = False

                fetched[
                    "error"
                ] = (
                    "cross_domain_redirect:"
                    + final_host
                )


            text = clean(
                fetched.get(
                    "text"
                ),
                500000,
            )


            evidence = {
                "url":
                    url,

                "final_url":
                    clean(
                        fetched.get(
                            "final_url"
                        )
                    ),

                "ok":
                    bool(
                        fetched.get(
                            "ok"
                        )
                    ),

                "status":
                    fetched.get(
                        "status"
                    ),

                "free":
                    markers(
                        text,
                        FREE_MARKERS,
                    ),

                "no_card":
                    markers(
                        text,
                        NO_CARD_MARKERS,
                    ),

                "card":
                    markers(
                        text,
                        CARD_REQUIRED_MARKERS,
                    ),

                "phone":
                    markers(
                        text,
                        PHONE_MARKERS,
                    ),

                "identity":
                    markers(
                        text,
                        IDENTITY_MARKERS,
                    ),

                "commercial_allow":
                    markers(
                        text,
                        COMMERCIAL_ALLOW,
                    ),

                "commercial_deny":
                    markers(
                        text,
                        COMMERCIAL_DENY,
                    ),

                "adult_allow":
                    markers(
                        text,
                        ADULT_ALLOW,
                    ),

                "adult_deny":
                    markers(
                        text,
                        ADULT_DENY,
                    ),

                "error":
                    clean(
                        fetched.get(
                            "error"
                        ),
                        2000,
                    ),
            }


            pages.append(
                evidence
            )


            evidence_id = hashlib.sha256(
                (
                    host
                    + "|"
                    + url
                ).encode(
                    "utf-8"
                )
            ).hexdigest()[
                :32
            ]


            connection = self._connect()

            try:

                connection.execute(
                    """
                    INSERT INTO provider_evidence(
                        evidence_id,
                        provider_domain,
                        url,
                        page_type,
                        http_status,
                        fetch_ok,
                        free_markers,
                        no_card_markers,
                        card_markers,
                        phone_markers,
                        identity_markers,
                        commercial_allow,
                        commercial_deny,
                        adult_allow,
                        adult_deny,
                        error,
                        checked_at
                    )
                    VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                    )
                    ON CONFLICT(evidence_id)
                    DO UPDATE SET
                        http_status=excluded.http_status,
                        fetch_ok=excluded.fetch_ok,
                        free_markers=excluded.free_markers,
                        no_card_markers=excluded.no_card_markers,
                        card_markers=excluded.card_markers,
                        phone_markers=excluded.phone_markers,
                        identity_markers=excluded.identity_markers,
                        commercial_allow=excluded.commercial_allow,
                        commercial_deny=excluded.commercial_deny,
                        adult_allow=excluded.adult_allow,
                        adult_deny=excluded.adult_deny,
                        error=excluded.error,
                        checked_at=excluded.checked_at
                    """,
                    (
                        evidence_id,
                        host,
                        url,
                        path or "root",
                        fetched.get(
                            "status"
                        ),
                        int(
                            bool(
                                fetched.get(
                                    "ok"
                                )
                            )
                        ),
                        json.dumps(
                            evidence[
                                "free"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "no_card"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "card"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "phone"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "identity"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "commercial_allow"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "commercial_deny"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "adult_allow"
                            ],
                            ensure_ascii=False,
                        ),
                        json.dumps(
                            evidence[
                                "adult_deny"
                            ],
                            ensure_ascii=False,
                        ),
                        evidence[
                            "error"
                        ],
                        utc_now(),
                    ),
                )

                connection.commit()

            finally:

                connection.close()


            time.sleep(
                0.15
            )


        successful = [
            page
            for page in pages
            if page[
                "ok"
            ]
        ]


        free_yes = any(
            page[
                "free"
            ]
            for page in successful
        )


        card_yes = any(
            page[
                "card"
            ]
            for page in successful
        )


        no_card_yes = any(
            page[
                "no_card"
            ]
            for page in successful
        )


        phone_yes = any(
            page[
                "phone"
            ]
            for page in successful
        )


        identity_yes = any(
            page[
                "identity"
            ]
            for page in successful
        )


        commercial_allow = policy_dynamic_value('dyn_19e7d7f866de1bb7228ff2bc', any(
            page[
                "commercial_allow"
            ]
            for page in successful
        ))


        commercial_deny = policy_dynamic_value('dyn_bee052b96a03cebd462a8001', any(
            page[
                "commercial_deny"
            ]
            for page in successful
        ))


        adult_allow = policy_dynamic_value('dyn_9265490f97667f2eeb7a7eb1', any(
            page[
                "adult_allow"
            ]
            for page in successful
        ))


        adult_deny = policy_dynamic_value('dyn_ae8db18cac8d23a71e8e1e18', any(
            page[
                "adult_deny"
            ]
            for page in successful
        ))


        free_status = (
            "confirmed_free"
            if free_yes
            else "unknown"
        )


        if card_yes:

            card_status = (
                "required"
            )

        elif no_card_yes:

            card_status = (
                "not_required"
            )

        else:

            card_status = (
                "unknown"
            )


        commercial_status = (
            "prohibited"
            if commercial_deny
            else (
                "allowed"
                if commercial_allow
                else "unknown"
            )
        )


        adult_status = (
            policy_dynamic_value('dyn_b87a2016c200ac66dd89d516', "prohibited"
            if adult_deny
            else (
                "allowed"
                if adult_allow
                else "unknown"
            ))
        )


        zero_cost_eligible = (
            free_status
            == "confirmed_free"
            and card_status
            != "required"
        )


        # Signup is not authorized solely because
        # a free page exists. Unknown commercial
        # policy remains fail-closed for production use.
        signup_eligible = (
            zero_cost_eligible
            and commercial_status
            == "allowed"
            and not identity_yes
        )


        pricing_url = ""
        docs_url = ""
        terms_url = ""
        signup_url = ""


        for page in successful:

            page_url = clean(
                page[
                    "final_url"
                ]
                or page[
                    "url"
                ]
            )

            low = page_url.casefold()


            if (
                not pricing_url
                and (
                    "/pricing"
                    in low
                    or "/plans"
                    in low
                )
            ):

                pricing_url = page_url


            if (
                not docs_url
                and (
                    "/docs"
                    in low
                    or "/documentation"
                    in low
                )
            ):

                docs_url = page_url


            if (
                not terms_url
                and (
                    "/terms"
                    in low
                    or "/acceptable-use"
                    in low
                    or "/aup"
                    in low
                )
            ):

                terms_url = page_url


            if (
                not signup_url
                and (
                    "/signup"
                    in low
                    or "/register"
                    in low
                )
            ):

                signup_url = page_url


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO provider_resolution(
                    provider_domain,
                    provider_name,
                    official_root_url,
                    pricing_url,
                    docs_url,
                    terms_url,
                    signup_url,
                    free_status,
                    card_required,
                    phone_required,
                    identity_required,
                    commercial_use,
                    adult_policy,
                    zero_cost_eligible,
                    signup_eligible,
                    evidence_count,
                    resolved_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )
                ON CONFLICT(provider_domain)
                DO UPDATE SET
                    provider_name=excluded.provider_name,
                    official_root_url=excluded.official_root_url,
                    pricing_url=excluded.pricing_url,
                    docs_url=excluded.docs_url,
                    terms_url=excluded.terms_url,
                    signup_url=excluded.signup_url,
                    free_status=excluded.free_status,
                    card_required=excluded.card_required,
                    phone_required=excluded.phone_required,
                    identity_required=excluded.identity_required,
                    commercial_use=excluded.commercial_use,
                    adult_policy=excluded.adult_policy,
                    zero_cost_eligible=excluded.zero_cost_eligible,
                    signup_eligible=excluded.signup_eligible,
                    evidence_count=excluded.evidence_count,
                    resolved_at=excluded.resolved_at
                """,
                (
                    host,
                    provider,
                    root_url,
                    pricing_url,
                    docs_url,
                    terms_url,
                    signup_url,
                    free_status,
                    card_status,
                    (
                        "required"
                        if phone_yes
                        else "unknown"
                    ),
                    (
                        "required"
                        if identity_yes
                        else "unknown"
                    ),
                    commercial_status,
                    adult_status,
                    int(
                        zero_cost_eligible
                    ),
                    int(
                        signup_eligible
                    ),
                    len(
                        successful
                    ),
                    utc_now(),
                ),
            )

            connection.commit()

        finally:

            connection.close()


        return {
            "domain":
                host,

            "provider":
                provider,

            "free_status":
                free_status,

            "card_required":
                card_status,

            "phone_required":
                phone_yes,

            "identity_required":
                identity_yes,

            "commercial_use":
                commercial_status,

            "adult_policy":
                adult_status,

            "zero_cost_eligible":
                zero_cost_eligible,

            "signup_eligible":
                signup_eligible,

            "evidence_count":
                len(
                    successful
                ),
        }


    def resolve_field(
        self,
        *,
        provider: str,
        field_name: str,
    ) -> dict[str, Any]:

        key = clean(
            field_name
        ).casefold()


        profile = self.gateway.profile()


        values = profile.get(
            "values"
        )


        if not isinstance(
            values,
            dict,
        ):

            values = {}


        result = {
            "provider":
                provider,

            "field_name":
                field_name,

            "resolved":
                False,

            "value":
                "",

            "source":
                "",

            "human_required":
                False,

            "reason":
                "",
        }


        if key == "password":

            existing = self.gateway.best_known_value(
                provider=provider,
                field_name="password",
                secret=True,
            )


            if existing:

                value = existing

                source = (
                    "dpapi_vault"
                )

            else:

                value = generate_password()

                self.gateway.save_secret(
                    provider,
                    "password",
                    value,
                )

                source = (
                    "generated_dpapi"
                )


            result.update(
                {
                    "resolved":
                        True,

                    "value":
                        value,

                    "source":
                        source,
                }
            )


        elif key in {
            "email",
            "primary_email",
        }:

            primary = clean(
                values.get(
                    "primary_email"
                )
                or values.get(
                    "email"
                )
            )


            if primary:

                result.update(
                    {
                        "resolved":
                            True,

                        "value":
                            primary,

                        "source":
                            "saved_identity",
                    }
                )

            else:

                result[
                    "human_required"
                ] = True

                result[
                    "reason"
                ] = (
                    "email_not_saved"
                )


        elif key == "email_alias":

            primary = clean(
                values.get(
                    "primary_email"
                )
                or values.get(
                    "email"
                )
            )


            if primary:

                result.update(
                    {
                        "resolved":
                            True,

                        "value":
                            provider_alias(
                                primary,
                                provider,
                            ),

                        "source":
                            "generated_alias",
                    }
                )

            else:

                result[
                    "human_required"
                ] = True

                result[
                    "reason"
                ] = (
                    "primary_email_not_saved"
                )


        elif key in {
            "full_name",
            "name",
        }:

            value = clean(
                values.get(
                    "full_name"
                )
                or values.get(
                    "name"
                )
            )


            if value:

                result.update(
                    {
                        "resolved":
                            True,

                        "value":
                            value,

                        "source":
                            "saved_identity",
                    }
                )

            else:

                result[
                    "human_required"
                ] = True

                result[
                    "reason"
                ] = (
                    "real_name_required"
                )


        elif key == "country":

            value = clean(
                values.get(
                    "country"
                )
            )


            if value:

                result.update(
                    {
                        "resolved":
                            True,

                        "value":
                            value,

                        "source":
                            "saved_identity",
                    }
                )

            else:

                result[
                    "human_required"
                ] = True

                result[
                    "reason"
                ] = (
                    "country_not_saved"
                )


        elif key in PERSONAL_FIELDS:

            result[
                "human_required"
            ] = True

            result[
                "reason"
            ] = (
                "real_personal_or_verification_data_must_not_be_generated"
            )


        elif key in GENERATED_FIELDS:

            value = neutral_value(
                key,
                provider=provider,
                profile=profile,
            )


            if value:

                result.update(
                    {
                        "resolved":
                            True,

                        "value":
                            value,

                        "source":
                            "generated_neutral",
                    }
                )

            else:

                result[
                    "human_required"
                ] = True

                result[
                    "reason"
                ] = (
                    "neutral_generator_no_value"
                )


        elif key in PROFILE_FIELDS:

            value = clean(
                values.get(
                    key
                )
            )


            if value:

                result.update(
                    {
                        "resolved":
                            True,

                        "value":
                            value,

                        "source":
                            "saved_profile",
                    }
                )

            else:

                result[
                    "human_required"
                ] = True

                result[
                    "reason"
                ] = (
                    "profile_field_missing"
                )


        else:

            result[
                "human_required"
            ] = True

            result[
                "reason"
            ] = (
                "field_not_safely_resolvable"
            )


        safe_log_source = (
            result[
                "source"
            ]
            or "human_gateway"
        )


        resolution_id = hashlib.sha256(
            (
                provider
                + "|"
                + field_name
            ).encode(
                "utf-8"
            )
        ).hexdigest()[
            :32
        ]


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO signup_field_resolution(
                    resolution_id,
                    provider_name,
                    field_name,
                    resolution_type,
                    value_source,
                    human_required,
                    reason,
                    resolved_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?
                )
                ON CONFLICT(resolution_id)
                DO UPDATE SET
                    resolution_type=excluded.resolution_type,
                    value_source=excluded.value_source,
                    human_required=excluded.human_required,
                    reason=excluded.reason,
                    resolved_at=excluded.resolved_at
                """,
                (
                    resolution_id,
                    provider,
                    field_name,
                    (
                        "resolved"
                        if result[
                            "resolved"
                        ]
                        else "unresolved"
                    ),
                    safe_log_source,
                    int(
                        result[
                            "human_required"
                        ]
                    ),
                    result[
                        "reason"
                    ],
                    utc_now(),
                ),
            )

            connection.commit()

        finally:

            connection.close()


        return result


    def resolve_signup_fields(
        self,
        provider: str,
        fields: list[str],
    ) -> dict[str, Any]:

        resolved = {}

        human_required = {}


        for field_name in fields:

            result = self.resolve_field(
                provider=provider,
                field_name=field_name,
            )


            if result[
                "resolved"
            ]:

                resolved[
                    field_name
                ] = result[
                    "value"
                ]

            else:

                human_required[
                    field_name
                ] = result[
                    "reason"
                ]


        return {
            "provider":
                provider,

            "resolved":
                resolved,

            "human_required":
                human_required,

            "can_continue_automatically":
                not bool(
                    human_required
                ),
        }


    def resolve_all(
        self,
        limit: int = 50,
    ) -> dict[str, Any]:

        candidates = self.candidate_domains(
            limit
        )


        results = []


        for index, item in enumerate(
            candidates,
            start=1,
        ):

            print(
                "PROVIDER|"
                + str(index)
                + "/"
                + str(
                    len(
                        candidates
                    )
                )
                + "|"
                + clean(
                    item.get(
                        "opportunity_domain"
                    )
                )
            )


            result = self.resolve_provider(
                item
            )


            results.append(
                result
            )


            print(
                "RESULT|free="
                + result[
                    "free_status"
                ]
                + "|card="
                + result[
                    "card_required"
                ]
                + "|commercial="
                + result[
                    "commercial_use"
                ]
                + "|zero_cost="
                + (
                    "SIM"
                    if result[
                        "zero_cost_eligible"
                    ]
                    else "NAO"
                )
            )


        return {
            "version":
                VERSION,

            "resolved_at":
                utc_now(),

            "provider_count":
                len(
                    results
                ),

            "confirmed_free":
                sum(
                    1
                    for item in results
                    if item[
                        "free_status"
                    ]
                    == "confirmed_free"
                ),

            "card_required":
                sum(
                    1
                    for item in results
                    if item[
                        "card_required"
                    ]
                    == "required"
                ),

            "zero_cost_eligible":
                sum(
                    1
                    for item in results
                    if item[
                        "zero_cost_eligible"
                    ]
                ),

            "signup_eligible":
                sum(
                    1
                    for item in results
                    if item[
                        "signup_eligible"
                    ]
                ),

            "automatic_payment":
                False,

            "fake_identity_generation":
                False,

            "internet_provider_lookup":
                True,

            "neutral_data_generation":
                True,

            "results":
                results,
        }


__all__ = [
    "ProviderSignupIntelligence",
]
