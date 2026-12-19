from __future__ import annotations

from pathlib import Path
from typing import Any
import http.client
import json
import socket
import subprocess
import time
import urllib.request


VERSION = "1.0"

CDP_HOST = "127.0.0.1"
CDP_PORT = 9222


def find_chrome() -> Path | None:

    candidates = (
        Path(
            r"C:\Program Files\Google\Chrome\Application\chrome.exe"
        ),
        Path(
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
        ),
        Path.home()
        / "AppData"
        / "Local"
        / "Google"
        / "Chrome"
        / "Application"
        / "chrome.exe",
    )

    for candidate in candidates:

        if candidate.is_file():

            return candidate

    return None


def bridge_profile(
    root: str | Path,
) -> Path:

    path = (
        Path(root)
        / "data"
        / "api_access_collector"
        / "chrome_bridge_profile"
    )

    path.mkdir(
        parents=True,
        exist_ok=True,
    )

    return path


def port_open(
    host: str = CDP_HOST,
    port: int = CDP_PORT,
) -> bool:

    sock = socket.socket(
        socket.AF_INET,
        socket.SOCK_STREAM,
    )

    sock.settimeout(
        0.5
    )

    try:

        return (
            sock.connect_ex(
                (
                    host,
                    port,
                )
            )
            == 0
        )

    finally:

        sock.close()


def cdp_ready() -> bool:

    if not port_open():

        return False

    try:
        with http.client.HTTPConnection(CDP_HOST, CDP_PORT, timeout=2) as connection:
            connection.request("GET", "/json/version")
            response = connection.getresponse()
            if int(response.status) != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
        return bool(payload.get("webSocketDebuggerUrl"))
    except Exception:
        return False


def start_bridge(
    root: str | Path,
    *,
    initial_url: str = "https://www.google.com/",
    wait_seconds: int = 15,
) -> dict[str, Any]:

    root = Path(
        root
    )

    result = {
        "version":
            VERSION,

        "chrome_found":
            False,

        "bridge_started":
            False,

        "bridge_ready":
            False,

        "existing_bridge_reused":
            False,

        "profile":
            str(
                bridge_profile(
                    root
                )
            ),

        "cdp_endpoint":
            (
                "http://"
                + CDP_HOST
                + ":"
                + str(CDP_PORT)
            ),

        "existing_personal_profile_modified":
            False,

        "cookie_database_copied":
            False,

        "login_database_copied":
            False,

        "stealth":
            False,
    }


    if cdp_ready():

        result[
            "bridge_ready"
        ] = True

        result[
            "existing_bridge_reused"
        ] = True

        return result


    chrome = find_chrome()

    if chrome is None:

        result[
            "state"
        ] = "chrome_not_found"

        return result


    result[
        "chrome_found"
    ] = True


    profile = bridge_profile(
        root
    )


    command = [
        str(
            chrome
        ),

        (
            "--remote-debugging-address="
            + CDP_HOST
        ),

        (
            "--remote-debugging-port="
            + str(CDP_PORT)
        ),

        (
            "--user-data-dir="
            + str(profile)
        ),

        "--start-maximized",

        "--no-first-run",

        "--no-default-browser-check",

        initial_url,
    ]


    subprocess.Popen(
        command,
        cwd=str(root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


    result[
        "bridge_started"
    ] = True


    deadline = (
        time.time()
        + max(
            5,
            int(
                wait_seconds
            ),
        )
    )


    while time.time() < deadline:

        if cdp_ready():

            result[
                "bridge_ready"
            ] = True

            result[
                "state"
            ] = "ready"

            return result

        time.sleep(
            0.5
        )


    result[
        "state"
    ] = "startup_timeout"

    return result


def connect_playwright(
    playwright,
):

    endpoint = (
        "http://"
        + CDP_HOST
        + ":"
        + str(CDP_PORT)
    )

    return playwright.chromium.connect_over_cdp(
        endpoint
    )


__all__ = [
    "CDP_HOST",
    "CDP_PORT",
    "bridge_profile",
    "cdp_ready",
    "connect_playwright",
    "find_chrome",
    "start_bridge",
]
