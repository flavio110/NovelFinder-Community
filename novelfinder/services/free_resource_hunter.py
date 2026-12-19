from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlparse
import hashlib
import json
import re
import sqlite3


ENGINE_VERSION = "1.0-j3f5e20b"


RESOURCE_CATEGORIES = ()


FREE_TYPES = (
    "open_source_local",
    "free_api",
    "free_tier",
    "free_credits",
    "community_service",
    "public_dataset",
    "public_model",
    "unknown",
)


SIGNUP_STATES = (
    "not_required",
    "discovered",
    "signup_available",
    "user_approval_required",
    "email_verification_required",
    "sms_verification_required",
    "captcha_required",
    "registered",
    "credential_saved",
    "tested",
    "active",
    "failed",
)


@dataclass
class ResourceCandidate:
    name: str
    url: str
    provider: str = "unknown"
    category: str = "other"
    free_type: str = "unknown"
    description: str = ""
    license_name: str = ""
    commercial_use: str = "unknown"
    adult_content_policy: str = "unknown"
    api_available: bool = False
    api_key_required: bool = False
    registration_required: bool = False
    local_capable: bool = False
    open_source: bool = False
    free_limit: str = ""
    source_query: str = ""
    source_engine: str = ""
    evidence_url: str = ""
    discovered_at: str = ""
    last_verified_at: str = ""
    verification_status: str = "unverified"
    signup_state: str = "discovered"
    score: float = 0.0


def _utc_now() -> str:
    return datetime.now(
        timezone.utc
    ).isoformat(
        timespec="seconds"
    )


def _clean(value: Any, limit: int = 50) -> str:
    return str(
        value or ""
    ).strip()[:limit]


def _domain(url: str) -> str:
    try:
        return (
            urlparse(url)
            .netloc
            .casefold()
            .removeprefix("www.")
        )
    except Exception:
        return ""


def _fingerprint(
    provider: str,
    name: str,
    url: str,
) -> str:
    raw = "|".join(
        (
            _clean(provider, 300).casefold(),
            _clean(name, 500).casefold(),
            _domain(url),
        )
    )

    return hashlib.sha256(
        raw.encode(
            "utf-8",
            errors="ignore",
        )
    ).hexdigest()


def resource_queries() -> list[str]:
    return [
        "free AI API no credit card commercial use",
        "open source AI model GitHub commercial use",
        "free LLM API tier developers",
        "free translation API open source",
        "free text to speech API open source TTS",
        "free speech to text API open source Whisper",
        "free speaker diarization model API",
        "free OCR API open source OCR",
        "free AI image generation API open source",
        "free AI video generation open source API",
        "free GPU cloud tier AI",
        "free CPU cloud compute developers",
        "free object storage tier API",
        "free database tier developers",
        "free web search API developers",
        "free AI research API search",
        "free automation hosting open source",
        "free model hosting inference API",
        "free dataset hosting AI",
        "free subtitle translation dubbing tools",
        "free audio enhancement AI open source",
    ]


