from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object

import ipaddress
import json
import os
import platform
import shutil
import subprocess
import urllib.parse
import urllib.request
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .resource_access_manager_r30 import ResourceAccessManagerR30
from .resource_catalog_r30 import sanitize_mapping
from .resource_evidence_resolver import open_public_http_request

VERSION = "3.0"
USER_AGENT = "NovelFinder-ResourceIntelligence-R3.0"

CAPABILITY_QUERIES = {}

HF_PIPELINES = {
    "text_generation": "text-generation",
    "translation": "translation",
    "embeddings": "feature-extraction",
    "speech_to_text": "automatic-speech-recognition",
    "text_to_speech": "text-to-speech",
    "vision": "image-text-to-text",
    "image_generation": "text-to-image",
}


_MAX_JSON_RESPONSE_BYTES = 1_000_000


def _read_json_response(response: Any) -> Any:
    raw = response.read(_MAX_JSON_RESPONSE_BYTES + 1)
    if len(raw) > _MAX_JSON_RESPONSE_BYTES:
        raise ValueError("json_response_too_large")
    return json.loads(raw.decode("utf-8", errors="replace"))


def _json_get_loopback(url: str, headers: Dict[str, str], timeout: float) -> Any:
    """GET a literal loopback IP only; redirects are never followed."""
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
        port = parsed.port if parsed.port is not None else 80
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid_loopback_http_url") from exc
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise ValueError("loopback_ip_literal_required") from exc
    if (
        parsed.scheme.casefold() != "http"
        or not address.is_loopback
        or port < 1
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        raise ValueError("loopback_ip_literal_required")

    target = urllib.parse.urlunsplit(("", "", parsed.path or "/", parsed.query, ""))
    if any(character in target for character in "\r\n"):
        raise ValueError("invalid_loopback_http_target")

    connection = HTTPConnection(address.compressed, port, timeout=timeout)
    try:
        connection.request("GET", target, headers=headers)
        response = connection.getresponse()
        if 300 <= int(response.status) < 400:
            raise ValueError("loopback_redirect_blocked")
        if not 200 <= int(response.status) < 300:
            raise ValueError(f"loopback_http_status_{int(response.status)}")
        return _read_json_response(response)
    finally:
        connection.close()


def _json_get(
    url: str,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 2.0,
    *,
    allow_loopback: bool = False,
) -> Any:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    if allow_loopback:
        return _json_get_loopback(url, req_headers, timeout)
    # Public URLs go through the pinned anti-SSRF transport (HTTPS only,
    # validated/pinned address, no credential forwarding on redirects).
    req = urllib.request.Request(url, headers=req_headers)
    with open_public_http_request(
        req,
        timeout=max(1, int(timeout)),
        source_url=url,
        require_https=True,
    ) as resp:
        return _read_json_response(resp)


def _https_origin(url: str) -> Optional[tuple[str, str, int]]:
    try:
        parsed = urllib.parse.urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port if parsed.port is not None else 443
    except (TypeError, ValueError):
        return None
    if (
        parsed.scheme.casefold() != "https"
        or not hostname
        or port < 1
        or parsed.username
        or parsed.password
        or parsed.fragment
    ):
        return None
    return parsed.scheme.casefold(), hostname.casefold(), port


def _local_ram_gb() -> Optional[float]:
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(stat.ullTotalPhys / (1024 ** 3), 2)
        pages = os.sysconf("SC_PHYS_PAGES")
        page_size = os.sysconf("SC_PAGE_SIZE")
        return round((pages * page_size) / (1024 ** 3), 2)
    except Exception:
        return None


def _gpu_inventory() -> List[Dict[str, Any]]:
    gpus: List[Dict[str, Any]] = []
    nvidia = shutil.which("nvidia-smi")
    if nvidia:
        try:
            cmd = [nvidia, "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader,nounits"]
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=4, check=False).stdout
            for idx, line in enumerate(out.splitlines()):
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3:
                    gpus.append({"index": idx, "name": parts[0], "vram_mb": _to_float(parts[1]), "driver": parts[2], "vendor": "nvidia"})
        except Exception:
            pass
    if not gpus and os.name == "nt":
        try:
            ps = [
                "powershell", "-NoProfile", "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress",
            ]
            raw = subprocess.run(ps, capture_output=True, text=True, timeout=5, check=False).stdout.strip()
            if raw:
                data = json.loads(raw)
                if isinstance(data, dict):
                    data = [data]
                for idx, item in enumerate(data or []):
                    ram = policy_dynamic_value('dyn_7f550a6dddd59ec8a5832a18', item.get("AdapterRAM"))
                    gpus.append({
                        "index": idx,
                        "name": item.get("Name"),
                        "vram_mb": round(float(ram) / (1024 ** 2), 1) if ram else None,
                        "driver": item.get("DriverVersion"),
                        "vendor": "windows",
                    })
        except Exception:
            pass
    return gpus


def _to_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except Exception:
        return None


