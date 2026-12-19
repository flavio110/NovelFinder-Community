from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

from dataclasses import dataclass, asdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any
import hashlib
import json
import random
import secrets
import string


VERSION = "1.0-j3f5e20h-s1"


# ==========================================================
# HARD CONTRACT
# ==========================================================
#
# Synthetic values produced by this module are valid ONLY
# for local tests, unit tests or a provider's documented
# sandbox/test environment.
#
# They must never be submitted as a real person's identity
# to a production signup/KYC/payment/verification flow.
# ==========================================================


SANDBOX_ONLY_TYPES = {
    "phone",
    "document",
    "address",
    "date_of_birth",
    "payment_card",
    "kyc",
    "captcha",
    "sms_code",
    "two_factor_code",
}


REAL_WORLD_BLOCKED_TYPES = {
    "document",
    "payment_card",
    "kyc",
    "captcha",
    "sms_code",
    "two_factor_code",
}


@dataclass
class SyntheticValue:

    field_type: str
    value: Any

    synthetic: bool = True
    sandbox_only: bool = True
    production_allowed: bool = False

    provider: str = "unknown"
    source: str = "novelfinder"

    note: str = ""

    generated_at: str = ""


    def payload(self) -> dict[str, Any]:

        return asdict(
            self
        )


def utc_now() -> str:

    return datetime.now(
        timezone.utc
    ).isoformat(
        timespec="seconds"
    )


def token(
    prefix: str,
    length: int = 12,
) -> str:

    alphabet = (
        string.ascii_uppercase
        + string.digits
    )

    suffix = "".join(
        secrets.choice(
            alphabet
        )
        for _ in range(
            max(
                4,
                int(length),
            )
        )
    )

    return (
        prefix
        + "-"
        + suffix
    )


def synthetic_phone() -> SyntheticValue:

    # Clearly marked sandbox value.
    # Not intended to be a routable phone number.

    value = (
        "+1-202-555-01"
        + str(
            secrets.randbelow(100)
        ).zfill(2)
    )

    return SyntheticValue(
        field_type="phone",
        value=value,
        provider="local_synthetic",
        source="fictional_test_range",
        note=(
            "Synthetic test phone. "
            "Do not use for real SMS verification."
        ),
        generated_at=utc_now(),
    )


def synthetic_document() -> SyntheticValue:

    value = token(
        "TEST-DOC",
        16,
    )

    return SyntheticValue(
        field_type="document",
        value=value,
        note=(
            "Non-government synthetic document token."
        ),
        generated_at=utc_now(),
    )


def synthetic_address() -> SyntheticValue:

    number = (
        100
        + secrets.randbelow(
            800
        )
    )

    value = {
        "street":
            str(number)
            + " Test Avenue",

        "city":
            "Example City",

        "state":
            "Test State",

        "postal_code":
            "00000-TEST",

        "country":
            "Sandbox",

        "synthetic":
            True,
    }


    return SyntheticValue(
        field_type="address",
        value=value,
        note=(
            "Synthetic non-deliverable address."
        ),
        generated_at=utc_now(),
    )


def synthetic_birth_date() -> SyntheticValue:

    year = (
        1980
        + secrets.randbelow(
            20
        )
    )

    month = (
        1
        + secrets.randbelow(
            12
        )
    )

    day = (
        1
        + secrets.randbelow(
            28
        )
    )


    value = date(
        year,
        month,
        day,
    ).isoformat()


    return SyntheticValue(
        field_type="date_of_birth",
        value=value,
        note=(
            "Synthetic DOB for sandbox testing only."
        ),
        generated_at=utc_now(),
    )


def synthetic_payment_card() -> SyntheticValue:

    # Deliberately NOT a usable PAN.
    # Provider-specific sandbox adapters can later replace
    # this with official provider test tokens.

    value = {
        "payment_method":
            token(
                "TEST-PAYMENT",
                12,
            ),

        "pan":
            "SANDBOX_ONLY",

        "expiry":
            "TEST",

        "cvv":
            "TEST",

        "synthetic":
            True,
    }


    return SyntheticValue(
        field_type="payment_card",
        value=value,
        source="non_payment_placeholder",
        note=(
            "Never usable as a real payment method."
        ),
        generated_at=utc_now(),
    )


def synthetic_kyc() -> SyntheticValue:

    value = {
        "verification_id":
            token(
                "TEST-KYC",
                18,
            ),

        "status":
            "sandbox_simulated",

        "identity_verified":
            False,

        "synthetic":
            True,
    }


    return SyntheticValue(
        field_type="kyc",
        value=value,
        note=(
            "Simulation only. Does not represent real KYC."
        ),
        generated_at=utc_now(),
    )


def synthetic_captcha() -> SyntheticValue:

    value = {
        "token":
            token(
                "TEST-CAPTCHA",
                16,
            ),

        "status":
            "sandbox_simulated",

        "captcha_solved":
            False,
    }


    return SyntheticValue(
        field_type="captcha",
        value=value,
        note=(
            "Test marker only. "
            "Cannot solve or bypass a production CAPTCHA."
        ),
        generated_at=utc_now(),
    )


