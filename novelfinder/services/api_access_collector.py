from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import json
import re
import time

from novelfinder.services.chrome_bridge import (
    connect_playwright,
    start_bridge,
)


VERSION = "1.0"


def utc_now() -> str:
    return datetime.now(
        timezone.utc
    ).isoformat(
        timespec="seconds"
    )


@dataclass(frozen=True)
class ProviderDashboard:

    name: str
    credential_env: str
    dashboard_url: str
    allowed_hosts: tuple[str, ...]
    key_markers: tuple[str, ...]
    create_markers: tuple[str, ...]


PROVIDERS = (
    ProviderDashboard(
        name="Groq",
        credential_env="GROQ_API_KEY",
        dashboard_url="https://console.groq.com/keys",
        allowed_hosts=(
            "console.groq.com",
        ),
        key_markers=(
            "api key",
            "api keys",
            "key",
        ),
        create_markers=(
            "create api key",
            "create key",
            "new api key",
            "generate",
        ),
    ),

    ProviderDashboard(
        name="Cerebras",
        credential_env="CEREBRAS_API_KEY",
        dashboard_url="https://cloud.cerebras.ai/",
        allowed_hosts=(
            "cloud.cerebras.ai",
            "cerebras.ai",
        ),
        key_markers=(
            "api key",
            "api keys",
        ),
        create_markers=(
            "create",
            "generate",
            "new key",
        ),
    ),

    ProviderDashboard(
        name="OpenRouter",
        credential_env="OPENROUTER_API_KEY",
        dashboard_url="https://openrouter.ai/settings/keys",
        allowed_hosts=(
            "openrouter.ai",
        ),
        key_markers=(
            "api key",
            "keys",
        ),
        create_markers=(
            "create key",
            "create",
            "new key",
        ),
    ),

    ProviderDashboard(
        name="Hugging Face",
        credential_env="HF_TOKEN",
        dashboard_url="https://huggingface.co/settings/tokens",
        allowed_hosts=(
            "huggingface.co",
        ),
        key_markers=(
            "access token",
            "tokens",
        ),
        create_markers=(
            "create new token",
            "new token",
        ),
    ),

    ProviderDashboard(
        name="Runpod",
        credential_env="RUNPOD_API_KEY",
        dashboard_url="https://www.runpod.io/console/user/settings",
        allowed_hosts=(
            "runpod.io",
            "www.runpod.io",
        ),
        key_markers=(
            "api key",
            "api keys",
        ),
        create_markers=(
            "create api key",
            "new api key",
            "generate",
        ),
    ),

    ProviderDashboard(
        name="SiliconFlow",
        credential_env="SILICONFLOW_API_KEY",
        dashboard_url="https://cloud.siliconflow.cn/account/ak",
        allowed_hosts=(
            "cloud.siliconflow.cn",
            "siliconflow.cn",
            "siliconflow.com",
        ),
        key_markers=(
            "api key",
            "密钥",
            "ak",
        ),
        create_markers=(
            "create",
            "创建",
            "new",
        ),
    ),

    ProviderDashboard(
        name="Together AI",
        credential_env="TOGETHER_API_KEY",
        dashboard_url="https://api.together.ai/settings/api-keys",
        allowed_hosts=(
            "api.together.ai",
            "together.ai",
        ),
        key_markers=(
            "api key",
            "api keys",
        ),
        create_markers=(
            "create",
            "new api key",
        ),
    ),

    ProviderDashboard(
        name="Cloudflare",
        credential_env="CLOUDFLARE_API_TOKEN",
        dashboard_url="https://dash.cloudflare.com/profile/api-tokens",
        allowed_hosts=(
            "dash.cloudflare.com",
        ),
        key_markers=(
            "api tokens",
            "api token",
        ),
        create_markers=(
            "create token",
        ),
    ),

    ProviderDashboard(
        name="SimpleLogin",
        credential_env="SIMPLELOGIN_API_KEY",
        dashboard_url="https://app.simplelogin.io/dashboard/",
        allowed_hosts=(
            "app.simplelogin.io",
            "simplelogin.io",
        ),
        key_markers=(
            "api key",
            "api",
        ),
        create_markers=(
            "create",
            "generate",
        ),
    ),

    ProviderDashboard(
        name="Fastmail",
        credential_env="FASTMAIL_API_TOKEN",
        dashboard_url="https://www.fastmail.com/settings/security/devicekeys",
        allowed_hosts=(
            "fastmail.com",
            "www.fastmail.com",
        ),
        key_markers=(
            "api token",
            "app password",
            "device password",
        ),
        create_markers=(
            "new app password",
            "create",
            "generate",
        ),
    ),
)


def safe_text(value: Any) -> str:
    return str(
        value or ""
    ).strip()


