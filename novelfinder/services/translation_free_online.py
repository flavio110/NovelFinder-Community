"""Bounded, no-key online translation candidates for automatic repair.

Only individual rejected subtitle text is sent. These adapters never upload
files, credentials, titles, project identifiers, or surrounding transcript
context. Every returned string remains a candidate: callers must run NovelFinder
quality and semantic gates before accepting it.
"""
from __future__ import annotations

import html
import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from typing import Any

from novelfinder.services.translation_provider_cooldown import (
    classify_provider_exception,
    clear_provider_failure,
    get_provider_cooldown,
    remember_provider_failure,
)

_ENDPOINT = "https://api.mymemory.translated.net/get"
_LIBRETRANSLATE_ENDPOINTS = (
    "https://translate.cutie.dating/translate",
    "https://translate.fedilab.app/translate",
)
_MAX_TEXT_CHARS = 600
_AZURE_TRANSLATOR_ENDPOINT = "https://api.cognitive.microsofttranslator.com/translate"
_AZURE_TRANSLATOR_PROVIDER = "azure_translator"
_DEEPL_API_FREE_ENDPOINT = "https://api-free.deepl.com/v2/translate"
_DEEPL_API_FREE_PROVIDER = "deepl_api_free"


class _RejectProviderRedirects(urllib.request.HTTPRedirectHandler):
    """Refuse redirects so credentials/text never reach a second origin."""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: Any,
        code: int,
        msg: str,
        headers: Any,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


def _open_provider_request(request: urllib.request.Request, timeout: float) -> Any:
    opener = urllib.request.build_opener(_RejectProviderRedirects)
    return opener.open(request, timeout=timeout)


def _is_enabled(value: Any) -> bool:
    return str(value or "").strip().casefold() in {"1", "true", "yes", "on", "sim"}


def _azure_translator_f0_settings() -> tuple[str, str, bool]:
    """Read the optional F0 key and opt-in without exposing either in reports."""
    api_key = str(os.getenv("AZURE_TRANSLATOR_API_KEY") or "").strip()
    region = str(os.getenv("AZURE_TRANSLATOR_REGION") or "").strip()
    enabled_setting = os.getenv("AZURE_TRANSLATOR_FREE_ENABLED")
    enabled_value: Any = enabled_setting
    stored_key = ""
    try:
        from novelfinder.services.api_credentials import load_api_credentials, load_api_settings

        stored_credentials = load_api_credentials()
        stored_settings = load_api_settings()
        stored_key = str(stored_credentials.get("AZURE_TRANSLATOR_API_KEY") or "").strip()
        if "AZURE_TRANSLATOR_REGION" in stored_settings:
            region = str(stored_settings.get("AZURE_TRANSLATOR_REGION") or "").strip()
        if "AZURE_TRANSLATOR_FREE_ENABLED" in stored_settings:
            enabled_value = stored_settings.get("AZURE_TRANSLATOR_FREE_ENABLED")
    except Exception:
        stored_settings = {}
    return api_key or stored_key, region, _is_enabled(enabled_value)


def _azure_translator_f0_enabled() -> bool:
    """Only a registered, verified-F0 resource binding enables Azure.

    A legacy AZURE_TRANSLATOR_FREE_ENABLED boolean plus any key is not
    proof of the free tier: an S1 key would be billed. The binding is
    created by azure_free_tier.register_resource after checking the
    resource SKU through the Azure CLI, and authorize() re-verifies it
    before every dispatch.
    """
    try:
        from novelfinder.services import azure_free_tier

        return bool(azure_free_tier.is_service_enabled("translator"))
    except Exception:
        return False


def _deepl_api_free_settings() -> tuple[str, bool]:
    """Allow only explicitly enabled DeepL API Free keys, never Pro keys."""
    api_key = str(os.getenv("DEEPL_API_FREE_KEY") or "").strip()
    enabled_value: Any = os.getenv("DEEPL_API_FREE_ENABLED")
    stored_key = ""
    try:
        from novelfinder.services.api_credentials import load_api_credentials, load_api_settings

        stored_credentials = load_api_credentials()
        stored_settings = load_api_settings()
        stored_key = str(stored_credentials.get("DEEPL_API_FREE_KEY") or "").strip()
        if "DEEPL_API_FREE_ENABLED" in stored_settings:
            enabled_value = stored_settings.get("DEEPL_API_FREE_ENABLED")
    except Exception:
        pass
    key = api_key or stored_key
    if not key.casefold().endswith(":fx"):
        key = ""
    return key, _is_enabled(enabled_value)


def _deepl_language_code(value: str) -> str:
    code = _language_code(value)
    aliases = {"zh-CN": "ZH", "zh-TW": "ZH", "pt-BR": "PT-BR"}
    return aliases.get(code, code.upper())