def synthetic_sms_code() -> SyntheticValue:

    value = str(
        secrets.randbelow(
            1_000_000
        )
    ).zfill(
        6
    )


    return SyntheticValue(
        field_type="sms_code",
        value=value,
        note=(
            "Synthetic OTP for a local/provider sandbox only."
        ),
        generated_at=utc_now(),
    )


def synthetic_two_factor_code() -> SyntheticValue:

    value = str(
        secrets.randbelow(
            1_000_000
        )
    ).zfill(
        6
    )


    return SyntheticValue(
        field_type="two_factor_code",
        value=value,
        note=(
            "Synthetic 2FA code for sandbox tests only."
        ),
        generated_at=utc_now(),
    )


SANDBOX_ADAPTERS = {
    "twilio": {
        "capabilities": [
            "phone",
            "sms",
        ],

        "mode":
            "provider_test_environment",

        "production_use":
            False,

        "description":
            "Use Twilio documented test credentials/"
            "magic-number facilities when configured.",
    },

    "stripe": {
        "capabilities": [
            "payment_card",
            "payment",
        ],

        "mode":
            "provider_test_environment",

        "production_use":
            False,

        "description":
            "Use Stripe official test mode and "
            "provider-documented test payment methods.",
    },

    "persona": {
        "capabilities": [
            "document",
            "kyc",
            "identity",
        ],

        "mode":
            "provider_test_environment",

        "production_use":
            False,

        "description":
            "Use Persona sandbox/test inquiries when "
            "configured by the developer.",
    },

    "recaptcha": {
        "capabilities": [
            "captcha",
        ],

        "mode":
            "provider_test_environment",

        "production_use":
            False,

        "description":
            "Use only official reCAPTCHA test configuration "
            "owned by the developer.",
    },
}


class SyntheticTestDataBroker:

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
            / "synthetic_test_data"
        )

        self.data_dir.mkdir(
            parents=True,
            exist_ok=True,
        )


    def adapters(
        self,
    ) -> dict[str, Any]:

        return dict(
            SANDBOX_ADAPTERS
        )


    def generate(
        self,
        field_type: str,
        *,
        mode: str = "sandbox",
    ) -> dict[str, Any]:

        selected = (
            str(
                field_type
                or ""
            )
            .strip()
            .casefold()
        )


        if mode != "sandbox":

            return {
                "ok":
                    False,

                "field_type":
                    selected,

                "reason":
                    "synthetic_data_blocked_outside_sandbox",

                "production_allowed":
                    False,
            }


        generators = {
            "phone":
                synthetic_phone,

            "document":
                synthetic_document,

            "address":
                synthetic_address,

            "date_of_birth":
                synthetic_birth_date,

            "birth_date":
                synthetic_birth_date,

            "payment":
                synthetic_payment_card,

            "payment_card":
                synthetic_payment_card,

            "card":
                synthetic_payment_card,

            "kyc":
                synthetic_kyc,

            "captcha":
                synthetic_captcha,

            "sms_code":
                synthetic_sms_code,

            "two_factor_code":
                synthetic_two_factor_code,

            "2fa":
                synthetic_two_factor_code,

            "2fa_code":
                synthetic_two_factor_code,
        }


        generator = generators.get(
            selected
        )


        if generator is None:

            return {
                "ok":
                    False,

                "field_type":
                    selected,

                "reason":
                    "unsupported_synthetic_field",

                "production_allowed":
                    False,
            }


        result = generator().payload()


        return {
            "ok":
                True,

            **result,
        }


    def generate_bundle(
        self,
    ) -> dict[str, Any]:

        fields = (
            "phone",
            "document",
            "address",
            "date_of_birth",
            "payment_card",
            "kyc",
            "captcha",
            "sms_code",
            "two_factor_code",
        )


        return {
            field:
                self.generate(
                    field,
                    mode="sandbox",
                )

            for field in fields
        }


    def routing_decision(
        self,
        *,
        field_type: str,
        environment: str,
        provider_supports_sandbox: bool = False,
    ) -> dict[str, Any]:

        field = (
            str(
                field_type
                or ""
            )
            .strip()
            .casefold()
        )


        env = (
            str(
                environment
                or ""
            )
            .strip()
            .casefold()
        )


        if env in {
            "sandbox",
            "test",
            "development",
            "dev",
        }:

            return {
                "route":
                    "synthetic_test_data",

                "automatic":
                    True,

                "production_allowed":
                    False,

                "provider_sandbox":
                    bool(
                        provider_supports_sandbox
                    ),
            }


        # Any production/signup-real flow stays fail-closed.

        return {
            "route":
                "human_gateway",

            "automatic":
                False,

            "production_allowed":
                False,

            "reason":
                (
                    "real_identity_or_verification_data_required"
                ),
        }


    def write_test_bundle(
        self,
    ) -> Path:

        bundle = self.generate_bundle()


        path = (
            self.data_dir
            / "latest_sandbox_bundle.json"
        )


        path.write_text(
            json.dumps(
                bundle,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


        return path


__all__ = [
    "SyntheticTestDataBroker",
    "SyntheticValue",
    "SANDBOX_ADAPTERS",
]
