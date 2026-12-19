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
import re
import sqlite3

from playwright.sync_api import sync_playwright


VERSION = "1.0-j3f5e20m"

SIGNUP_URL = (
    "https://console.groq.com/authenticate/signup"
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


def normalized(
    value: Any,
) -> str:

    return re.sub(
        r"\s+",
        " ",
        clean(
            value,
            20000,
        ),
    ).strip()


class InteractiveSignupObserver:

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

        self.screenshot = (
            self.root
            / "data"
            / "free_resource_hunter"
            / "j3f5e20m_groq_signup_rendered.png"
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
                CREATE TABLE IF NOT EXISTS signup_observer_runs(
                    run_id TEXT PRIMARY KEY,
                    provider_domain TEXT NOT NULL,
                    signup_url TEXT NOT NULL,
                    final_url TEXT NOT NULL DEFAULT '',
                    http_status INTEGER,
                    page_title TEXT NOT NULL DEFAULT '',
                    rendered INTEGER NOT NULL DEFAULT 0,
                    input_count INTEGER NOT NULL DEFAULT 0,
                    button_count INTEGER NOT NULL DEFAULT 0,
                    link_count INTEGER NOT NULL DEFAULT 0,
                    checkbox_count INTEGER NOT NULL DEFAULT 0,
                    captcha_detected INTEGER NOT NULL DEFAULT 0,
                    terms_detected INTEGER NOT NULL DEFAULT 0,
                    email_detected INTEGER NOT NULL DEFAULT 0,
                    password_detected INTEGER NOT NULL DEFAULT 0,
                    google_detected INTEGER NOT NULL DEFAULT 0,
                    github_detected INTEGER NOT NULL DEFAULT 0,
                    sso_detected INTEGER NOT NULL DEFAULT 0,
                    phone_detected INTEGER NOT NULL DEFAULT 0,
                    external_account_created INTEGER NOT NULL DEFAULT 0,
                    terms_accepted INTEGER NOT NULL DEFAULT 0,
                    form_submitted INTEGER NOT NULL DEFAULT 0,
                    observed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signup_observer_controls(
                    control_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    provider_domain TEXT NOT NULL,
                    control_type TEXT NOT NULL,
                    text_value TEXT NOT NULL DEFAULT '',
                    input_type TEXT NOT NULL DEFAULT '',
                    name_value TEXT NOT NULL DEFAULT '',
                    placeholder TEXT NOT NULL DEFAULT '',
                    href TEXT NOT NULL DEFAULT '',
                    aria_label TEXT NOT NULL DEFAULT '',
                    disabled INTEGER NOT NULL DEFAULT 0,
                    observed_at TEXT NOT NULL
                );
                """
            )

            connection.commit()

        finally:

            connection.close()


    def resource_gate(self) -> dict[str, str]:

        connection = self._connect()

        try:

            row = connection.execute(
                """
                SELECT
                    f.state AS free_state,
                    c.state AS commercial_state,
                    card.state AS card_state

                FROM provider_claim_state f

                JOIN provider_claim_state c
                  ON c.provider_domain=f.provider_domain
                 AND c.claim='commercial_use'

                JOIN provider_claim_state card
                  ON card.provider_domain=f.provider_domain
                 AND card.claim='card_required'

                WHERE f.provider_domain='console.groq.com'
                  AND f.claim='free_tier'
                """
            ).fetchone()


            if row is None:

                return {}


            return dict(
                row
            )

        finally:

            connection.close()


    def _control(
        self,
        locator,
        index: int,
        control_type: str,
    ) -> dict[str, Any]:

        item = locator.nth(
            index
        )


        try:

            text_value = normalized(
                item.inner_text(
                    timeout=1000
                )
            )

        except Exception:

            text_value = ""


        def attr(
            name: str,
        ) -> str:

            try:

                return clean(
                    item.get_attribute(
                        name,
                        timeout=1000,
                    )
                )

            except Exception:

                return ""


        try:

            disabled = policy_dynamic_value('dyn_b931c596ccce0f9c0cfd00e3', item.is_disabled(
                timeout=1000
            ))

        except Exception:

            disabled = policy_site_value('legacy.novelfinder.services.interactive_signup_observer.disabled.L248', 'site_0033c45df81936d90ad4c9e8', expected_type=bool)


        return {
            "control_type":
                control_type,

            "text_value":
                text_value,

            "input_type":
                attr(
                    "type"
                ),

            "name_value":
                attr(
                    "name"
                ),

            "placeholder":
                attr(
                    "placeholder"
                ),

            "href":
                attr(
                    "href"
                ),

            "aria_label":
                attr(
                    "aria-label"
                ),

            "disabled":
                bool(
                    disabled
                ),
        }


    def _collect_controls(
        self,
        page,
    ) -> list[dict[str, Any]]:

        result = []


        selectors = (
            (
                "input",
                "input",
            ),
            (
                "button",
                "button",
            ),
            (
                "link",
                "a",
            ),
            (
                "select",
                "select",
            ),
            (
                "textarea",
                "textarea",
            ),
        )


        for control_type, selector in selectors:

            locator = page.locator(
                selector
            )


            try:

                count = min(
                    locator.count(),
                    200,
                )

            except Exception:

                count = 0


            for index in range(
                count
            ):

                try:

                    result.append(
                        self._control(
                            locator,
                            index,
                            control_type,
                        )
                    )

                except Exception:

                    continue


        return result


    def run(
        self,
    ) -> dict[str, Any]:

        gate = self.resource_gate()


        if gate.get(
            "free_state"
        ) != "positive":

            raise RuntimeError(
                "GROQ_FREE_GATE_NOT_READY"
            )


        if gate.get(
            "commercial_state"
        ) != "positive":

            raise RuntimeError(
                "GROQ_COMMERCIAL_GATE_NOT_READY"
            )


        if gate.get(
            "card_state"
        ) != "negative":

            raise RuntimeError(
                "GROQ_CARD_GATE_NOT_READY"
            )


        started = utc_now()


        run_id = hashlib.sha256(
            (
                "console.groq.com"
                + "|"
                + started
            ).encode(
                "utf-8"
            )
        ).hexdigest()[:24]


        with sync_playwright() as playwright:

            browser = None


            # Prefer installed Microsoft Edge.
            # If unavailable, try installed Chrome.
            errors = []


            for channel in (
                "msedge",
                "chrome",
            ):

                try:

                    browser = (
                        playwright.chromium.launch(
                            channel=channel,
                            headless=False,
                            args=[
                                "--disable-blink-features=AutomationControlled",
                            ],
                        )
                    )

                    browser_channel = channel

                    break

                except Exception as exc:

                    errors.append(
                        channel
                        + ": "
                        + str(exc)
                    )


            if browser is None:

                raise RuntimeError(
                    "NO_SUPPORTED_BROWSER|"
                    + " || ".join(
                        errors
                    )
                )


            context = browser.new_context(
                viewport={
                    "width":
                        1280,

                    "height":
                        900,
                },
                locale="pt-BR",
            )


            page = context.new_page()


            response = page.goto(
                SIGNUP_URL,
                wait_until="domcontentloaded",
                timeout=45000,
            )


            try:

                page.wait_for_load_state(
                    "networkidle",
                    timeout=12000,
                )

            except Exception:

                pass


            # Give the client-rendered application a brief
            # additional interval to populate its controls.
            page.wait_for_timeout(
                3500
            )


            final_url = clean(
                page.url
            )


            title = clean(
                page.title()
            )


            body_text = normalized(
                page.locator(
                    "body"
                ).inner_text(
                    timeout=5000
                )
            )


            controls = self._collect_controls(
                page
            )


            self.screenshot.parent.mkdir(
                parents=True,
                exist_ok=True,
            )


            page.screenshot(
                path=str(
                    self.screenshot
                ),
                full_page=True,
            )


            browser.close()


        combined = (
            body_text
            + " "
            + " ".join(
                (
                    control.get(
                        "text_value",
                        ""
                    )
                    + " "
                    + control.get(
                        "placeholder",
                        ""
                    )
                    + " "
                    + control.get(
                        "aria_label",
                        ""
                    )
                    + " "
                    + control.get(
                        "name_value",
                        ""
                    )
                )
                for control in controls
            )
        ).casefold()


        def contains_any(
            values,
        ) -> bool:

            return any(
                value in combined
                for value in values
            )


        email_detected = (
            contains_any(
                (
                    "email",
                    "e-mail",
                )
            )
            or any(
                control.get(
                    "input_type"
                ).casefold()
                == "email"
                for control in controls
            )
        )


        password_detected = (
            contains_any(
                (
                    "password",
                    "senha",
                )
            )
            or any(
                control.get(
                    "input_type"
                ).casefold()
                == "password"
                for control in controls
            )
        )


        google_detected = contains_any(
            (
                "continue with google",
                "sign up with google",
                "google",
            )
        )


        github_detected = contains_any(
            (
                "continue with github",
                "sign up with github",
                "github",
            )
        )


        sso_detected = contains_any(
            (
                "continue with sso",
                "enterprise sso",
                "single sign-on",
            )
        )


        phone_detected = contains_any(
            (
                "phone number",
                "phone verification",
                "mobile number",
                "sms verification",
            )
        )


        terms_detected = contains_any(
            (
                "services agreement",
                "terms of service",
                "privacy policy",
                "by continuing",
                "by signing up",
            )
        )


        captcha_detected = policy_dynamic_value('dyn_6f545498599306618f65ecb1', contains_any(
            (
                "captcha",
                "recaptcha",
                "hcaptcha",
                "turnstile",
                "verify you are human",
                "verify you're human",
            )
        ))


        checkbox_count = sum(
            1
            for control in controls
            if control.get(
                "input_type"
            ).casefold()
            == "checkbox"
        )


        input_count = sum(
            1
            for control in controls
            if control.get(
                "control_type"
            )
            == "input"
        )


        button_count = sum(
            1
            for control in controls
            if control.get(
                "control_type"
            )
            == "button"
        )


        link_count = sum(
            1
            for control in controls
            if control.get(
                "control_type"
            )
            == "link"
        )


        http_status = (
            response.status
            if response is not None
            else None
        )


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO signup_observer_runs(
                    run_id,
                    provider_domain,
                    signup_url,
                    final_url,
                    http_status,
                    page_title,
                    rendered,
                    input_count,
                    button_count,
                    link_count,
                    checkbox_count,
                    captcha_detected,
                    terms_detected,
                    email_detected,
                    password_detected,
                    google_detected,
                    github_detected,
                    sso_detected,
                    phone_detected,
                    external_account_created,
                    terms_accepted,
                    form_submitted,
                    observed_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )
                """,
                (
                    run_id,
                    "console.groq.com",
                    SIGNUP_URL,
                    final_url,
                    http_status,
                    title,
                    1,
                    input_count,
                    button_count,
                    link_count,
                    checkbox_count,
                    int(
                        captcha_detected
                    ),
                    int(
                        terms_detected
                    ),
                    int(
                        email_detected
                    ),
                    int(
                        password_detected
                    ),
                    int(
                        google_detected
                    ),
                    int(
                        github_detected
                    ),
                    int(
                        sso_detected
                    ),
                    int(
                        phone_detected
                    ),
                    0,
                    0,
                    0,
                    utc_now(),
                ),
            )


            for index, control in enumerate(
                controls
            ):

                control_id = hashlib.sha256(
                    (
                        run_id
                        + "|"
                        + str(index)
                        + "|"
                        + control.get(
                            "control_type",
                            ""
                        )
                        + "|"
                        + control.get(
                            "text_value",
                            ""
                        )
                        + "|"
                        + control.get(
                            "name_value",
                            ""
                        )
                    ).encode(
                        "utf-8"
                    )
                ).hexdigest()[:32]


                connection.execute(
                    """
                    INSERT INTO signup_observer_controls(
                        control_id,
                        run_id,
                        provider_domain,
                        control_type,
                        text_value,
                        input_type,
                        name_value,
                        placeholder,
                        href,
                        aria_label,
                        disabled,
                        observed_at
                    )
                    VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?,?
                    )
                    """,
                    (
                        control_id,
                        run_id,
                        "console.groq.com",
                        control.get(
                            "control_type",
                            ""
                        ),
                        clean(
                            control.get(
                                "text_value"
                            ),
                            1000,
                        ),
                        clean(
                            control.get(
                                "input_type"
                            ),
                            200,
                        ),
                        clean(
                            control.get(
                                "name_value"
                            ),
                            300,
                        ),
                        clean(
                            control.get(
                                "placeholder"
                            ),
                            500,
                        ),
                        clean(
                            control.get(
                                "href"
                            ),
                            2000,
                        ),
                        clean(
                            control.get(
                                "aria_label"
                            ),
                            500,
                        ),
                        int(
                            bool(
                                control.get(
                                    "disabled"
                                )
                            )
                        ),
                        utc_now(),
                    ),
                )


            connection.commit()

        finally:

            connection.close()


        # Read-only contract.
        #
        # No click()
        # No fill()
        # No press()
        # No check()
        # No submit()
        # No OAuth navigation
        # No terms acceptance

        return {
            "version":
                VERSION,

            "run_id":
                run_id,

            "provider":
                "Groq",

            "browser_channel":
                browser_channel,

            "signup_url":
                SIGNUP_URL,

            "final_url":
                final_url,

            "http_status":
                http_status,

            "page_title":
                title,

            "rendered":
                True,

            "body_text_sample":
                body_text[:5000],

            "counts": {
                "inputs":
                    input_count,

                "buttons":
                    button_count,

                "links":
                    link_count,

                "checkboxes":
                    checkbox_count,
            },

            "detected": {
                "email":
                    email_detected,

                "password":
                    password_detected,

                "google":
                    google_detected,

                "github":
                    github_detected,

                "sso":
                    sso_detected,

                "phone":
                    phone_detected,

                "captcha":
                    captcha_detected,

                "terms":
                    terms_detected,
            },

            "controls":
                controls,

            "screenshot":
                str(
                    self.screenshot
                ),

            "external_account_created":
                False,

            "terms_accepted":
                False,

            "form_submitted":
                False,

            "captcha_interacted":
                False,

            "credentials_entered":
                False,

            "payment_used":
                False,

            "observed_at":
                utc_now(),
        }


__all__ = [
    "InteractiveSignupObserver",
]
