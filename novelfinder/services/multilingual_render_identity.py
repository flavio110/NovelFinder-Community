"""Hash-bound evidence for versioned multilingual mux files.

A versioned output never means that the canonical MP4/MKV was replaced.
Re-use requires all original input files and output bytes to match.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
from typing import Any
from novelfinder.services.safe_io import atomic_write_json

VERSION = "novelfinder_multilingual_versioned_master_identity_v1"

def _digest(path: Path) -> dict[str, Any]:
    if not path.is_file() or path.is_symlink() or path.stat().st_size <= 0:
        raise ValueError("MASTER_INPUT_OR_OUTPUT_MISSING")
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda:stream.read(1024 * 1024), b""):
            sha.update(block)
    return {"sha256":sha.hexdigest(),"size":path.stat().st_size}

def _inputs(command: list[str]) -> list[Path]:
    return [Path(command[i+1]).resolve() for i,entry in enumerate(command[:-1]) if entry == "-i"]

def identity_path(path: Path) -> Path:
    return path.with_name(path.name + ".identity.json")

def write_versioned_master_identity(*, output_path: Path, canonical_path: Path, command: list[str]) -> Path:
    out=Path(output_path).resolve()
    canonical=Path(canonical_path).resolve()
    if out == canonical or out.parent != canonical.parent:
        raise ValueError("MASTER_INVALID_VERSION_DESTINATION")
    inputs=_inputs(command)
    if not inputs:
        raise ValueError("MASTER_NO_INPUTS")
    data={"protocol":VERSION,"output":str(out),"canonical":str(canonical),
          "output_hash":_digest(out),
          "inputs":[{"path":str(p),"hash":_digest(p)} for p in inputs],
          "source_command_sha256":hashlib.sha256(json.dumps(command,ensure_ascii=False).encode()).hexdigest(),
          "canonical_was_replaced":False,"ready_for_external_publication":False}
    path=identity_path(out)
    if path.exists():
        raise ValueError("MASTER_IDENTITY_EXISTS")
    atomic_write_json(path,data,attempts=4,delay_seconds=.15)
    return path

def verified_versioned_master(*, output_path: Path, canonical_path: Path, command: list[str]) -> bool:
    out=Path(output_path).resolve()
    cp=Path(canonical_path).resolve()
    try:
        manifest_path=identity_path(out)
        if not manifest_path.is_file() or manifest_path.is_symlink() or manifest_path.stat().st_size>20000:
            return False
        data=json.loads(manifest_path.read_text(encoding="utf-8"))
        if data.get("protocol")!=VERSION or data.get("output")!=str(out) or data.get("canonical")!=str(cp):
            return False
        if data.get("canonical_was_replaced") is not False or data.get("ready_for_external_publication") is not False:
            return False
        if data.get("output_hash")!=_digest(out):
            return False
        inputs=_inputs(command)
        if data.get("inputs")!=[{"path":str(p),"hash":_digest(p)} for p in inputs]:
            return False
        return data.get("source_command_sha256")==hashlib.sha256(json.dumps(command,ensure_ascii=False).encode()).hexdigest()
    except (OSError,ValueError,TypeError,KeyError):
        return False

def find_verified_versioned_master(*, canonical_path: Path, command: list[str]) -> Path | None:
    """Return matching versioned MKV only; caller retains canonical unchanged."""
    canonical=Path(canonical_path).resolve()
    if canonical.suffix.casefold() != ".mkv" or not canonical.parent.is_dir():
        return None
    prefix=canonical.stem+".ready-"
    matches=[
        p for p in canonical.parent.glob(prefix+"*"+canonical.suffix)
        if p.name.startswith(prefix) and p.name.endswith(canonical.suffix)
        and p.is_file() and not p.is_symlink()
    ]
    for candidate in sorted(matches,key=lambda p:p.stat().st_mtime_ns,reverse=True)[:12]:
        if verified_versioned_master(
            output_path=candidate,canonical_path=canonical,command=command,
        ):
            return candidate
    return None

CANONICAL_VERSION = "novelfinder_multilingual_canonical_identity_v1"

def write_canonical_master_identity(*, output_path: Path, command: list[str]) -> Path:
    """Certify a mux that was successfully published to its canonical path."""
    output=Path(output_path).resolve()
    if output.suffix.casefold()!=".mkv":
        raise ValueError("MASTER_NOT_MKV")
    inputs=_inputs(command)
    if not inputs:
        raise ValueError("MASTER_NO_INPUTS")
    record={
        "protocol":CANONICAL_VERSION,"output":str(output),
        "output_hash":_digest(output),
        "inputs":[{"path":str(src),"hash":_digest(src)} for src in inputs],
        "command_sha256":hashlib.sha256(json.dumps(command,ensure_ascii=False).encode()).hexdigest(),
        "ready_for_external_publication":False,
    }
    target=identity_path(output)
    atomic_write_json(target,record,attempts=4,delay_seconds=.15)
    return target

def verified_canonical_master(*, output_path: Path, command: list[str]) -> bool:
    output=Path(output_path).resolve()
    if output.suffix.casefold()!=".mkv":
        return False
    try:
        manifest=identity_path(output)
        if not manifest.is_file() or manifest.is_symlink() or not 0<manifest.stat().st_size<20000:
            return False
        record=json.loads(manifest.read_text(encoding="utf-8"))
        inputs=_inputs(command)
        return (
            record.get("protocol")==CANONICAL_VERSION
            and record.get("output")==str(output)
            and record.get("ready_for_external_publication") is False
            and record.get("output_hash")==_digest(output)
            and record.get("inputs")==[{"path":str(src),"hash":_digest(src)} for src in inputs]
            and record.get("command_sha256")==hashlib.sha256(json.dumps(command,ensure_ascii=False).encode()).hexdigest()
        )
    except (OSError,ValueError,TypeError,KeyError):
        return False