class FreeResourceHunter:

    def __init__(
        self,
        database_path: Path | str,
    ) -> None:

        self.database_path = Path(
            database_path
        ).resolve()

        self.database_path.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

        self._initialize()


    def _connect(self) -> sqlite3.Connection:

        connection = sqlite3.connect(
            self.database_path,
            timeout=30,
        )

        connection.row_factory = sqlite3.Row

        connection.execute(
            "PRAGMA busy_timeout=30000"
        )

        return connection


    def _initialize(self) -> None:

        with self._connect() as connection:

            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS resources (
                    resource_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL,
                    domain TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'other',
                    free_type TEXT NOT NULL DEFAULT 'unknown',
                    description TEXT NOT NULL DEFAULT '',
                    license_name TEXT NOT NULL DEFAULT '',
                    commercial_use TEXT NOT NULL DEFAULT 'unknown',
                    adult_content_policy TEXT NOT NULL DEFAULT 'unknown',
                    api_available INTEGER NOT NULL DEFAULT 0,
                    api_key_required INTEGER NOT NULL DEFAULT 0,
                    registration_required INTEGER NOT NULL DEFAULT 0,
                    local_capable INTEGER NOT NULL DEFAULT 0,
                    open_source INTEGER NOT NULL DEFAULT 0,
                    free_limit TEXT NOT NULL DEFAULT '',
                    verification_status TEXT NOT NULL DEFAULT 'unverified',
                    signup_state TEXT NOT NULL DEFAULT 'discovered',
                    score REAL NOT NULL DEFAULT 0,
                    source_query TEXT NOT NULL DEFAULT '',
                    source_engine TEXT NOT NULL DEFAULT '',
                    evidence_url TEXT NOT NULL DEFAULT '',
                    discovered_at TEXT NOT NULL,
                    last_verified_at TEXT NOT NULL DEFAULT '',
                    last_used_at TEXT,
                    use_count INTEGER NOT NULL DEFAULT 0,
                    active INTEGER NOT NULL DEFAULT 1,
                    notes TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS
                idx_free_resources_category
                ON resources(category);

                CREATE INDEX IF NOT EXISTS
                idx_free_resources_score
                ON resources(score DESC);

                CREATE INDEX IF NOT EXISTS
                idx_free_resources_status
                ON resources(verification_status);

                CREATE TABLE IF NOT EXISTS resource_capabilities (
                    resource_id TEXT NOT NULL,
                    capability TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0,
                    verified INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(resource_id, capability)
                );

                CREATE TABLE IF NOT EXISTS resource_checks (
                    check_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    resource_id TEXT NOT NULL,
                    check_type TEXT NOT NULL,
                    result TEXT NOT NULL,
                    evidence TEXT NOT NULL DEFAULT '',
                    checked_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signup_workflow (
                    resource_id TEXT PRIMARY KEY,
                    state TEXT NOT NULL DEFAULT 'discovered',
                    signup_url TEXT NOT NULL DEFAULT '',
                    requires_email INTEGER NOT NULL DEFAULT 0,
                    requires_sms INTEGER NOT NULL DEFAULT 0,
                    requires_captcha INTEGER NOT NULL DEFAULT 0,
                    requires_terms_acceptance INTEGER NOT NULL DEFAULT 0,
                    credential_name TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS search_history (
                    search_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL,
                    engine TEXT NOT NULL DEFAULT '',
                    result_count INTEGER NOT NULL DEFAULT 0,
                    useful_count INTEGER NOT NULL DEFAULT 0,
                    searched_at TEXT NOT NULL
                );
                """
            )

            connection.commit()


    def classify(
        self,
        *,
        name: str,
        description: str = "",
        url: str = "",
    ) -> dict[str, Any]:

        text = " ".join(
            (
                _clean(name),
                _clean(description),
                _clean(url),
            )
        ).casefold()

        category_rules = [
            (
                "video_generation",
                (
                    "text to video",
                    "video generation",
                    "video generator",
                    "wan",
                    "hunyuanvideo",
                    "veo",
                ),
            ),
            (
                "image_generation",
                (
                    "stable diffusion",
                    "flux",
                    "image generation",
                    "text to image",
                ),
            ),
            (
                "tts",
                (
                    "text to speech",
                    "tts",
                    "voice synthesis",
                    "speech synthesis",
                ),
            ),
            (
                "asr",
                (
                    "speech to text",
                    "asr",
                    "whisper",
                    "transcription api",
                ),
            ),
            (
                "translation",
                (
                    "translation api",
                    "translator",
                    "machine translation",
                ),
            ),
            (
                "ocr",
                (
                    "ocr",
                    "optical character",
                ),
            ),
            (
                "compute_gpu",
                (
                    "gpu cloud",
                    "free gpu",
                    "cuda",
                ),
            ),
            (
                "storage",
                (
                    "object storage",
                    "storage api",
                    "s3 compatible",
                ),
            ),
            (
                "web_search",
                (
                    "search api",
                    "web search",
                    "search engine api",
                ),
            ),
            (
                "llm",
                (
                    "llm",
                    "language model",
                    "chat completion",
                    "openai compatible",
                ),
            ),
        ]

        category = "other"

        for candidate, tokens in category_rules:

            if any(
                token in text
                for token in tokens
            ):
                category = candidate
                break


        free_type = "unknown"

        if any(
            token in text
            for token in (
                "open source",
                "apache-2",
                "mit license",
                "github.com",
            )
        ):
            free_type = (
                "open_source_local"
            )

        elif any(
            token in text
            for token in (
                "free tier",
                "free plan",
                "free api",
                "free quota",
            )
        ):
            free_type = (
                "free_tier"
            )

        elif any(
            token in text
            for token in (
                "free credits",
                "free credit",
            )
        ):
            free_type = (
                "free_credits"
            )


        return {
            "category":
                category,

            "free_type":
                free_type,
        }


    def calculate_score(
        self,
        candidate: ResourceCandidate,
    ) -> float:

        score = 0.0

        if candidate.free_type == "open_source_local":
            score += 30

        elif candidate.free_type == "free_api":
            score += 26

        elif candidate.free_type == "free_tier":
            score += 20

        elif candidate.free_type == "public_model":
            score += 24

        elif candidate.free_type == "public_dataset":
            score += 20

        elif candidate.free_type == "free_credits":
            score += 8


        if candidate.open_source:
            score += 15

        if candidate.local_capable:
            score += 15

        if candidate.api_available:
            score += 10

        if (
            candidate.commercial_use
            == "allowed"
        ):
            score += 15

        elif (
            candidate.commercial_use
            == "prohibited"
        ):
            score -= 50


        if (
            candidate.registration_required
        ):
            score -= 3


        if (
            candidate.verification_status
            == "verified"
        ):
            score += 10


        return round(
            max(
                -100,
                min(
                    100,
                    score,
                ),
            ),
            2,
        )


    def upsert(
        self,
        candidate: ResourceCandidate,
    ) -> str:

        if not candidate.discovered_at:
            candidate.discovered_at = (
                _utc_now()
            )


        classification = self.classify(
            name=candidate.name,
            description=candidate.description,
            url=candidate.url,
        )


        if (
            candidate.category
            == "other"
        ):
            candidate.category = (
                classification[
                    "category"
                ]
            )


        if (
            candidate.free_type
            == "unknown"
        ):
            candidate.free_type = (
                classification[
                    "free_type"
                ]
            )


        candidate.score = (
            self.calculate_score(
                candidate
            )
        )


        resource_id = policy_dynamic_value('dyn_13d26010db9e278f1e042ed5', _fingerprint(
            candidate.provider,
            candidate.name,
            candidate.url,
        ))


        with self._connect() as connection:

            connection.execute(
                """
                INSERT INTO resources(
                    resource_id,
                    name,
                    provider,
                    url,
                    domain,
                    category,
                    free_type,
                    description,
                    license_name,
                    commercial_use,
                    adult_content_policy,
                    api_available,
                    api_key_required,
                    registration_required,
                    local_capable,
                    open_source,
                    free_limit,
                    verification_status,
                    signup_state,
                    score,
                    source_query,
                    source_engine,
                    evidence_url,
                    discovered_at,
                    last_verified_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,
                    ?,?,?,?,?,?,?,?,?,?,
                    ?,?,?,?,?
                )
                ON CONFLICT(resource_id)
                DO UPDATE SET
                    category=excluded.category,
                    free_type=excluded.free_type,
                    description=excluded.description,
                    license_name=excluded.license_name,
                    commercial_use=excluded.commercial_use,
                    adult_content_policy=excluded.adult_content_policy,
                    api_available=excluded.api_available,
                    api_key_required=excluded.api_key_required,
                    registration_required=excluded.registration_required,
                    local_capable=excluded.local_capable,
                    open_source=excluded.open_source,
                    free_limit=excluded.free_limit,
                    verification_status=excluded.verification_status,
                    signup_state=excluded.signup_state,
                    score=excluded.score,
                    source_query=excluded.source_query,
                    source_engine=excluded.source_engine,
                    evidence_url=excluded.evidence_url,
                    last_verified_at=excluded.last_verified_at
                """,
                (
                    resource_id,
                    _clean(
                        candidate.name,
                        600,
                    ),
                    _clean(
                        candidate.provider,
                        400,
                    ),
                    _clean(
                        candidate.url,
                        3000,
                    ),
                    _domain(
                        candidate.url
                    ),
                    candidate.category
                    if candidate.category
                    in RESOURCE_CATEGORIES
                    else "other",
                    candidate.free_type
                    if candidate.free_type
                    in FREE_TYPES
                    else "unknown",
                    _clean(
                        candidate.description,
                        8000,
                    ),
                    _clean(
                        candidate.license_name,
                        300,
                    ),
                    _clean(
                        candidate.commercial_use,
                        80,
                    ),
                    _clean(
                        candidate.adult_content_policy,
                        120,
                    ),
                    int(
                        candidate.api_available
                    ),
                    int(
                        candidate.api_key_required
                    ),
                    int(
                        candidate.registration_required
                    ),
                    int(
                        candidate.local_capable
                    ),
                    int(
                        candidate.open_source
                    ),
                    _clean(
                        candidate.free_limit,
                        1500,
                    ),
                    _clean(
                        candidate.verification_status,
                        80,
                    ),
                    candidate.signup_state
                    if candidate.signup_state
                    in SIGNUP_STATES
                    else "discovered",
                    float(
                        candidate.score
                    ),
                    _clean(
                        candidate.source_query,
                        2000,
                    ),
                    _clean(
                        candidate.source_engine,
                        200,
                    ),
                    _clean(
                        candidate.evidence_url,
                        3000,
                    ),
                    candidate.discovered_at,
                    candidate.last_verified_at,
                ),
            )

            connection.commit()


        return resource_id


    def mark_capability(
        self,
        resource_id: str,
        capability: str,
        *,
        confidence: float,
        verified: bool = False,
    ) -> None:

        with self._connect() as connection:

            connection.execute(
                """
                INSERT INTO resource_capabilities(
                    resource_id,
                    capability,
                    confidence,
                    verified
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(
                    resource_id,
                    capability
                )
                DO UPDATE SET
                    confidence=excluded.confidence,
                    verified=MAX(
                        resource_capabilities.verified,
                        excluded.verified
                    )
                """,
                (
                    resource_id,
                    _clean(
                        capability,
                        200,
                    ),
                    max(
                        0.0,
                        min(
                            1.0,
                            float(
                                confidence
                            ),
                        ),
                    ),
                    1
                    if verified
                    else 0,
                ),
            )

            connection.commit()


    def create_signup_workflow(
        self,
        resource_id: str,
        *,
        signup_url: str,
        requires_email: bool = True,
        requires_sms: bool = False,
        requires_captcha: bool = True,
        requires_terms_acceptance: bool = True,
        credential_name: str = "",
    ) -> None:

        # This engine deliberately never bypasses CAPTCHA,
        # email/SMS verification or legal acceptance.
        #
        # Those steps become explicit human-approval states.
        state = "signup_available"

        if (
            requires_captcha
            or requires_terms_acceptance
        ):
            state = (
                "user_approval_required"
            )


        with self._connect() as connection:

            connection.execute(
                """
                INSERT INTO signup_workflow(
                    resource_id,
                    state,
                    signup_url,
                    requires_email,
                    requires_sms,
                    requires_captcha,
                    requires_terms_acceptance,
                    credential_name,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(resource_id)
                DO UPDATE SET
                    state=excluded.state,
                    signup_url=excluded.signup_url,
                    requires_email=excluded.requires_email,
                    requires_sms=excluded.requires_sms,
                    requires_captcha=excluded.requires_captcha,
                    requires_terms_acceptance=
                        excluded.requires_terms_acceptance,
                    credential_name=excluded.credential_name,
                    updated_at=excluded.updated_at
                """,
                (
                    resource_id,
                    state,
                    _clean(
                        signup_url,
                        3000,
                    ),
                    int(
                        requires_email
                    ),
                    int(
                        requires_sms
                    ),
                    int(
                        requires_captcha
                    ),
                    int(
                        requires_terms_acceptance
                    ),
                    _clean(
                        credential_name,
                        300,
                    ),
                    _utc_now(),
                ),
            )

            connection.execute(
                """
                UPDATE resources
                SET signup_state=?
                WHERE resource_id=?
                """,
                (
                    state,
                    resource_id,
                ),
            )

            connection.commit()


    def best_resources(
        self,
        *,
        category: str = "",
        limit: int = 50,
        verified_only: bool = False,
    ) -> list[dict[str, Any]]:

        where = [
            "active=1"
        ]

        params: list[Any] = []


        if category:

            where.append(
                "category=?"
            )

            params.append(
                category
            )


        if verified_only:

            where.append(
                "verification_status='verified'"
            )


        params.append(
            max(
                1,
                min(
                    200,
                    int(
                        limit
                    ),
                ),
            )
        )


        sql = (
            """
            SELECT *
            FROM resources
            WHERE
            """
            + " AND ".join(
                where
            )
            + """
            ORDER BY
                score DESC,
                last_verified_at DESC,
                discovered_at DESC
            LIMIT ?
            """
        )


        with self._connect() as connection:

            rows = connection.execute(
                sql,
                params,
            ).fetchall()


        return [
            dict(row)
            for row in rows
        ]


    def summary(self) -> dict[str, Any]:

        with self._connect() as connection:

            total = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM resources
                    """
                ).fetchone()[0]
            )

            verified = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM resources
                    WHERE verification_status='verified'
                    """
                ).fetchone()[0]
            )

            active = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM resources
                    WHERE active=1
                    """
                ).fetchone()[0]
            )

            signup_pending = int(
                connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM signup_workflow
                    WHERE state NOT IN (
                        'registered',
                        'credential_saved',
                        'tested',
                        'active'
                    )
                    """
                ).fetchone()[0]
            )


        return {
            "version":
                ENGINE_VERSION,

            "database":
                str(
                    self.database_path
                ),

            "total":
                total,

            "verified":
                verified,

            "active":
                active,

            "signup_pending":
                signup_pending,

            "query_count":
                len(
                    resource_queries()
                ),
        }
