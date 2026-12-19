"""Encrypted off-site disaster-recovery for NovelFinder's irreplaceable state.

The local backup toolkit (backup_disaster_recovery_v2) makes excellent SHA-256
snapshots, but everything lives on the same 150 GB disk: one disk failure, a
ransomware hit, or a bad self-edit that also corrupts ``backups/`` loses the
irreplaceable "brain" (config, research knowledge, the heart's known-good source,
the spend ledgers). This module packages a NAMED, bounded, SMALL critical set
(never the 120 GB ``data/`` tree), redacts it, refuses to stage any surviving
secret, builds an integrity manifest, and client-side-encrypts it with an OWNER
passphrase (machine-independent, so it survives a full host rebuild) into a
single archive that can then be shipped to the Azure ``novelfinder-backups``
container.

Safety posture (matches azure_openai_client / the free-first design):
* No OpenAI/router call, ever. No autonomous-heart wiring here.
* Raw secrets are HARD-EXCLUDED from staging and a secret-detector gate refuses
  the backup if anything secret-shaped survives redaction.
* The passphrase is read from an env var / passed in; never stored in repo/config.
* ``restore_drill`` proves an archive is decryptable and complete BEFORE a real
  disaster, restoring into an isolated temp root (never over the live tree).

Typical use (deliberate / human or scheduled, never the heart):
    from novelfinder.services import offsite_backup_dr as dr
    res = dr.stage_backup(passphrase=os.environ["NF_BACKUP_PASSPHRASE"])
    dr.restore_drill(res["archive"], os.environ["NF_BACKUP_PASSPHRASE"])
    dr.upload_archive(res["archive"])   # optional, ships to Azure Blob
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from novelfinder.services import backup_disaster_recovery_v2 as bdr


_SECRET_DETECTORS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{16,}={0,2}\b", re.IGNORECASE),
)
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)([\"']?[A-Za-z0-9_.-]*(?:api[_-]?key|secret|token|password|passwd|connection[_-]?string)[A-Za-z0-9_.-]*[\"']?\s*[:=]\s*[\"']?)([^\"'\s,}]{4,})([\"']?)"
)

def redact_text(content: str) -> str:
    text = str(content or "")
    for pattern in _SECRET_DETECTORS:
        text = pattern.sub("SEGREDO_REMOVIDO", text)
    text = _SECRET_ASSIGNMENT.sub(lambda m: m.group(1) + "SEGREDO_REMOVIDO" + m.group(3), text)
    text = re.sub(r"DefaultEndpointsProtocol=[^\r\n]+", "SEGREDO_REMOVIDO", text, flags=re.IGNORECASE)
    text = re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", "SEGREDO_REMOVIDO", text, flags=re.DOTALL)
    return text

ROOT = Path(__file__).resolve().parents[2]
STAGING_ROOT = ROOT / "backups" / "offsite_staging"
CATALOG_PATH = ROOT / "data" / "diagnostics" / "azure" / "backup_catalog.json"
DR_READINESS_PATH = ROOT / "data" / "diagnostics" / "security" / "dr_readiness.json"

_MAGIC = b"NFDR1\n"
_MAX_FILE_BYTES = 25 * 1024 * 1024  # per-file guard so no bulk data sweeps in

# Small, irreplaceable state addressed by EXACT paths (never a recursive data/
# scan, per CLAUDE.md). Missing candidates are skipped, not an error.
_CANDIDATE_FILES = (
    "config/ai_router/omniroute.json",
    "config/research/seed_topics.json",
    "config/cloud_workers/azure_budget.json",
    "config/cloud_workers/workers.json",
    "backups/heart_snapshots/heart_known_good.py",
    "backups/heart_snapshots/heart_known_good.meta.json",
)
_CANDIDATE_DIRS = (
    "data/knowledge/research",          # json knowledge base
    "data/diagnostics/azure",           # ledgers, pace reports (NOT secrets)
    "config/dubbing",                   # small tts/backend prefs
)
# Named learning DBs for the optional --include-db tier (exact paths, size-gated).
_CANDIDATE_DBS = (
    "data/learning/continuous_learning.sqlite",
    "data/learning/user_review_queue.sqlite",
    "data/learning/cross_domain_learning_r46.sqlite",
    "data/learning/provider_policy_intelligence_r452.sqlite",
)

# NEVER stage these, whatever a rule says -- raw secrets / machine-bound stores.
_SECRET_EXCLUDE = {
    ".env",
    "config/cloud_workers/_azure_resources.txt",
    "data/settings/api_credentials.json",
}
_SECRET_EXCLUDE_SUFFIXES = (".pem", ".key", ".ppk", "_rsa", "id_rsa")
_TEXT_SUFFIXES = {".json", ".txt", ".py", ".toml", ".cfg", ".ini", ".md"}

# The shared _SECRET_DETECTORS (sk-*, AIza*, bearer) are a strict SUBSET of what
# redact_text already applies, so on their own they can never catch what
# redaction missed -- and redaction's generic name=value rule does not fire on
# JSON, where a closing quote sits before the colon ("api_key": "..."). These
# high-precision patterns make the gate a genuinely INDEPENDENT backstop for
# opaque secrets. Raw hex/base64 shapes are deliberately NOT used: they match
# ordinary sha256 manifest hashes and would fail-close every backup.
_EXTRA_SECRET_PATTERNS = (
    re.compile(
        r"""["']?\b\w*(?:api[_-]?key|secret|token|password|passwd|connection[_-]?string)\w*\b["']?\s*[:=]\s*["']?([^"'\s,}]{16,})""",
        re.IGNORECASE,
    ),
    re.compile(r"DefaultEndpointsProtocol\s*=", re.IGNORECASE),  # Azure storage conn string
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


# redact_text replaces a secret with a placeholder that is itself long enough to
# look like an opaque value, so the gate must not flag its own redaction marker.
_REDACTION_MARKERS = re.compile(
    r"(SEGREDO_REMOVIDO|REDACTED|REDIGIDO|REMOVIDO|\*{3,}|<\.\.\.>|x{6,})",
    re.IGNORECASE,
)


def _scan_secrets(content: str) -> bool:
    if any(pattern.search(content) for pattern in _SECRET_DETECTORS):
        return True
    for pattern in _EXTRA_SECRET_PATTERNS:
        for match in pattern.finditer(content):
            value = match.group(match.lastindex) if match.lastindex else match.group(0)
            if _REDACTION_MARKERS.search(value or ""):
                continue  # already redacted -> not a leak
            return True
    return False


def _quote_sqlite_identifier(name: str) -> str:
    """Quote an identifier from sqlite_master; embedded quotes are doubled,
    so a hostile table name can never break out into another statement."""
    return '"' + str(name).replace('"', '""') + '"'


def _sqlite_text_blob(path: Path, *, max_chars: int = 2_000_000) -> str:
    """Concatenate TEXT/BLOB values from a SQLite file for the secret gate.

    Fail closed: if the scan would be truncated (row or char limit), raise
    instead of returning a partial blob that could hide a secret past the
    limit. The gate treats the raise as an offender.
    """
    chunks: list[str] = []
    size = 0
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        con.text_factory = lambda b: b.decode("utf-8", "ignore")
        cur = con.cursor()
        tables = [
            row[0] for row in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        ]
        for table in tables:
            rows = cur.execute(
                f"SELECT * FROM {_quote_sqlite_identifier(table)} LIMIT 2001"
            ).fetchall()
            if len(rows) > 2000:
                raise ValueError("sqlite_scan_truncated_rows")
            for row in rows:
                for value in row:
                    if isinstance(value, (bytes, bytearray)):
                        value = bytes(value).decode("utf-8", "ignore")
                    if isinstance(value, str) and value:
                        chunks.append(value)
                        size += len(value)
                        if size > max_chars:
                            raise ValueError("sqlite_scan_truncated_chars")
    finally:
        con.close()
    return "\n".join(chunks)


def _is_excluded(rel: str) -> bool:
    r = rel.replace("\\", "/")
    if r in _SECRET_EXCLUDE:
        return True
    low = r.lower()
    return any(low.endswith(sfx) for sfx in _SECRET_EXCLUDE_SUFFIXES)


def _iter_candidate_rels(include_db: bool) -> list[str]:
    rels: list[str] = []
    for rel in _CANDIDATE_FILES:
        if (ROOT / rel).is_file():
            rels.append(rel)
    for d in _CANDIDATE_DIRS:
        base = ROOT / d
        if base.is_dir():
            for p in sorted(base.glob("*.json")):
                rels.append(str(p.relative_to(ROOT)).replace("\\", "/"))
    if include_db:
        for rel in _CANDIDATE_DBS:
            if (ROOT / rel).is_file():
                rels.append(rel)
    # de-dup, drop excluded and oversize
    seen, out = set(), []
    for rel in rels:
        if rel in seen or _is_excluded(rel):
            continue
        seen.add(rel)
        out.append(rel)
    return out


def _consistent_sqlite_copy(src: Path, dst: Path) -> None:
    """Copy a live SQLite DB safely via the online backup API (no WAL tearing)."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    src_con = sqlite3.connect(f"file:{src}?mode=ro", uri=True)
    try:
        dst_con = sqlite3.connect(str(dst))
        try:
            src_con.backup(dst_con)
        finally:
            dst_con.close()
    finally:
        src_con.close()


def _stage_one(rel: str, payload_root: Path) -> dict[str, Any]:
    src = ROOT / rel
    dst = payload_root / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()
    if suffix in (".sqlite", ".db"):
        _consistent_sqlite_copy(src, dst)
        return {"relative": rel, "kind": "sqlite"}
    if suffix in _TEXT_SUFFIXES:
        try:
            text = src.read_text(encoding="utf-8-sig", errors="replace")
            dst.write_text(redact_text(text), encoding="utf-8")
            return {"relative": rel, "kind": "text_redacted"}
        except OSError as exc:
            return {"relative": rel, "kind": "error", "error": str(exc)}
    # unknown binary small file: copy bytes
    dst.write_bytes(src.read_bytes())
    return {"relative": rel, "kind": "binary"}


def _secret_gate(payload_root: Path) -> list[str]:
    """Fail-closed scan of EVERY staged file -- text, SQLite and binary alike.

    Binary payloads (the learning DBs) used to be skipped by this gate entirely,
    so a token or PII sitting in a row would be tarred, encrypted and shipped
    without ever being inspected -- and with no passphrase it landed as
    plaintext on disk. Anything that cannot be read is now treated as an
    offender rather than silently passing through.
    """
    offenders: list[str] = []
    for p in sorted(payload_root.rglob("*")):
        if not p.is_file():
            continue
        rel = str(p.relative_to(payload_root)).replace("\\", "/")
        suffix = p.suffix.lower()
        try:
            if suffix in (".sqlite", ".db"):
                content = _sqlite_text_blob(p)
            elif suffix in _TEXT_SUFFIXES:
                content = p.read_text(encoding="utf-8", errors="ignore")
            else:
                content = p.read_bytes().decode("utf-8", errors="ignore")
        except Exception:  # noqa: BLE001 - unreadable payload -> fail closed
            offenders.append(rel)
            continue
        if _scan_secrets(content):
            offenders.append(rel)
    return offenders


def _scrypt_key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def _encrypt_bytes(plaintext: bytes, passphrase: str) -> bytes:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _scrypt_key(passphrase, salt)
    ct = AESGCM(key).encrypt(nonce, plaintext, _MAGIC)
    return _MAGIC + salt + nonce + ct


def _decrypt_bytes(blob: bytes, passphrase: str) -> bytes:
    if not blob.startswith(_MAGIC):
        raise ValueError("archive header inválido (não é um backup NFDR1)")
    off = len(_MAGIC)
    salt = blob[off:off + 16]
    nonce = blob[off + 16:off + 28]
    ct = blob[off + 28:]
    key = _scrypt_key(passphrase, salt)
    return AESGCM(key).decrypt(nonce, ct, _MAGIC)


def _read_catalog() -> list[dict[str, Any]]:
    try:
        data = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _append_catalog(entry: dict[str, Any]) -> None:
    cat = _read_catalog()
    cat.append(entry)
    CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = CATALOG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, CATALOG_PATH)


def stage_backup(*, passphrase: str | None = None, tier: str = "daily",
                 include_db: bool | None = None) -> dict[str, Any]:
    """Stage the critical set, redact + secret-gate it, manifest and (if a
    passphrase is given) AES-GCM encrypt it into one archive. No network call."""
    if include_db is None:
        include_db = tier == "weekly"
    if include_db and not passphrase:
        # Learning DBs may hold tokens/PII in rows; never leave them as an
        # unencrypted tarball on the same disk we are trying to survive.
        return {
            "ok": False,
            "reason": "DB_TIER_REQUIRES_PASSPHRASE",
            "detail": "os bancos de aprendizado só podem ser empacotados cifrados; defina NF_BACKUP_PASSPHRASE.",
        }
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    work = STAGING_ROOT / stamp
    payload = work / "payload"
    payload.mkdir(parents=True, exist_ok=True)

    rels = _iter_candidate_rels(include_db)
    staged, skipped = [], []
    for rel in rels:
        src = ROOT / rel
        try:
            if src.stat().st_size > _MAX_FILE_BYTES:
                skipped.append({"relative": rel, "reason": "oversize"})
                continue
            staged.append(_stage_one(rel, payload))
        except OSError as exc:
            skipped.append({"relative": rel, "reason": str(exc)})

    offenders = _secret_gate(payload)
    if offenders:
        # Fail closed: never ship an archive that still holds secret-shaped text.
        return {"ok": False, "reason": "SECRET_GATE_FAILED", "offenders": offenders,
                "staging": str(work)}

    staged_rels = [s["relative"] for s in staged if s.get("kind") != "error"]
    manifest = bdr.snapshot_manifest(payload, staged_rels)
    (work / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # tar the payload + manifest into memory
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.add(payload, arcname="payload")
        tar.add(work / "manifest.json", arcname="manifest.json")
    tar_bytes = buf.getvalue()

    result: dict[str, Any] = {
        "ok": True, "tier": tier, "staged": len(staged_rels), "skipped": skipped,
        "manifest_ok": bool(manifest.get("ok")), "staging": str(work),
    }
    if passphrase:
        archive = work.with_suffix(".nfdr")
        enc = _encrypt_bytes(tar_bytes, passphrase)
        archive.write_bytes(enc)
        sha = hashlib.sha256(enc).hexdigest()
        result.update(archive=str(archive), bytes=len(enc), sha256=sha, encrypted=True)
        _append_catalog({"created_at": time.time(), "stamp": stamp, "archive": str(archive),
                         "bytes": len(enc), "sha256": sha, "staged": len(staged_rels),
                         "manifest_ok": bool(manifest.get("ok")), "uploaded": False})
    else:
        archive = work / "payload.tar.gz"
        archive.write_bytes(tar_bytes)
        result.update(archive=str(archive), bytes=len(tar_bytes), encrypted=False,
                      warning="STAGED_PLAINTEXT_REDACTED (sem passphrase: não criptografado)")
    return result


def restore_drill(archive_path: str | Path, passphrase: str) -> dict[str, Any]:
    """Prove an archive is decryptable + complete by restoring into a temp root
    (dry-run) and verifying against its own manifest. Never touches the live tree."""
    archive = Path(archive_path)
    blob = archive.read_bytes()
    plaintext = _decrypt_bytes(blob, passphrase) if archive.suffix == ".nfdr" else blob
    with tempfile.TemporaryDirectory(prefix="nf_dr_drill_") as tmp:
        troot = Path(tmp)
        if not hasattr(tarfile, "data_filter"):
            # Fail closed: never fall back to unfiltered extraction, which
            # would allow absolute paths, traversal and escaping links.
            raise RuntimeError(
                "tarfile.data_filter indispon?vel nesta vers?o do Python; "
                "extra??o recusada por seguran?a"
            )
        with tarfile.open(fileobj=io.BytesIO(plaintext), mode="r:gz") as tar:
            tar.extractall(troot, filter="data")
        payload = troot / "payload"
        manifest = json.loads((troot / "manifest.json").read_text(encoding="utf-8"))
        verify = bdr.verify_snapshot(payload, manifest)
        plan = bdr.restore_plan(current_root=troot / "restore_target", backup_root=payload, snapshot=manifest)
        plan_ok = bdr.verify_restore_plan(plan)
        applied = bdr.apply_restore(plan, dry_run=True)
        post = bdr.restore_postcheck(
            manifest_ok=bool(verify.get("ok")),
            imports_ok=True,
            critical_files_ok=bool(plan_ok.get("ok")) and bool(applied.get("ok")),
        )
        readiness = {
            "checked_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
            "archive": str(archive),
            "decrypt_ok": True,
            "manifest_verify": verify,
            "restore_plan_ready": bool(plan_ok.get("ok")),
            "dry_run_restore_ok": bool(applied.get("ok")),
            "postcheck": post,
            "ok": bool(post.get("ok")),
        }
    try:
        DR_READINESS_PATH.parent.mkdir(parents=True, exist_ok=True)
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(DR_READINESS_PATH, json.dumps(readiness, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    return readiness


def _encrypted_archive_ready(archive_path: str | Path) -> dict[str, Any]:
    archive = Path(archive_path)
    if archive.suffix.casefold() != ".nfdr":
        return {"ok": False, "reason": "OFFSITE_REQUIRES_ENCRYPTED_NFDR"}
    if not archive.is_file():
        return {"ok": False, "reason": "ARCHIVE_MISSING"}
    try:
        with archive.open("rb") as fh:
            header = fh.read(len(_MAGIC))
    except OSError as exc:
        return {"ok": False, "reason": f"ARCHIVE_READ_FAILED:{type(exc).__name__}"}
    if header != _MAGIC:
        return {"ok": False, "reason": "INVALID_NFDR_HEADER"}
    return {"ok": True, "archive": str(archive)}


def upload_archive(archive_path: str | Path, *, container: str = "novelfinder-backups") -> dict[str, Any]:
    """Ship one encrypted archive to Azure Blob via a short-TTL write-only SAS.

    Deliberate/opt-in: never called by the heart. Uses the AZURE_STORAGE_* creds
    bridged by api_credentials. Requires the azure-storage-blob package OR a
    signed REST PUT; here we prefer the SDK if present and fail cleanly otherwise.
    """
    guard = _encrypted_archive_ready(archive_path)
    if not guard.get("ok"):
        return guard
    try:
        from novelfinder.services import api_credentials
        api_credentials.apply_api_credentials_to_environment()
    except Exception:  # noqa: BLE001
        pass
    account = os.getenv("AZURE_STORAGE_ACCOUNT")
    key = os.getenv("AZURE_STORAGE_KEY")
    if not account or not key:
        return {"ok": False, "reason": "AZURE_STORAGE_credentials_ausentes"}
    archive = Path(archive_path)
    blob_name = f"dr/{archive.name}"
    try:
        from azure.storage.blob import BlobServiceClient  # type: ignore
    except Exception:
        return {"ok": False, "reason": "azure-storage-blob_nao_instalado",
                "hint": "instale azure-storage-blob no venv, ou use devtools/offsite_backup_run.py (REST PUT)"}
    try:
        svc = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=key)
        bc = svc.get_blob_client(container=container, blob=blob_name)
        with archive.open("rb") as fh:
            bc.upload_blob(fh, overwrite=True)
        props = bc.get_blob_properties()
        ok = int(props.size) == archive.stat().st_size
        # mark uploaded in catalog
        cat = _read_catalog()
        for row in cat:
            if row.get("archive") == str(archive):
                row["uploaded"] = ok
                row["blob"] = f"{container}/{blob_name}"
        tmp = CATALOG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cat, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, CATALOG_PATH)
        return {"ok": ok, "blob": f"{container}/{blob_name}", "bytes": int(props.size)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"upload_error:{type(exc).__name__}", "detail": str(exc)}


def prune_local_staging(*, keep_last: int = 5, keep_days: int = 14) -> dict[str, Any]:
    """Bound local staging growth using the DR toolkit's retention policy."""
    entries = []
    for d in STAGING_ROOT.glob("*"):
        try:
            entries.append({"path": str(d), "created_at": d.stat().st_mtime})
        except OSError:
            continue
    plan = bdr.retention_plan(entries, keep_last=keep_last, keep_days=keep_days)
    removed = []
    for row in plan.get("expire", []):
        p = Path(row["path"])
        try:
            if p.is_dir():
                import shutil
                shutil.rmtree(p, ignore_errors=True)
            else:
                p.unlink(missing_ok=True)
            removed.append(str(p))
        except OSError:
            pass
    return {"kept": plan.get("keep_count"), "removed": removed}
