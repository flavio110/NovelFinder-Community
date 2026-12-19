"""Multi-platform video source detection: identifies which site a URL
belongs to and does a metadata-only (no download) preflight check via
yt-dlp — the same downloader the main analysis pipeline uses."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

_KNOWN_PLATFORMS = {
    "youtube.com": "YouTube", "youtu.be": "YouTube", "m.youtube.com": "YouTube",
    "vimeo.com": "Vimeo",
    "tiktok.com": "TikTok",
    "twitter.com": "X (Twitter)", "x.com": "X (Twitter)",
    "facebook.com": "Facebook", "fb.watch": "Facebook",
    "instagram.com": "Instagram",
    "dailymotion.com": "Dailymotion",
    "twitch.tv": "Twitch",
    "bilibili.com": "Bilibili",
    "nicovideo.jp": "Niconico",
}


def _hostname(url: str) -> str:
    try:
        candidate = url if "//" in url else f"//{url}"
        host = urlparse(candidate).hostname or ""
    except Exception:
        host = ""
    return host.casefold().removeprefix("www.")


def detect_platform(url: str) -> dict[str, Any]:
    url = str(url or "").strip()
    if not url:
        return {"platform": "", "label": "", "supported": False}
    host = _hostname(url)
    label = _KNOWN_PLATFORMS.get(host)
    if label:
        return {"platform": label.casefold().replace(" ", "_"), "label": label, "supported": True}
    if host:
        return {"platform": "generic", "label": f"{host} (compatibilidade nao verificada)", "supported": None}
    return {"platform": "unknown", "label": "desconhecida", "supported": False}


def preflight_source(url: str) -> dict[str, Any]:
    url = str(url or "").strip()
    if not url:
        return {"ok": False, "error": "URL vazia."}
    detected = detect_platform(url)
    try:
        import yt_dlp
    except ImportError:
        return {"ok": False, "error": "yt-dlp não está instalado.", "label": detected.get("label")}
    options = {"quiet": True, "no_warnings": True, "skip_download": True, "noplaylist": True, "socket_timeout": 8, "js_runtimes": {"deno": {"path": None}, "node": {"path": None}}}
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=False)
    except Exception as exc:
        message = str(exc)
        requires_login = any(token in message.casefold() for token in ("login", "cookies", "sign in", "private video"))
        if any(token in message.casefold() for token in ("unsupported url", "no suitable extractor")):
            return {"ok": False, "error": "Fonte sem extrator compativel. Use um link direto de download autorizado ou importe o arquivo local.", "reason": "unsupported_source", "requires_login": False, "label": detected.get("label")}
        return {"ok": False, "error": message[:500], "requires_login": requires_login, "label": detected.get("label")}
    if not isinstance(info, dict) or not info:
        return {"ok":False,"error":"Metadados individuais indisponiveis.","reason":"invalid_metadata","label":detected.get("label")}
    if str(info.get("_type") or "").casefold() in {"playlist","multi_video"} or info.get("entries") is not None:
        return {"ok":False,"error":"Selecione um episodio individual.","reason":"multiple_videos","label":detected.get("label")}
    return {
        "ok": True,
        "label": detected.get("label"),
        "title": (info or {}).get("title"),
        "duration_seconds": (info or {}).get("duration"),
    }


def supported_sources() -> list[dict[str, Any]]:
    rows = [{"Plataforma": label, "Suporte": "Nativo (yt-dlp)"} for label in sorted(set(_KNOWN_PLATFORMS.values()))]
    rows.append({"Plataforma": "Outros sites compatíveis com yt-dlp", "Suporte": "Genérico"})
    return rows


_VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi"}
_CHAPTER_PATH_RE = re.compile(
    r"(?:chapter|capitulo|cap)[-_./]?\d+|/\d+/\d+\.html?$|_\d+\.html?$",
    re.I,
)
_NOVEL_PATH_RE = re.compile(
    r"/(?:book|novel|xiaoshuo|txt|livro|obra)/|/\d+/\d+/?$|/index\.html?$",
    re.I,
)


def _domain_in(host: str, domains: Any) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def classify_entry_url(url: str) -> dict[str, Any]:
    """Classify an entry URL by shape only; never fetches the page.

    Kinds: ``media`` (known video platform or direct video file),
    ``novel_index`` / ``novel_chapter`` (known reading domain or a clear
    novel URL pattern), ``generic_page`` (unknown page; a media extractor
    still has to prove itself) and ``invalid``.
    """
    raw = str(url or "").strip()
    base = {"kind": "invalid", "confidence": "alta", "label": "URL inválida",
            "host": "", "mirror": False, "official": False,
            "pipeline_allowed": False, "reason": "empty_or_invalid"}
    if not raw:
        return base
    try:
        parsed = urlparse(raw if "//" in raw else f"//{raw}")
        host = (parsed.hostname or "").casefold().removeprefix("www.")
        scheme = (parsed.scheme or "").casefold()
    except Exception:
        return base
    if not host or scheme not in {"http", "https"} or parsed.username or parsed.password:
        return base
    base["host"] = host
    path = parsed.path or "/"
    suffix = "." + path.rsplit(".", 1)[-1].casefold() if "." in path.rsplit("/", 1)[-1] else ""
    if host in _KNOWN_PLATFORMS or (scheme == "https" and suffix in _VIDEO_EXTENSIONS
                                    and not parsed.query and not parsed.fragment):
        label = _KNOWN_PLATFORMS.get(host, "arquivo de vídeo direto")
        return {**base, "kind": "media", "label": f"Vídeo — {label}",
                "pipeline_allowed": True, "reason": "known_media"}
    try:
        from novelfinder.services.reading_sources import (
            KNOWN_MIRROR_DOMAINS, KNOWN_OFFICIAL_DOMAINS)
        official = _domain_in(host, KNOWN_OFFICIAL_DOMAINS)
        mirror = _domain_in(host, KNOWN_MIRROR_DOMAINS)
    except Exception:
        official = mirror = False
    base["official"], base["mirror"] = official, mirror
    chapter = bool(_CHAPTER_PATH_RE.search(path))
    if official or mirror:
        kind = "novel_chapter" if chapter else "novel_index"
        origin = "fonte oficial" if official else "mirror conhecido (origem não oficial)"
        return {**base, "kind": kind,
                "label": ("Capítulo de novel" if chapter else "Índice de novel") + f" — {origin}",
                "reason": "known_reading_domain"}
    if chapter or _NOVEL_PATH_RE.search(path):
        kind = "novel_chapter" if chapter else "novel_index"
        return {**base, "kind": kind, "confidence": "media",
                "label": ("Capítulo de novel provável" if chapter else "Índice de novel provável")
                         + f" — {host}",
                "reason": "novel_url_pattern"}
    return {**base, "kind": "generic_page", "confidence": "media",
            "label": f"Página genérica — {host}", "reason": "unknown_page"}
