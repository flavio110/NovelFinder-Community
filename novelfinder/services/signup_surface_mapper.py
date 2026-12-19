from __future__ import annotations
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


VERSION = "1.0-j3f5e20m-r1"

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


def normalize(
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


class SignupSurfaceMapper:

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
                CREATE TABLE IF NOT EXISTS signup_surface_runs(
                    run_id TEXT PRIMARY KEY,
                    provider_domain TEXT NOT NULL,
                    final_url TEXT NOT NULL,
                    page_title TEXT NOT NULL,
                    form_count INTEGER NOT NULL DEFAULT 0,
                    input_count INTEGER NOT NULL DEFAULT 0,
                    button_count INTEGER NOT NULL DEFAULT 0,
                    link_count INTEGER NOT NULL DEFAULT 0,
                    email_input_detected INTEGER NOT NULL DEFAULT 0,
                    submit_button_detected INTEGER NOT NULL DEFAULT 0,
                    terms_text_detected INTEGER NOT NULL DEFAULT 0,
                    created_account INTEGER NOT NULL DEFAULT 0,
                    submitted_form INTEGER NOT NULL DEFAULT 0,
                    accepted_terms INTEGER NOT NULL DEFAULT 0,
                    observed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS signup_surface_elements(
                    element_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    provider_domain TEXT NOT NULL,
                    tag_name TEXT NOT NULL,
                    role_value TEXT NOT NULL DEFAULT '',
                    type_value TEXT NOT NULL DEFAULT '',
                    name_value TEXT NOT NULL DEFAULT '',
                    id_value TEXT NOT NULL DEFAULT '',
                    text_value TEXT NOT NULL DEFAULT '',
                    placeholder TEXT NOT NULL DEFAULT '',
                    autocomplete TEXT NOT NULL DEFAULT '',
                    href TEXT NOT NULL DEFAULT '',
                    action_value TEXT NOT NULL DEFAULT '',
                    method_value TEXT NOT NULL DEFAULT '',
                    aria_label TEXT NOT NULL DEFAULT '',
                    required_value INTEGER NOT NULL DEFAULT 0,
                    disabled_value INTEGER NOT NULL DEFAULT 0,
                    observed_at TEXT NOT NULL
                );
                """
            )

            connection.commit()

        finally:

            connection.close()


    def _attr(
        self,
        locator,
        name: str,
    ) -> str:

        try:

            return clean(
                locator.get_attribute(
                    name,
                    timeout=800,
                )
            )

        except Exception:

            return ""


    def _boolean_property(
        self,
        locator,
        property_name: str,
    ) -> bool:

        try:

            return bool(
                locator.evaluate(
                    (
                        "(el) => Boolean(el."
                        + property_name
                        + ")"
                    )
                )
            )

        except Exception:

            return False


    def _element(
        self,
        locator,
        tag_name: str,
    ) -> dict[str, Any]:

        try:

            text_value = normalize(
                locator.inner_text(
                    timeout=800
                )
            )

        except Exception:

            text_value = ""


        return {
            "tag_name":
                tag_name,

            "role_value":
                self._attr(
                    locator,
                    "role",
                ),

            "type_value":
                self._attr(
                    locator,
                    "type",
                ),

            "name_value":
                self._attr(
                    locator,
                    "name",
                ),

            "id_value":
                self._attr(
                    locator,
                    "id",
                ),

            "text_value":
                text_value,

            "placeholder":
                self._attr(
                    locator,
                    "placeholder",
                ),

            "autocomplete":
                self._attr(
                    locator,
                    "autocomplete",
                ),

            "href":
                self._attr(
                    locator,
                    "href",
                ),

            "action_value":
                self._attr(
                    locator,
                    "action",
                ),

            "method_value":
                self._attr(
                    locator,
                    "method",
                ),

            "aria_label":
                self._attr(
                    locator,
                    "aria-label",
                ),

            "required_value":
                self._boolean_property(
                    locator,
                    "required",
                ),

            "disabled_value":
                self._boolean_property(
                    locator,
                    "disabled",
                ),
        }


    def run(
        self,
    ) -> dict[str, Any]:

        started = utc_now()


        run_id = hashlib.sha256(
            (
                "console.groq.com|"
                + started
            ).encode(
                "utf-8"
            )
        ).hexdigest()[:24]


        with sync_playwright() as playwright:

            browser = None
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


            page.wait_for_timeout(
                3500
            )


            final_url = clean(
                page.url
            )

            page_title = clean(
                page.title()
            )

            body_text = normalize(
                page.locator(
                    "body"
                ).inner_text(
                    timeout=5000
                )
            )


            elements = []


            for tag in (
                "form",
                "input",
                "button",
                "a",
                "label",
            ):

                locator = page.locator(
                    tag
                )


                try:

                    count = min(
                        locator.count(),
                        250,
                    )

                except Exception:

                    count = 0


                for index in range(
                    count
                ):

                    try:

                        item = self._element(
                            locator.nth(
                                index
                            ),
                            tag,
                        )

                        elements.append(
                            item
                        )

                    except Exception:

                        continue


            browser.close()


        input_elements = [
            item
            for item in elements
            if item[
                "tag_name"
            ] == "input"
        ]


        button_elements = [
            item
            for item in elements
            if item[
                "tag_name"
            ] == "button"
        ]


        link_elements = [
            item
            for item in elements
            if item[
                "tag_name"
            ] == "a"
        ]


        form_elements = [
            item
            for item in elements
            if item[
                "tag_name"
            ] == "form"
        ]


        email_inputs = [
            item
            for item in input_elements
            if (
                item[
                    "type_value"
                ].casefold()
                == "email"
                or
                "email"
                in (
                    item[
                        "name_value"
                    ]
                    + " "
                    + item[
                        "placeholder"
                    ]
                    + " "
                    + item[
                        "aria_label"
                    ]
                ).casefold()
            )
        ]


        submit_buttons = [
            item
            for item in button_elements
            if (
                item[
                    "type_value"
                ].casefold()
                == "submit"
                or
                any(
                    marker
                    in item[
                        "text_value"
                    ].casefold()
                    for marker in (
                        "continue",
                        "sign up",
                        "create account",
                        "next",
                    )
                )
            )
        ]


        body_lower = body_text.casefold()


        terms_detected = any(
            marker in body_lower
            for marker in (
                "services agreement",
                "privacy policy",
                "terms of service",
                "by continuing",
                "by signing up",
            )
        )


        connection = self._connect()

        try:

            connection.execute(
                """
                INSERT INTO signup_surface_runs(
                    run_id,
                    provider_domain,
                    final_url,
                    page_title,
                    form_count,
                    input_count,
                    button_count,
                    link_count,
                    email_input_detected,
                    submit_button_detected,
                    terms_text_detected,
                    created_account,
                    submitted_form,
                    accepted_terms,
                    observed_at
                )
                VALUES(
                    ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                )
                """,
                (
                    run_id,
                    "console.groq.com",
                    final_url,
                    page_title,
                    len(
                        form_elements
                    ),
                    len(
                        input_elements
                    ),
                    len(
                        button_elements
                    ),
                    len(
                        link_elements
                    ),
                    int(
                        bool(
                            email_inputs
                        )
                    ),
                    int(
                        bool(
                            submit_buttons
                        )
                    ),
                    int(
                        terms_detected
                    ),
                    0,
                    0,
                    0,
                    utc_now(),
                ),
            )


            for index, item in enumerate(
                elements
            ):

                element_id = hashlib.sha256(
                    (
                        run_id
                        + "|"
                        + str(index)
                        + "|"
                        + json.dumps(
                            item,
                            sort_keys=True,
                            ensure_ascii=False,
                        )
                    ).encode(
                        "utf-8"
                    )
                ).hexdigest()[:32]


                connection.execute(
                    """
                    INSERT INTO signup_surface_elements(
                        element_id,
                        run_id,
                        provider_domain,
                        tag_name,
                        role_value,
                        type_value,
                        name_value,
                        id_value,
                        text_value,
                        placeholder,
                        autocomplete,
                        href,
                        action_value,
                        method_value,
                        aria_label,
                        required_value,
                        disabled_value,
                        observed_at
                    )
                    VALUES(
                        ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?
                    )
                    """,
                    (
                        element_id,
                        run_id,
                        "console.groq.com",
                        item[
                            "tag_name"
                        ],
                        item[
                            "role_value"
                        ],
                        item[
                            "type_value"
                        ],
                        item[
                            "name_value"
                        ],
                        item[
                            "id_value"
                        ],
                        item[
                            "text_value"
                        ],
                        item[
                            "placeholder"
                        ],
                        item[
                            "autocomplete"
                        ],
                        item[
                            "href"
                        ],
                        item[
                            "action_value"
                        ],
                        item[
                            "method_value"
                        ],
                        item[
                            "aria_label"
                        ],
                        int(
                            item[
                                "required_value"
                            ]
                        ),
                        int(
                            item[
                                "disabled_value"
                            ]
                        ),
                        utc_now(),
                    ),
                )


            connection.commit()

        finally:

            connection.close()


        return {
            "version":
                VERSION,

            "provider":
                "Groq",

            "browser_channel":
                browser_channel,

            "http_status":
                (
                    response.status
                    if response is not None
                    else None
                ),

            "final_url":
                final_url,

            "page_title":
                page_title,

            "counts": {
                "forms":
                    len(
                        form_elements
                    ),

                "inputs":
                    len(
                        input_elements
                    ),

                "buttons":
                    len(
                        button_elements
                    ),

                "links":
                    len(
                        link_elements
                    ),
            },

            "email_inputs":
                email_inputs,

            "submit_candidates":
                submit_buttons,

            "forms":
                form_elements,

            "buttons":
                button_elements,

            "links":
                link_elements,

            "terms_detected":
                terms_detected,

            "form_submitted":
                False,

            "credentials_entered":
                False,

            "terms_accepted":
                False,

            "external_account_created":
                False,

            "oauth_started":
                False,

            "captcha_interacted":
                False,

            "payment_used":
                False,

            "observed_at":
                utc_now(),
        }


__all__ = [
    "SignupSurfaceMapper",
]
