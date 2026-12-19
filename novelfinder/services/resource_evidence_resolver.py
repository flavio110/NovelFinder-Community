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
from urllib.request import (
    HTTPHandler,
    HTTPSHandler,
    HTTPRedirectHandler,
    ProxyHandler,
    Request,
    build_opener,
    getproxies,
    urlopen,
)
import http.client
import ipaddress
import socket
import hashlib
import json
import re
import sqlite3
import time


VERSION = "1.0-j3f5e20k"


# ----------------------------------------------------------
# Evidence rules
#
# A marker on an official provider page is evidence for a
# specific claim only. It is never blanket proof for the
# whole provider.
# ----------------------------------------------------------

CLAIM_RULES = {
    "free_tier": {
        "positive": (
            "free tier",
            "free plan",
            "free forever",
            "always free",
            "free quota",
            "free credits",
            "free credit",
            "$0/month",
            "$0 / month",
            "$0 per month",
        ),

        "negative": (
            "no free tier",
            "no free plan",
            "paid plan required",
        ),

        "preferred_pages": {
            "pricing",
            "plans",
            "docs",
            "documentation",
            "root",
        },
    },

    "card_required": {
        "positive": (
            "credit card required",
            "payment method required",
            "billing method required",
            "card on file required",
            "requires a credit card",
        ),

        "negative": (
            "no credit card required",
            "no credit card",
            "no card required",
            "without a credit card",
        ),

        "preferred_pages": {
            "pricing",
            "plans",
            "signup",
            "register",
            "docs",
            "root",
        },
    },

    "phone_required": {
        "positive": (
            "phone verification required",
            "phone number required",
            "sms verification required",
            "mobile verification required",
        ),

        "negative": (
            "no phone number required",
            "no phone verification",
            "without phone verification",
        ),

        "preferred_pages": {
            "signup",
            "register",
            "docs",
            "root",
        },
    },

    "identity_required": {
        "positive": (
            "identity verification required",
            "verify your identity",
            "government-issued id required",
            "kyc required",
        ),

        "negative": (
            "no identity verification required",
            "no kyc required",
        ),

        "preferred_pages": {
            "signup",
            "register",
            "terms",
            "acceptable_use",
            "root",
        },
    },

    "commercial_use": {
        "positive": (
            "commercial use allowed",
            "commercial use permitted",
            "may be used commercially",
            "commercial purposes are permitted",
            "for commercial use",
        ),

        "negative": (
            "non-commercial only",
            "noncommercial only",
            "commercial use prohibited",
            "no commercial use",
        ),

        "preferred_pages": {
            "terms",
            "license",
            "acceptable_use",
            "aup",
            "docs",
        },
    },

    "adult_content": {
        "positive": (
            "adult content allowed",
            "nsfw content allowed",
            "sexually explicit content allowed",
        ),

        "negative": (
            "adult content prohibited",
            "nsfw content prohibited",
            "sexually explicit content prohibited",
            "sexual content prohibited",
        ),

        "preferred_pages": {
            "acceptable_use",
            "aup",
            "terms",
        },
    },

    "email_alias": {
        "positive": (
            "plus addressing supported",
            "plus aliases supported",
            "email aliases are supported",
            "email alias supported",
        ),

        "negative": (
            "email aliases are not supported",
            "plus addressing not supported",
            "plus aliases not supported",
        ),

        "preferred_pages": {
            "signup",
            "register",
            "docs",
            "root",
        },
    },

    "api_key": {
        "positive": (
            "api key",
            "create an api key",
            "generate api key",
            "api keys",
        ),

        "negative": (
            "api access unavailable",
            "no api access",
        ),

        "preferred_pages": {
            "docs",
            "documentation",
            "api",
            "root",
        },
    },

    "sandbox": {
        "positive": (
            "sandbox",
            "test mode",
            "test environment",
            "developer sandbox",
        ),

        "negative": (
            "sandbox unavailable",
            "no sandbox",
        ),

        "preferred_pages": {
            "docs",
            "documentation",
            "testing",
            "sandbox",
        },
    },
}