def _microsoft_language_code(value: str) -> str:
    raw = str(value or "").strip().casefold().replace("_", "-")
    aliases = {
        "zh": "zh-Hans",
        "zh-cn": "zh-Hans",
        "zh-hans": "zh-Hans",
        "zh-tw": "zh-Hant",
        "zh-hant": "zh-Hant",
        "pt": "pt",
        "pt-br": "pt",
        "pt-pt": "pt-pt",
    }
    return aliases.get(raw, raw.split("-", 1)[0])


def _source_result_scope(scope: str, source: str) -> str:
    """Cache empty provider results by a hash, without persisting source text."""
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    return f"{scope}:source_sha256:{digest}"


def _language_code(value: str, *, text: str = "") -> str:
    raw = str(value or "").strip().casefold().replace("_", "-")
    aliases = {
        "pt": "pt-BR",
        "pt-br": "pt-BR",
        "en": "en",
        "en-us": "en",
        "zh": "zh-CN",
        "zh-cn": "zh-CN",
        "zh-hans": "zh-CN",
        "auto": "zh-CN" if re.search(r"[\u3400-\u9fff]", text) else "en",
    }
    return aliases.get(raw, raw.split("-", 1)[0])


def _libre_language_code(value: str, *, text: str = "") -> str:
    raw = str(value or "").strip().casefold().replace("_", "-")
    if raw == "auto":
        return "auto"
    code = _language_code(value, text=text)
    return {"pt-BR": "pt", "zh-CN": "zh"}.get(code, code)


def max_provider_attempts(provider: str) -> int:
    """Return the upper bound used by callers to enforce their network budget."""
    name = str(provider or "").strip().casefold()
    if name in {"mymemory", "mymemory_free_anonymous"}:
        return 1
    if name in {"libretranslate", "libretranslate_public_free"}:
        return len(_LIBRETRANSLATE_ENDPOINTS)
    if name in {"azure_translator", "microsoft_translator_free_f0"}:
        return 1 if _azure_translator_f0_enabled() else 0
    if name in {"deepl_api_free", "deepl_api_free_existing"}:
        api_key, enabled = _deepl_api_free_settings()
        return 1 if api_key and enabled else 0
    return 0


def allowed_repair_providers(
    *,
    allow_free_online_translation: bool = True,
    allow_azure_translator_f0: Any = False,
) -> tuple[tuple[str, str], ...]:
    """Resolve job-level online repair permissions without broadening F0 access.

    The general free-online switch admits the established provider sequence.
    Azure F0 may be admitted on its own only by an explicit boolean True;
    credentials and the local F0 opt-in are checked separately at dispatch.
    """
    if bool(allow_free_online_translation):
        return (
            ("mymemory_free_anonymous", "mymemory"),
            ("libretranslate_public_free", "libretranslate"),
            ("microsoft_translator_free_f0", "azure_translator"),
            ("deepl_api_free_existing", "deepl_api_free"),
        )
    if allow_azure_translator_f0 is True:
        return (("microsoft_translator_free_f0", "azure_translator"),)
    return ()


def _read_json_response(response: Any) -> Any:
    raw = response.read(65537)
    if len(raw) > 65536:
        raise ValueError("provider_response_too_large")
    return json.loads(raw.decode("utf-8"))


def _candidate_text(value: Any, source: str) -> str:
    candidate = html.unescape(str(value or "")).strip()
    candidate = re.sub(r"\s+", " ", candidate)
    if not candidate or candidate.casefold() == source.casefold():
        return ""
    return candidate