class ResourceLiveDiscoveryR30:
    def __init__(self, *, timeout: float = 0.5, max_remote_per_lane: int = 5) -> None:
        self.timeout = policy_dynamic_value('dyn_2d9797291d6e953a36c95773', max(0.5, min(float(timeout), 20.0)))
        self.max_remote_per_lane = max(1, min(int(max_remote_per_lane), 20))
        self.access = ResourceAccessManagerR30()

    def discover(self, *, allow_network: bool = False, capabilities: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        wanted = list(capabilities or CAPABILITY_QUERIES.keys())
        items: List[Dict[str, Any]] = []
        items.extend(self.discover_local_hardware())
        items.extend(self.discover_local_tools())
        items.extend(self.discover_local_model_servers())
        if allow_network:
            items.extend(self.discover_huggingface(wanted))
            items.extend(self.discover_github(wanted))
            items.extend(self.discover_manifest_providers())
        return self._dedupe(items)

    def discover_local_hardware(self) -> List[Dict[str, Any]]:
        cpu_count = os.cpu_count() or 1
        ram_gb = policy_dynamic_value('dyn_0a71e38c3e5647740787052c', _local_ram_gb())
        items: List[Dict[str, Any]] = [{
            "source": "local_hardware",
            "external_id": "cpu",
            "kind": "compute",
            "name": platform.processor() or platform.machine() or "Local CPU",
            "provider": "local",
            "status": "verified",
            "capabilities": ["cpu_compute", "local_compute"],
            "metadata": {"logical_cpus": cpu_count, "ram_gb": ram_gb, "os": platform.platform()},
            "verification_score": 1.0,
            "reliability": 0.95,
            "local": True,
            "installed": True,
            "ready": True,
        }]
        for gpu in _gpu_inventory():
            items.append({
                "source": "local_hardware",
                "external_id": f"gpu:{gpu.get('index', 0)}:{gpu.get('name')}",
                "kind": "compute",
                "name": str(gpu.get("name") or "Local GPU"),
                "provider": "local",
                "status": "verified",
                "capabilities": ["gpu_compute", "local_compute", "vision", "image_generation"],
                "metadata": gpu,
                "verification_score": 1.0,
                "reliability": 0.95,
                "local": True,
                "installed": True,
                "ready": True,
            })
        return items

    def discover_local_tools(self) -> List[Dict[str, Any]]:
        tools = {
            "ffmpeg": ["video_processing", "audio_processing"],
            "ollama": ["text_generation", "embeddings", "local_compute"],
            "git": ["source_retrieval"],
            "docker": ["isolated_runtime"],
        }
        items: List[Dict[str, Any]] = []
        for exe, caps in tools.items():
            path = shutil.which(exe)
            if not path:
                continue
            items.append({
                "source": "local_executable", "external_id": exe, "kind": "tool", "name": exe,
                "provider": "local", "status": "verified", "capabilities": caps,
                "metadata": {"path": path}, "verification_score": 1.0, "reliability": 0.9,
                "local": True, "installed": True, "ready": True,
            })
        return items

    def discover_local_model_servers(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        # Ollama local API
        try:
            data = _json_get(
                "http://127.0.0.1:11434/api/tags",
                timeout=min(self.timeout, 2.0),
                allow_loopback=True,
            )
            for model in data.get("models", []) if isinstance(data, dict) else []:
                name = model.get("name") or model.get("model")
                if not name:
                    continue
                items.append({
                    "source": "ollama_local", "external_id": str(name), "kind": "model", "name": str(name),
                    "provider": "ollama", "status": "verified", "capabilities": ["text_generation", "local_compute"],
                    "metadata": {"size": model.get("size"), "digest": model.get("digest")},
                    "verification_score": 1.0, "reliability": 0.9, "local": True, "installed": True, "ready": True,
                })
        except Exception:
            pass
        # LM Studio OpenAI-compatible local API
        try:
            data = _json_get(
                "http://127.0.0.1:1234/v1/models",
                timeout=min(self.timeout, 2.0),
                allow_loopback=True,
            )
            for model in data.get("data", []) if isinstance(data, dict) else []:
                mid = model.get("id")
                if not mid:
                    continue
                items.append({
                    "source": "lmstudio_local", "external_id": str(mid), "kind": "model", "name": str(mid),
                    "provider": "lmstudio", "status": "verified", "capabilities": ["text_generation", "local_compute"],
                    "metadata": {"object": model.get("object")}, "verification_score": 1.0,
                    "reliability": 0.9, "local": True, "installed": True, "ready": True,
                })
        except Exception:
            pass
        return items

    def discover_huggingface(self, capabilities: Iterable[str]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for capability in capabilities:
            pipeline = HF_PIPELINES.get(capability)
            if not pipeline:
                continue
            params = policy_dynamic_value('dyn_6f2730244d3f83e53cff278c', urllib.parse.urlencode({"pipeline_tag": pipeline, "sort": "likes", "direction": "-1", "limit": self.max_remote_per_lane}))
            url = "https://huggingface.co/api/models?" + params
            try:
                data = _json_get(url, timeout=self.timeout)
            except Exception:
                continue
            for model in data if isinstance(data, list) else []:
                mid = model.get("id") or model.get("modelId")
                if not mid:
                    continue
                tags = list(model.get("tags") or [])
                items.append({
                    "source": "huggingface", "external_id": str(mid), "kind": "model", "name": str(mid),
                    "provider": "huggingface", "status": "discovered", "capabilities": [capability],
                    "metadata": {
                        "pipeline_tag": model.get("pipeline_tag"), "likes": model.get("likes"),
                        "downloads": model.get("downloads"), "library_name": model.get("library_name"),
                        "tags": tags[:80], "official_url": f"https://huggingface.co/{mid}",
                    },
                    "verification_score": 0.75, "reliability": 0.65, "network_required": True,
                })
        return items

    def discover_github(self, capabilities: Iterable[str]) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        token = os.environ.get("GITHUB_TOKEN")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        for capability in capabilities:
            query = CAPABILITY_QUERIES.get(capability)
            if not query:
                continue
            params = policy_dynamic_value('dyn_5c197a3728c60a3df02a51ac', urllib.parse.urlencode({"q": query, "sort": "stars", "order": "desc", "per_page": self.max_remote_per_lane}))
            try:
                data = _json_get("https://api.github.com/search/repositories?" + params, headers=headers, timeout=self.timeout)
            except Exception:
                continue
            for repo in data.get("items", []) if isinstance(data, dict) else []:
                full_name = repo.get("full_name")
                if not full_name:
                    continue
                items.append({
                    "source": "github", "external_id": str(full_name), "kind": "repository", "name": str(full_name),
                    "provider": "github", "status": "discovered", "capabilities": [capability],
                    "metadata": {
                        "official_url": repo.get("html_url"), "description": repo.get("description"),
                        "stars": repo.get("stargazers_count"), "forks": repo.get("forks_count"),
                        "license": (repo.get("license") or {}).get("spdx_id"), "archived": repo.get("archived"),
                        "default_branch": repo.get("default_branch"),
                    },
                    "verification_score": 0.7, "reliability": 0.6, "network_required": True,
                })
        return items

    def discover_manifest_providers(self) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        for manifest in self.access.load_manifests():
            if manifest.get("enabled") is False:
                continue
            pid = str(manifest.get("id") or manifest.get("name") or "provider")
            access = self.access.provider_access(manifest)
            status = "verified" if access["credential"]["available"] else "needs_credential"
            items.append({
                "source": "provider_manifest", "external_id": pid, "kind": "api_provider", "name": str(manifest.get("name") or pid),
                "provider": pid, "status": status, "capabilities": list(manifest.get("capabilities") or []),
                "metadata": {
                    "base_url": manifest.get("base_url"), "list_models_url": manifest.get("list_models_url"),
                    "credential_env": access["credential"]["env"], "free_tier": manifest.get("free_tier"),
                },
                "verification_score": 0.65, "reliability": 0.6, "network_required": True,
                "ready": bool(access["credential"]["available"] and manifest.get("base_url")),
            })
            list_url = manifest.get("list_models_url")
            if list_url and access["credential"]["available"]:
                try:
                    safe_url = str(list_url)
                    origin = _https_origin(safe_url)
                    if origin is None or origin != _https_origin(str(manifest.get("base_url") or "")):
                        continue
                    data = _json_get(
                        safe_url,
                        headers=self.access.safe_headers(manifest),
                        timeout=self.timeout,
                    )
                    models = data.get("data", data.get("models", [])) if isinstance(data, dict) else data
                    for model in models if isinstance(models, list) else []:
                        mid = model.get("id") if isinstance(model, dict) else str(model)
                        if not mid:
                            continue
                        items.append({
                            "source": f"provider:{pid}", "external_id": str(mid), "kind": "remote_model", "name": str(mid),
                            "provider": pid, "status": "verified", "capabilities": list(manifest.get("capabilities") or ["text_generation"]),
                            "metadata": {"base_url": manifest.get("base_url"), "credential_env": access["credential"]["env"]},
                            "verification_score": 0.85, "reliability": 0.7, "network_required": True, "ready": True,
                        })
                except Exception:
                    pass
        return items

    @staticmethod
    def _dedupe(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
        merged: Dict[tuple, Dict[str, Any]] = {}
        for raw in items:
            item = sanitize_mapping(raw)
            key = (str(item.get("source")), str(item.get("external_id")), str(item.get("kind")))
            if key not in merged:
                merged[key] = item
                continue
            caps = set(merged[key].get("capabilities") or []) | set(item.get("capabilities") or [])
            merged[key]["capabilities"] = sorted(caps)
            merged[key]["verification_score"] = max(float(merged[key].get("verification_score", 0) or 0), float(item.get("verification_score", 0) or 0))
        return list(merged.values())