PATHS = (
    ("root", ""),
    ("pricing", "/pricing"),
    ("plans", "/plans"),
    ("docs", "/docs"),
    ("documentation", "/documentation"),
    ("api", "/api"),
    ("terms", "/terms"),
    ("terms", "/terms-of-service"),
    ("acceptable_use", "/acceptable-use"),
    ("aup", "/aup"),
    ("license", "/license"),
    ("signup", "/signup"),
    ("register", "/register"),
    ("testing", "/testing"),
    ("sandbox", "/sandbox"),
)


STATIC_DOMAINS = {
    "api.star-history.com",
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


def base_domain(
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

    return ".".join(
        parts[-2:]
    )


def same_provider_family(
    original_host: str,
    final_host: str,
) -> bool:

    if not original_host or not final_host:

        return False

    if original_host == final_host:

        return True

    if final_host.endswith(
        "."
        + original_host
    ):

        return True

    if original_host.endswith(
        "."
        + final_host
    ):

        return True

    return (
        base_domain(
            original_host
        )
        == base_domain(
            final_host
        )
    )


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



# ----------------------------------------------------------
# SSRF guard: validate, pin the resolved public address, and
# connect to that literal address (no DNS rebinding window).
# ----------------------------------------------------------

_PINNED_ADDRESS_ATTRIBUTE = "_resource_evidence_pinned_address"


def _validate_public_url(url: str, *, require_https: bool = False) -> str:
    """Return one validated public IP for *url* or raise ValueError.

    Error messages are stable codes: ``invalid_url``,
    ``scheme_not_allowed``, ``non_public_address`` and
    ``address_resolution_failed``.
    """
    parsed = urlparse(str(url or "").strip())
    scheme = parsed.scheme.casefold()
    if scheme not in {"http", "https"}:
        raise ValueError("scheme_not_allowed")
    if require_https and scheme != "https":
        raise ValueError("scheme_not_allowed")
    if not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("invalid_url")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("invalid_url") from None
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("invalid_url")
    port = port or (443 if scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(parsed.hostname, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ValueError("address_resolution_failed") from None
    addresses: list[str] = []
    for info in infos or []:
        address = str(info[4][0])
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            raise ValueError("non_public_address") from None
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise ValueError("non_public_address")
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise ValueError("address_resolution_failed")
    return addresses[0]


def _validate_public_https_url(url: str) -> str:
    return _validate_public_url(url, require_https=True)


def _validate_public_http_url(url: str) -> str:
    return _validate_public_url(url, require_https=False)


class _PinnedHTTPConnection(http.client.HTTPConnection):
    """HTTP connection to a pre-validated literal address."""

    def __init__(self, host, *args, pinned_address=None, **kwargs):
        super().__init__(host, *args, **kwargs)
        self._pinned_address = pinned_address

    def connect(self):
        self.sock = socket.create_connection(
            (self._pinned_address or self.host, self.port),
            self.timeout,
            self.source_address,
        )
        try:
            self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """HTTPS connection pinned to a validated IP; SNI/cert keep the hostname."""

    def __init__(self, host, *args, pinned_address=None, **kwargs):
        super().__init__(host, *args, **kwargs)
        self._pinned_address = pinned_address

    def connect(self):
        raw = socket.create_connection(
            (self._pinned_address or self.host, self.port),
            self.timeout,
            self.source_address,
        )
        try:
            raw.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


class _PinnedHTTPHandler(HTTPHandler):
    def http_open(self, req):
        pinned = getattr(req, _PINNED_ADDRESS_ATTRIBUTE, None)
        return self.do_open(
            lambda host, timeout=None, **kwargs: _PinnedHTTPConnection(
                host, timeout=timeout, pinned_address=pinned, **kwargs
            ),
            req,
        )


class _PinnedHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        pinned = getattr(req, _PINNED_ADDRESS_ATTRIBUTE, None)
        context = getattr(self, "_context", None)
        check_hostname = getattr(self, "_check_hostname", None)
        return self.do_open(
            lambda host, timeout=None, **kwargs: _PinnedHTTPSConnection(
                host,
                timeout=timeout,
                pinned_address=pinned,
                context=context,
                check_hostname=check_hostname,
                **kwargs,
            ),
            req,
        )


class _PublicHTTPRedirectHandler(HTTPRedirectHandler):
    """Re-validate and re-pin every redirect before following it."""

    def __init__(self, *args, require_https: bool = False, **kwargs):
        super().__init__(*args, **kwargs)
        self._require_https = require_https

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed_new = urlparse(str(newurl or ""))
        if self._require_https and parsed_new.scheme.casefold() != "https":
            raise ValueError("scheme_not_allowed")
        if req.get_header("Authorization"):
            parsed_old = urlparse(req.full_url)
            old_origin = (parsed_old.scheme.casefold(), (parsed_old.hostname or "").casefold(), parsed_old.port)
            new_origin = (parsed_new.scheme.casefold(), (parsed_new.hostname or "").casefold(), parsed_new.port)
            if old_origin != new_origin:
                raise ValueError("credentialed_cross_origin_redirect")
        pinned = _validate_public_url(newurl, require_https=self._require_https)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None:
            setattr(redirected, _PINNED_ADDRESS_ATTRIBUTE, pinned)
        return redirected


def _open_url(request: Request, timeout: float = 2, *, require_https: bool = False):
    """Open *request* only to a validated, pinned public address."""
    if getproxies():
        raise ValueError("proxy_not_supported")
    pinned = _validate_public_url(request.full_url, require_https=require_https)
    setattr(request, _PINNED_ADDRESS_ATTRIBUTE, pinned)
    opener = build_opener(
        _PinnedHTTPHandler(),
        _PinnedHTTPSHandler(),
        _PublicHTTPRedirectHandler(require_https=require_https),
        ProxyHandler({}),
    )
    return opener.open(request, timeout=timeout)


def open_public_http_request(
    request: Request,
    timeout: float = 2,
    *,
    source_url: str | None = None,
    require_https: bool = False,
):
    """Pinned public transport used by the browser proxy."""
    if source_url is not None and str(source_url) != request.full_url:
        _validate_public_url(str(source_url), require_https=require_https)
    return _open_url(request, timeout=timeout, require_https=require_https)


def fetch(
    url: str,
    timeout: int = 2,
) -> dict[str, Any]:

    result = {
        "ok": False,
        "status": None,
        "url": url,
        "final_url": "",
        "text": "",
        "error": "",
    }


    try:
        _validate_public_url(url)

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


        with _open_url(
            request,
            timeout=timeout,
        ) as response:

            raw = response.read(
                1_250_000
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
        )[:450000]

        result[
            "ok"
        ] = True


    except ValueError as exc:
        result["error"] = str(exc)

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


def marker_hits(
    text: str,
    values,
) -> list[str]:

    low = clean(
        text,
        500000,
    ).casefold()

    return [
        marker
        for marker in values
        if marker in low
    ]


class ResourceEvidenceResolver:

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
                CREATE TABLE IF NOT EXISTS claim_evidence(
                    evidence_id TEXT PRIMARY KEY,
                    provider_domain TEXT NOT NULL,
                    claim TEXT NOT NULL,
                    finding TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    final_url TEXT NOT NULL DEFAULT '',
                    page_type TEXT NOT NULL DEFAULT '',
                    official INTEGER NOT NULL DEFAULT 0,
                    http_status INTEGER,
                    marker TEXT NOT NULL DEFAULT '',
                    observed_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS
                idx_claim_evidence_provider
                ON claim_evidence(provider_domain);

                CREATE INDEX IF NOT EXISTS
                idx_claim_evidence_claim
                ON claim_evidence(claim);

                CREATE TABLE IF NOT EXISTS provider_claim_state(
                    provider_domain TEXT NOT NULL,
                    claim TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'unknown',
                    confidence TEXT NOT NULL DEFAULT 'unknown',
                    evidence_count INTEGER NOT NULL DEFAULT 0,
                    positive_count INTEGER NOT NULL DEFAULT 0,
                    negative_count INTEGER NOT NULL DEFAULT 0,
                    authoritative_url TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(
                        provider_domain,
                        claim
                    )
                );

                CREATE TABLE IF NOT EXISTS evidence_resolution_runs(
                    run_id TEXT PRIMARY KEY,
                    provider_domain TEXT NOT NULL,
                    pages_attempted INTEGER NOT NULL DEFAULT 0,
                    pages_success INTEGER NOT NULL DEFAULT 0,
                    claims_with_evidence INTEGER NOT NULL DEFAULT 0,
                    promoted_resources INTEGER NOT NULL DEFAULT 0,
                    started_at TEXT NOT NULL,
                    completed_at TEXT NOT NULL
                );
                """
            )

            connection.commit()

        finally:

            connection.close()


    def providers(
        self,
        limit: int = 50,
    ) -> list[dict[str, Any]]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT
                    provider_domain,
                    provider_name,
                    official_root_url,
                    pricing_url,
                    docs_url,
                    terms_url,
                    signup_url,
                    free_status,
                    card_required,
                    commercial_use,
                    zero_cost_eligible,
                    signup_eligible,
                    evidence_count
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


    def candidate_urls(
        self,
        provider: dict[str, Any],
    ) -> list[
        tuple[
            str,
            str,
        ]
    ]:

        provider_host = policy_dynamic_value('dyn_82f758074d0a45518bb1a376', clean(
            provider.get(
                "provider_domain"
            )
        ).casefold())


        root = clean(
            provider.get(
                "official_root_url"
            )
        )


        if not root:

            root = (
                "https://"
                + provider_host
                + "/"
            )


        collected = []


        direct = (
            (
                "pricing",
                provider.get(
                    "pricing_url"
                ),
            ),
            (
                "docs",
                provider.get(
                    "docs_url"
                ),
            ),
            (
                "terms",
                provider.get(
                    "terms_url"
                ),
            ),
            (
                "signup",
                provider.get(
                    "signup_url"
                ),
            ),
        )


        for page_type, url in direct:

            url = clean(
                url
            )

            if url:

                collected.append(
                    (
                        page_type,
                        url,
                    )
                )


        for page_type, suffix in PATHS:

            collected.append(
                (
                    page_type,
                    urljoin(
                        root,
                        suffix,
                    ),
                )
            )


        unique = []
        seen = set()


        for page_type, url in collected:

            normalized = clean(
                url
            )

            if not normalized:

                continue

            if normalized in seen:

                continue

            seen.add(
                normalized
            )

            unique.append(
                (
                    page_type,
                    normalized,
                )
            )


        return unique


    def record_evidence(
        self,
        *,
        provider_domain: str,
        claim: str,
        finding: str,
        source_url: str,
        final_url: str,
        page_type: str,
        official: bool,
        http_status: int | None,
        marker: str,
    ):

        identity = hashlib.sha256(
            (
                provider_domain
                + "|"
                + claim
                + "|"
                + finding
                + "|"
                + final_url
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
                    source_url,
                    final_url,
                    page_type,
                    int(
                        bool(
                            official
                        )
                    ),
                    http_status,
                    marker,
                    utc_now(),
                ),
            )

            connection.commit()

        finally:

            connection.close()


    def evaluate_claim(
        self,
        provider_domain: str,
        claim: str,
    ) -> dict[str, Any]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT *
                FROM claim_evidence
                WHERE provider_domain=?
                  AND claim=?
                  AND official=1
                ORDER BY observed_at DESC
                """,
                (
                    provider_domain,
                    claim,
                ),
            ).fetchall()

        finally:

            connection.close()


        positives = [
            dict(row)
            for row in rows
            if row[
                "finding"
            ] == "positive"
        ]

        negatives = [
            dict(row)
            for row in rows
            if row[
                "finding"
            ] == "negative"
        ]


        if positives and negatives:

            state = "conflict"
            confidence = "review"

        elif positives:

            state = "positive"
            confidence = "official_marker"

        elif negatives:

            state = "negative"
            confidence = "official_marker"

        else:

            state = "unknown"
            confidence = "unknown"


        authoritative_url = ""


        preferred = CLAIM_RULES[
            claim
        ][
            "preferred_pages"
        ]


        relevant = (
            positives
            or negatives
        )


        for row in relevant:

            if row[
                "page_type"
            ] in preferred:

                authoritative_url = clean(
                    row[
                        "final_url"
                    ]
                    or row[
                        "source_url"
                    ]
                )

                break


        if (
            not authoritative_url
            and relevant
        ):

            authoritative_url = clean(
                relevant[0][
                    "final_url"
                ]
                or relevant[0][
                    "source_url"
                ]
            )


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO provider_claim_state(
                    provider_domain,
                    claim,
                    state,
                    confidence,
                    evidence_count,
                    positive_count,
                    negative_count,
                    authoritative_url,
                    updated_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?
                )
                ON CONFLICT(
                    provider_domain,
                    claim
                )
                DO UPDATE SET
                    state=excluded.state,
                    confidence=excluded.confidence,
                    evidence_count=excluded.evidence_count,
                    positive_count=excluded.positive_count,
                    negative_count=excluded.negative_count,
                    authoritative_url=excluded.authoritative_url,
                    updated_at=excluded.updated_at
                """,
                (
                    provider_domain,
                    claim,
                    state,
                    confidence,
                    len(
                        rows
                    ),
                    len(
                        positives
                    ),
                    len(
                        negatives
                    ),
                    authoritative_url,
                    utc_now(),
                ),
            )

            connection.commit()

        finally:

            connection.close()


        return {
            "claim":
                claim,

            "state":
                state,

            "confidence":
                confidence,

            "evidence_count":
                len(
                    rows
                ),

            "positive_count":
                len(
                    positives
                ),

            "negative_count":
                len(
                    negatives
                ),

            "authoritative_url":
                authoritative_url,
        }


    def linked_resource_ids(
        self,
        provider_domain: str,
    ) -> list[str]:

        connection = self._connect()

        try:

            rows = connection.execute(
                """
                SELECT DISTINCT
                    hunter_resource_id
                FROM opportunity_leads
                WHERE opportunity_domain=?
                  AND hunter_resource_id <> ''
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


    def promote_if_authoritative(
        self,
        provider_domain: str,
        claims: dict[str, Any],
    ) -> int:

        free_state = claims.get(
            "free_tier",
            {},
        ).get(
            "state"
        )


        commercial_state = claims.get(
            "commercial_use",
            {},
        ).get(
            "state"
        )


        card_state = claims.get(
            "card_required",
            {},
        ).get(
            "state"
        )


        # Strict promotion contract:
        #
        # free_tier must be proven positive;
        # commercial use must be proven positive;
        # card must be explicitly proven NOT required.
        #
        # Unknown remains fail-closed for signup.

        eligible = (
            free_state
            == "positive"
            and commercial_state
            == "positive"
            and card_state
            == "negative"
        )


        if not eligible:

            return 0


        resource_ids = policy_dynamic_value('dyn_5ae447c038335da2c55c6fdf', self.linked_resource_ids(
            provider_domain
        ))


        if not resource_ids:

            return 0


        connection = self._connect()

        promoted = 0

        try:

            for resource_id in resource_ids:

                result = connection.execute(
                    """
                    UPDATE resources
                    SET
                        verification_status='verified',
                        free_type=CASE
                            WHEN free_type=''
                              OR free_type='unknown'
                            THEN 'free_tier'
                            ELSE free_type
                        END,
                        commercial_use='allowed',
                        last_verified_at=?
                    WHERE resource_id=?
                    """,
                    (
                        utc_now(),
                        resource_id,
                    ),
                )

                promoted += max(
                    0,
                    int(
                        result.rowcount
                        or 0
                    ),
                )


            connection.commit()

        finally:

            connection.close()


        return promoted


    def resolve_provider(
        self,
        provider: dict[str, Any],
    ) -> dict[str, Any]:

        provider_domain = policy_dynamic_value('dyn_2ff90705550161fadb0f715d', clean(
            provider.get(
                "provider_domain"
            )
        ).casefold())


        started = utc_now()


        urls = self.candidate_urls(
            provider
        )


        pages_attempted = 0
        pages_success = 0


        for page_type, url in urls:

            pages_attempted += 1


            fetched = fetch(
                url
            )


            final_url = clean(
                fetched.get(
                    "final_url"
                )
                or url
            )


            final_host = host_of(
                final_url
            )


            official = (
                bool(
                    fetched.get(
                        "ok"
                    )
                )
                and same_provider_family(
                    provider_domain,
                    final_host,
                )
            )


            if fetched.get(
                "ok"
            ):

                pages_success += 1


            if not official:

                continue


            text = clean(
                fetched.get(
                    "text"
                ),
                500000,
            )


            for claim, rules in CLAIM_RULES.items():

                if (
                    page_type
                    not in rules[
                        "preferred_pages"
                    ]
                ):

                    continue


                positive_hits = marker_hits(
                    text,
                    rules[
                        "positive"
                    ],
                )


                negative_hits = marker_hits(
                    text,
                    rules[
                        "negative"
                    ],
                )


                for marker in positive_hits:

                    self.record_evidence(
                        provider_domain=provider_domain,
                        claim=claim,
                        finding="positive",
                        source_url=url,
                        final_url=final_url,
                        page_type=page_type,
                        official=True,
                        http_status=fetched.get(
                            "status"
                        ),
                        marker=marker,
                    )


                for marker in negative_hits:

                    self.record_evidence(
                        provider_domain=provider_domain,
                        claim=claim,
                        finding="negative",
                        source_url=url,
                        final_url=final_url,
                        page_type=page_type,
                        official=True,
                        http_status=fetched.get(
                            "status"
                        ),
                        marker=marker,
                    )


            time.sleep(
                0.10
            )


        claim_states = {}


        for claim in CLAIM_RULES:

            claim_states[
                claim
            ] = self.evaluate_claim(
                provider_domain,
                claim,
            )


        promoted = self.promote_if_authoritative(
            provider_domain,
            claim_states,
        )


        claims_with_evidence = sum(
            1
            for state
            in claim_states.values()
            if state[
                "state"
            ]
            != "unknown"
        )


        run_id = hashlib.sha256(
            (
                provider_domain
                + "|"
                + started
            ).encode(
                "utf-8"
            )
        ).hexdigest()[:24]


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO evidence_resolution_runs(
                    run_id,
                    provider_domain,
                    pages_attempted,
                    pages_success,
                    claims_with_evidence,
                    promoted_resources,
                    started_at,
                    completed_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?
                )
                """,
                (
                    run_id,
                    provider_domain,
                    pages_attempted,
                    pages_success,
                    claims_with_evidence,
                    promoted,
                    started,
                    utc_now(),
                ),
            )

            connection.commit()

        finally:

            connection.close()


        return {
            "provider_domain":
                provider_domain,

            "provider_name":
                clean(
                    provider.get(
                        "provider_name"
                    )
                ),

            "previous_free_status":
                clean(
                    provider.get(
                        "free_status"
                    )
                ),

            "previous_zero_cost":
                bool(
                    provider.get(
                        "zero_cost_eligible"
                    )
                ),

            "pages_attempted":
                pages_attempted,

            "pages_success":
                pages_success,

            "claims_with_evidence":
                claims_with_evidence,

            "promoted_resources":
                promoted,

            "claims":
                claim_states,
        }


    def resolve_all(
        self,
        limit: int = 50,
    ) -> dict[str, Any]:

        providers = policy_dynamic_value('dyn_c5f80fa495155f7fe52bd0e7', self.providers(
            limit
        ))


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
                "PROVIDER|"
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

                result = self.resolve_provider(
                    provider
                )

            except Exception as exc:

                result = {
                    "provider_domain":
                        domain,

                    "provider_name":
                        clean(
                            provider.get(
                                "provider_name"
                            )
                        ),

                    "error":
                        type(exc).__name__
                        + ": "
                        + str(exc),

                    "pages_attempted":
                        0,

                    "pages_success":
                        0,

                    "claims_with_evidence":
                        0,

                    "promoted_resources":
                        0,

                    "claims":
                        {},
                }


            results.append(
                result
            )


            print(
                "RESULT|pages="
                + str(
                    result.get(
                        "pages_success",
                        0,
                    )
                )
                + "|claims="
                + str(
                    result.get(
                        "claims_with_evidence",
                        0,
                    )
                )
                + "|promoted="
                + str(
                    result.get(
                        "promoted_resources",
                        0,
                    )
                )
            )


        return {
            "version":
                VERSION,

            "resolved_at":
                utc_now(),

            "provider_count":
                len(
                    providers
                ),

            "successful_providers":
                sum(
                    1
                    for item in results
                    if item.get(
                        "pages_success",
                        0,
                    )
                    > 0
                ),

            "providers_with_claim_evidence":
                sum(
                    1
                    for item in results
                    if item.get(
                        "claims_with_evidence",
                        0,
                    )
                    > 0
                ),

            "promoted_resources":
                sum(
                    int(
                        item.get(
                            "promoted_resources",
                            0,
                        )
                        or 0
                    )
                    for item in results
                ),

            "automatic_signup":
                False,

            "payment_used":
                False,

            "captcha_bypass":
                False,

            "results":
                results,
        }


__all__ = [
    "ResourceEvidenceResolver",
]