def translate_candidate_with_provider(
    text: str,
    *,
    provider: str,
    source_language: str,
    target_language: str,
    timeout: float = 8.0,
    max_http_attempts: int | None = None,
) -> tuple[str, str, int]:
    """Return (candidate, status, HTTP attempts) from a named free provider.

    MyMemory is tried by the existing compatibility wrapper. LibreTranslate
    uses only two no-key public mirrors listed by the LibreTranslate project;
    each endpoint is best-effort and may be unavailable or rate limited.
    Microsoft Translator F0 is optional and requires a separately saved F0 key
    plus an explicit local opt-in; it is never contacted without both. DeepL is
    limited to existing API Free keys ending in :fx and a separate opt-in; the
    adapter always uses api-free.deepl.com and never the Pro endpoint.
    """
    source = re.sub(r"\s+", " ", str(text or "")).strip()
    if not source:
        return "", "empty_source", 0
    if len(source) > _MAX_TEXT_CHARS:
        return "", "source_too_long", 0

    name = str(provider or "").strip().casefold()
    source_code = _language_code(source_language, text=source)
    target_code = _language_code(target_language)
    if not source_code or not target_code or source_code == target_code:
        return "", "unsupported_language_pair", 0
    request_timeout = max(1.0, min(15.0, float(timeout)))
    request_limit = None if max_http_attempts is None else max(0, int(max_http_attempts))
    if request_limit == 0:
        return "", "per_call_budget_reached", 0

    if name in {"azure_translator", "microsoft_translator_free_f0"}:
        if not _azure_translator_f0_enabled():
            return "", "provider_disabled_by_policy", 0
        provider_scope = f"verified_f0:{source_code}:{target_code}"
        cooldown = get_provider_cooldown(_AZURE_TRANSLATOR_PROVIDER, provider_scope)
        if cooldown:
            return "", f"provider_cooldown:{cooldown['status']}", 0
        try:
            from novelfinder.services import azure_free_clients

            translated = azure_free_clients.translate_text(
                source,
                source_language=source_language,
                target_language=target_language,
                timeout=request_timeout,
            )
        except Exception as exc:
            attempts = int(getattr(exc, "http_attempts", 0) or 0)
            code = getattr(exc, "code", None)
            if isinstance(code, str) and code and attempts == 0:
                # Guard refusal before any HTTP attempt (e.g. resource not
                # verified F0): not a provider failure, so no cooldown.
                return "", f"provider_blocked:{code}", 0
            failure_status = classify_provider_exception(exc)
            remember_provider_failure(_AZURE_TRANSLATOR_PROVIDER, provider_scope, failure_status)
            if isinstance(code, str) and code:
                return "", f"provider_error:{code}", attempts
            return "", f"provider_error:{type(exc).__name__}", attempts
        candidate = _candidate_text(translated, source)
        if candidate:
            clear_provider_failure(_AZURE_TRANSLATOR_PROVIDER, provider_scope)
            return candidate, "candidate", 1
        remember_provider_failure(
            _AZURE_TRANSLATOR_PROVIDER, provider_scope, "no_distinct_candidate",
            retry_after_seconds=24 * 60 * 60,
        )
        return "", "no_distinct_candidate", 1

    if name in {"deepl_api_free", "deepl_api_free_existing"}:
        api_key, enabled = _deepl_api_free_settings()
        if not enabled:
            return "", "provider_disabled_by_policy", 0
        if not api_key:
            return "", "provider_not_configured", 0
        provider_scope = f"{source_code}:{target_code}"
        cooldown = get_provider_cooldown(_DEEPL_API_FREE_PROVIDER, provider_scope)
        if cooldown:
            return "", f"provider_cooldown:{cooldown['status']}", 0
        source_scope = _source_result_scope(provider_scope, source)
        source_cooldown = get_provider_cooldown(_DEEPL_API_FREE_PROVIDER, source_scope)
        if source_cooldown:
            return "", f"provider_cooldown:{source_cooldown['status']}", 0
        request_body = json.dumps(
            {
                "text": [source],
                "source_lang": _deepl_language_code(source_language),
                "target_lang": _deepl_language_code(target_language),
            },
            ensure_ascii=False,
        ).encode("utf-8")
        request = urllib.request.Request(
            _DEEPL_API_FREE_ENDPOINT,
            data=request_body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "Authorization": f"DeepL-Auth-Key {api_key}",
                "User-Agent": "NovelFinder-free-translation-fallback",
            },
            method="POST",
        )
        try:
            with _open_provider_request(request, timeout=request_timeout) as response:
                payload = _read_json_response(response)
        except Exception as exc:
            failure_status = classify_provider_exception(exc)
            remember_provider_failure(_DEEPL_API_FREE_PROVIDER, provider_scope, failure_status)
            return "", f"provider_error:{type(exc).__name__}", 1
        translations = payload.get("translations") if isinstance(payload, dict) else None
        translated = (
            translations[0].get("text")
            if isinstance(translations, list) and translations and isinstance(translations[0], dict)
            else ""
        )
        candidate = _candidate_text(translated, source)
        if candidate:
            clear_provider_failure(_DEEPL_API_FREE_PROVIDER, provider_scope)
            clear_provider_failure(_DEEPL_API_FREE_PROVIDER, source_scope)
            return candidate, "candidate", 1
        remember_provider_failure(
            _DEEPL_API_FREE_PROVIDER, source_scope, "no_distinct_candidate",
            retry_after_seconds=24 * 60 * 60,
        )
        return "", "no_distinct_candidate", 1

    if name in {"mymemory", "mymemory_free_anonymous"}:
        provider_scope = f"{source_code}:{target_code}"
        cooldown = get_provider_cooldown("mymemory", provider_scope)
        if cooldown:
            return "", f"provider_cooldown:{cooldown['status']}", 0
        source_scope = _source_result_scope(provider_scope, source)
        source_cooldown = get_provider_cooldown("mymemory", source_scope)
        if source_cooldown:
            return "", f"provider_cooldown:{source_cooldown['status']}", 0
        query = urllib.parse.urlencode({"q": source, "langpair": f"{source_code}|{target_code}"})
        request = urllib.request.Request(
            f"{_ENDPOINT}?{query}",
            headers={"Accept": "application/json", "User-Agent": "NovelFinder-free-translation-fallback"},
            method="GET",
        )
        try:
            with _open_provider_request(request, timeout=request_timeout) as response:
                payload: Any = _read_json_response(response)
        except Exception as exc:
            failure_status = classify_provider_exception(exc)
            remember_provider_failure("mymemory", provider_scope, failure_status)
            return "", f"provider_error:{type(exc).__name__}", 1
        try:
            response_status = int(payload.get("responseStatus") or 0) if isinstance(payload, dict) else 0
        except (TypeError, ValueError):
            response_status = 0
        if isinstance(payload, dict) and bool(payload.get("quotaFinished")):
            remember_provider_failure("mymemory", provider_scope, "quota_exhausted")
            return "", "free_quota_exhausted", 1
        if response_status != 200:
            failure_status = f"http_{response_status}" if response_status >= 400 else "provider_rejected"
            remember_provider_failure("mymemory", provider_scope, failure_status)
            return "", "provider_rejected", 1
        response_data = payload.get("responseData")
        candidate = _candidate_text(
            response_data.get("translatedText") if isinstance(response_data, dict) else "",
            source,
        )
        clear_provider_failure("mymemory", provider_scope)
        if candidate:
            clear_provider_failure("mymemory", source_scope)
            return candidate, "candidate", 1
        remember_provider_failure(
            "mymemory", source_scope, "no_distinct_candidate",
            retry_after_seconds=24 * 60 * 60,
        )
        return "", "no_distinct_candidate", 1

    if name in {"libretranslate", "libretranslate_public_free"}:
        payload_body = json.dumps(
            {
                "q": source,
                "source": _libre_language_code(source_language, text=source),
                "target": _libre_language_code(target_language),
                "format": "text",
            },
            ensure_ascii=False,
        ).encode("utf-8")
        last_status = "provider_unavailable"
        attempts = 0
        for endpoint in _LIBRETRANSLATE_ENDPOINTS:
            if request_limit is not None and attempts >= request_limit:
                break
            endpoint_host = urllib.parse.urlsplit(endpoint).hostname or endpoint
            provider_scope = f"{endpoint_host}:{source_code}:{target_code}"
            cooldown = get_provider_cooldown("libretranslate", provider_scope)
            if cooldown:
                last_status = f"provider_cooldown:{cooldown['status']}"
                continue
            source_scope = _source_result_scope(provider_scope, source)
            source_cooldown = get_provider_cooldown("libretranslate", source_scope)
            if source_cooldown:
                last_status = f"provider_cooldown:{source_cooldown['status']}"
                continue
            attempts += 1
            request = urllib.request.Request(
                endpoint,
                data=payload_body,
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "User-Agent": "NovelFinder-free-translation-fallback",
                },
                method="POST",
            )
            try:
                with _open_provider_request(request, timeout=request_timeout) as response:
                    payload = _read_json_response(response)
            except Exception as exc:
                failure_status = classify_provider_exception(exc)
                remember_provider_failure("libretranslate", provider_scope, failure_status)
                last_status = f"provider_error:{type(exc).__name__}"
                continue
            if not isinstance(payload, dict):
                remember_provider_failure("libretranslate", provider_scope, "provider_rejected")
                last_status = "provider_rejected"
                continue
            candidate = _candidate_text(payload.get("translatedText"), source)
            if candidate:
                clear_provider_failure("libretranslate", provider_scope)
                clear_provider_failure("libretranslate", source_scope)
                return candidate, "candidate", attempts
            if payload.get("error"):
                remember_provider_failure("libretranslate", provider_scope, "provider_rejected")
                last_status = "provider_rejected"
            else:
                clear_provider_failure("libretranslate", provider_scope)
                remember_provider_failure(
                    "libretranslate", source_scope, "no_distinct_candidate",
                    retry_after_seconds=24 * 60 * 60,
                )
                last_status = "no_distinct_candidate"
        return "", last_status, attempts

    return "", "unsupported_provider", 0


def translate_candidate(
    text: str,
    *,
    source_language: str,
    target_language: str,
    timeout: float = 8.0,
) -> tuple[str, str]:
    """Backward-compatible anonymous, no-key MyMemory candidate."""
    candidate, status, _attempts = translate_candidate_with_provider(
        text,
        provider="mymemory",
        source_language=source_language,
        target_language=target_language,
        timeout=timeout,
    )
    return candidate, status