class ApiAccessCollector:

    def __init__(
        self,
        root: str | Path,
    ) -> None:

        self.root = Path(
            root
        )

        self.report_dir = (
            self.root
            / "data"
            / "api_access_collector"
        )

        self.report_dir.mkdir(
            parents=True,
            exist_ok=True,
        )


    def _allowed_url(
        self,
        url: str,
        provider: ProviderDashboard,
    ) -> bool:

        try:
            from urllib.parse import urlparse

            parsed = urlparse(
                url
            )

            host = (
                parsed.hostname
                or ""
            ).casefold()

        except Exception:
            return False


        return any(
            (
                host == allowed
                or host.endswith(
                    "."
                    + allowed
                )
            )
            for allowed
            in provider.allowed_hosts
        )


    def _visible_elements(
        self,
        page,
    ) -> list[dict[str, Any]]:

        script = r"""
        () => {
            const out = [];

            const selectors = [
                "button",
                "a",
                "input",
                "[role='button']"
            ];

            for (const selector of selectors) {
                for (const el of document.querySelectorAll(selector)) {
                    const rect = el.getBoundingClientRect();

                    if (
                        rect.width <= 0 ||
                        rect.height <= 0
                    ) {
                        continue;
                    }

                    const style = window.getComputedStyle(el);

                    if (
                        style.visibility === "hidden" ||
                        style.display === "none"
                    ) {
                        continue;
                    }

                    out.push({
                        tag: el.tagName.toLowerCase(),
                        type: el.getAttribute("type") || "",
                        text: (
                            el.innerText ||
                            el.textContent ||
                            ""
                        ).trim().slice(0, 200),
                        href: el.getAttribute("href") || "",
                        name: el.getAttribute("name") || "",
                        id: el.id || "",
                        aria: el.getAttribute("aria-label") || "",
                        placeholder:
                            el.getAttribute("placeholder") || ""
                    });
                }
            }

            return out;
        }
        """

        try:
            result = page.evaluate(
                script
            )

        except Exception:
            return []


        if not isinstance(
            result,
            list,
        ):
            return []


        safe = []

        for item in result:

            if not isinstance(
                item,
                dict,
            ):
                continue


            # Never capture input values.
            item.pop(
                "value",
                None,
            )

            safe.append(
                item
            )


        return safe


    def _classify(
        self,
        provider: ProviderDashboard,
        elements: list[dict[str, Any]],
    ) -> dict[str, Any]:

        key_hits = []

        create_hits = []

        login_hits = []

        security_hits = []


        for item in elements:

            combined = " ".join(
                (
                    safe_text(
                        item.get("text")
                    ),
                    safe_text(
                        item.get("aria")
                    ),
                    safe_text(
                        item.get("placeholder")
                    ),
                    safe_text(
                        item.get("name")
                    ),
                    safe_text(
                        item.get("id")
                    ),
                )
            ).casefold()


            if any(
                marker.casefold()
                in combined
                for marker
                in provider.key_markers
            ):
                key_hits.append(
                    item
                )


            if any(
                marker.casefold()
                in combined
                for marker
                in provider.create_markers
            ):
                create_hits.append(
                    item
                )


            if any(
                marker
                in combined
                for marker
                in (
                    "sign in",
                    "log in",
                    "login",
                    "email",
                    "password",
                    "continue with google",
                    "continue with github",
                )
            ):
                login_hits.append(
                    item
                )


            if any(
                marker
                in combined
                for marker
                in (
                    "captcha",
                    "verification code",
                    "two-factor",
                    "2fa",
                    "security code",
                    "authenticator",
                )
            ):
                security_hits.append(
                    item
                )


        return {
            "api_area_detected":
                bool(
                    key_hits
                ),

            "create_control_detected":
                bool(
                    create_hits
                ),

            "login_surface_detected":
                bool(
                    login_hits
                ),

            "security_gate_detected":
                bool(
                    security_hits
                ),

            "key_marker_count":
                len(
                    key_hits
                ),

            "create_marker_count":
                len(
                    create_hits
                ),

            "login_marker_count":
                len(
                    login_hits
                ),

            "security_marker_count":
                len(
                    security_hits
                ),
        }


    def map_provider(
        self,
        provider: ProviderDashboard,
        *,
        wait_seconds: int = 25,
    ) -> dict[str, Any]:

        result = {
            "version":
                VERSION,

            "provider":
                provider.name,

            "credential_env":
                provider.credential_env,

            "dashboard_url":
                provider.dashboard_url,

            "started_at":
                utc_now(),

            "browser_visible":
                True,

            "automatic_login":
                False,

            "credential_value_captured":
                False,

            "secret_printed":
                False,

            "create_key_clicked":
                False,

            "captcha_bypass":
                False,

            "payment_action":
                False,

            "terms_acceptance":
                False,

            "status":
                "not_started",
        }


        try:
            from playwright.sync_api import (
                sync_playwright,
            )

        except Exception as exc:

            result[
                "status"
            ] = "playwright_missing"

            result[
                "error_type"
            ] = type(
                exc
            ).__name__

            return result


        bridge_state = start_bridge(
            self.root
        )

        result[
            "chrome_bridge_ready"
        ] = bool(
            bridge_state.get(
                "bridge_ready"
            )
        )

        result[
            "chrome_bridge_profile"
        ] = bridge_state.get(
            "profile"
        )

        if not result[
            "chrome_bridge_ready"
        ]:

            result[
                "status"
            ] = "chrome_bridge_not_ready"

            result[
                "bridge_state"
            ] = bridge_state.get(
                "state"
            )

            return result


        with sync_playwright() as p:

            browser = connect_playwright(
                p
            )

            contexts = browser.contexts

            if contexts:

                context = contexts[0]

            else:

                result[
                    "status"
                ] = "chrome_context_missing"

                return result


            pages = context.pages

            if pages:

                page = pages[0]

            else:

                page = context.new_page()


            try:
                page.goto(
                    provider.dashboard_url,
                    wait_until="domcontentloaded",
                    timeout=45000,
                )


                initial_url = page.url


                if not self._allowed_url(
                    initial_url,
                    provider,
                ):

                    result[
                        "status"
                    ] = "unexpected_domain"

                    result[
                        "current_url"
                    ] = initial_url

                    return result


                print()
                print(
                    "PROVIDER=",
                    provider.name,
                )

                print(
                    "BROWSER_OPEN=SIM"
                )

                print(
                    "LOGIN_AUTOMATION=NAO"
                )

                print(
                    "AGUARDE_LOGIN_MANUAL_SE_NECESSARIO=SIM"
                )


                deadline = (
                    time.time()
                    + max(
                        5,
                        int(
                            wait_seconds
                        ),
                    )
                )


                best = None


                while time.time() < deadline:

                    try:
                        elements = self._visible_elements(
                            page
                        )

                        classified = self._classify(
                            provider,
                            elements,
                        )

                    except Exception:
                        time.sleep(
                            1
                        )

                        continue


                    best = {
                        "current_url":
                            page.url,

                        "visible_element_count":
                            len(
                                elements
                            ),

                        **classified,
                    }


                    if (
                        classified[
                            "api_area_detected"
                        ]
                        or classified[
                            "create_control_detected"
                        ]
                    ):
                        break


                    time.sleep(
                        1
                    )


                if best is None:

                    result[
                        "status"
                    ] = "mapping_failed"

                else:

                    result.update(
                        best
                    )


                    if result.get(
                        "security_gate_detected"
                    ):

                        result[
                            "status"
                        ] = "human_security_gate"

                    elif result.get(
                        "login_surface_detected"
                    ) and not (
                        result.get(
                            "api_area_detected"
                        )
                        or result.get(
                            "create_control_detected"
                        )
                    ):

                        result[
                            "status"
                        ] = "login_required"

                    elif result.get(
                        "api_area_detected"
                    ):

                        result[
                            "status"
                        ] = "api_dashboard_detected"

                    else:

                        result[
                            "status"
                        ] = "dashboard_opened_needs_review"


            except Exception as exc:

                result[
                    "status"
                ] = "navigation_error"

                result[
                    "error_type"
                ] = type(
                    exc
                ).__name__


            finally:

                result[
                    "finished_at"
                ] = utc_now()

                pass  # Chrome Bridge permanece aberto


        return result


    def run_all(
        self,
        *,
        wait_seconds: int = 25,
    ) -> dict[str, Any]:

        report = {
            "version":
                VERSION,

            "started_at":
                utc_now(),

            "mode":
                "safe_mapping_only",

            "providers":
                [],

            "safety": {
                "automatic_login":
                    False,

                "credential_capture":
                    False,

                "key_creation":
                    False,

                "captcha_bypass":
                    False,

                "payment_action":
                    False,

                "terms_acceptance":
                    False,

                "secret_printing":
                    False,
            },
        }


        for provider in PROVIDERS:

            result = self.map_provider(
                provider,
                wait_seconds=wait_seconds,
            )

            report[
                "providers"
            ].append(
                result
            )


            print(
                "RESULT|"
                + provider.name
                + "|"
                + str(
                    result.get(
                        "status"
                    )
                )
                + "|API_AREA="
                + (
                    "SIM"
                    if result.get(
                        "api_area_detected"
                    )
                    else "NAO"
                )
                + "|CREATE_CONTROL="
                + (
                    "SIM"
                    if result.get(
                        "create_control_detected"
                    )
                    else "NAO"
                )
            )


        report[
            "finished_at"
        ] = utc_now()


        stamp = datetime.now().strftime(
            "%Y%m%d-%H%M%S"
        )


        report_path = (
            self.report_dir
            / (
                "api_access_map_"
                + stamp
                + ".json"
            )
        )


        report_path.write_text(
            json.dumps(
                report,
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )


        report[
            "report_path"
        ] = str(
            report_path
        )


        return report


__all__ = [
    "ApiAccessCollector",
    "ProviderDashboard",
    "PROVIDERS",
]
