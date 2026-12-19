from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any
import zipfile

VERSION = "1.0.1-rc1-foundation-15-stable-promotion-builder-v1"
DIAG = Path("data") / "diagnostics"
SEAL = DIAG / "stable_101_final_evidence_seal.json"
HUMAN = DIAG / "stable_101_human_release_approval.json"
REVIEW = DIAG / "stable_101_rc_release_review.json"
QUAL = DIAG / "stable_101_rc_qualification.json"
WIN = DIAG / "stable_101_windows_certification.json"
E2E = DIAG / "stable_101_end_to_end_gate.json"
EVIDENCE = DIAG / "NovelFinder_1_0_1_STABLE_PROMOTION_EVIDENCE.zip"
OUTPUT = DIAG / "NovelFinder_1_0_1_STABLE_PROMOTION_PACKAGE.zip"
REPORT = DIAG / "stable_101_promotion_builder.json"

SOURCE_FILES = (SEAL, HUMAN, REVIEW, QUAL, WIN, E2E, EVIDENCE)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".nf15tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    _atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def _authorization(root: Path) -> tuple[bool, list[str], dict[str, Any]]:
    problems: list[str] = []
    seal = _read_json(root / SEAL)
    if not seal:
        return False, ["final_evidence_seal_missing"], {}
    if seal.get("authorized") is not True:
        problems.append("final_evidence_seal_not_authorized")
    if str(seal.get("decision") or "") != "AUTHORIZED_FOR_SEPARATE_STABLE_PROMOTION_PACKAGE":
        problems.append("wrong_promotion_decision")
    if seal.get("human_approval_valid") is not True:
        problems.append("human_approval_not_valid")
    technical = seal.get("technical") if isinstance(seal.get("technical"), dict) else {}
    if technical.get("technical_ready") is not True:
        problems.append("technical_gate_not_ready")
    if technical.get("evidence_snapshot_intact") is not True:
        problems.append("evidence_snapshot_not_intact")
    for rel in SOURCE_FILES:
        if not (root / rel).is_file():
            problems.append("missing:" + str(rel).replace("\\", "/"))
    return not problems, problems, seal


def _promotion_script(metadata_name: str = "PROMOTION_METADATA.json") -> str:
    return r'''from __future__ import annotations
import hashlib, json, os, shutil, sys
from datetime import datetime, timezone
from pathlib import Path

MANIFEST = "CODE_MANIFEST_V09114_R32.json"
META = "PROMOTION_METADATA.json"


def sha(path: Path) -> str:
    h=hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024*1024), b""): h.update(block)
    return h.hexdigest()


def atomic_json(path: Path, data: dict) -> None:
    tmp=path.with_suffix(path.suffix+".stabletmp")
    tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    os.replace(tmp,path)


def main() -> int:
    root=Path(r"C:\NovelFinder")
    pkg=Path(__file__).resolve().parent
    meta=json.loads((pkg/META).read_text(encoding="utf-8"))
    if not root.is_dir():
        print("[ERRO] C:\\NovelFinder nao encontrado."); return 1
    manifest=root/MANIFEST
    if not manifest.is_file():
        print("[ERRO] Manifesto ausente."); return 1
    for rel,wanted in meta["evidence_sha256"].items():
        path=root/Path(rel)
        if not path.is_file():
            print("[ERRO] Evidencia ausente: "+rel); return 1
        if sha(path).lower()!=wanted.lower():
            print("[ERRO] Evidencia mudou apos autorizacao: "+rel); return 1
    data=json.loads(manifest.read_text(encoding="utf-8-sig"))
    foundation=str(data.get("foundation") or "")
    if foundation not in {"1.0.1-rc1-foundation-15-stable-promotion-builder", "1.0.1-stable"}:
        print("[ERRO] Foundation 15 obrigatorio. Estado="+foundation); return 1
    backup=root/"data"/"backups"/"stable_101_promotion_manifest.json"
    backup.parent.mkdir(parents=True,exist_ok=True)
    if not backup.exists(): shutil.copy2(manifest,backup)
    promoted_at=datetime.now(timezone.utc).isoformat(timespec="seconds")
    data["foundation"]="1.0.1-stable"
    candidate=data.get("stable_candidate") if isinstance(data.get("stable_candidate"),dict) else {}
    candidate.update({
        "target":"1.0.1",
        "channel":"stable",
        "foundation_pack":15,
        "stable_label_allowed":True,
        "promotion_authorized":True,
        "promotion_evidence_sha256":meta["promotion_evidence_sha256"],
        "promoted_at_utc":promoted_at,
    })
    data["stable_candidate"]=candidate
    data["release"]={
        "product":"NovelFinder",
        "version":"1.0.1",
        "channel":"stable",
        "promoted_at_utc":promoted_at,
        "promotion_package_id":meta["package_id"],
    }
    atomic_json(manifest,data)
    release_state=root/"data"/"diagnostics"/"stable_101_release_state.json"
    atomic_json(release_state,{
        "product":"NovelFinder","version":"1.0.1","channel":"stable",
        "promoted_at_utc":promoted_at,"package_id":meta["package_id"],
        "evidence_sha256":meta["evidence_sha256"],
        "note":"Promocao de metadados autorizada. Nenhum modelo, token ou projeto foi alterado.",
    })
    print("STABLE_PROMOTION=APLICADA")
    print("VERSION=1.0.1")
    print("CHANNEL=stable")
    print("MODELS_CHANGED=0")
    print("TOKENS_CHANGED=0")
    print("PROJECTS_CHANGED=0")
    return 0

if __name__=="__main__": raise SystemExit(main())
'''


def _promotion_bat() -> str:
    return r'''@echo off
setlocal
chcp 65001 >nul
cls
echo ============================================================
echo NovelFinder 1.0.1 Stable - PROMOCAO AUTORIZADA
echo ============================================================
echo.
echo Este pacote so funciona se as evidencias autorizadas ainda
 echo forem exatamente as mesmas usadas na revisao final.
echo.
if not exist "C:\NovelFinder\venv\Scripts\python.exe" (
  echo [ERRO] Python do NovelFinder nao encontrado.
  pause
  exit /b 1
)
"C:\NovelFinder\venv\Scripts\python.exe" "%~dp0APLICAR_PROMOCAO_STABLE_1_0_1.py"
set RC=%ERRORLEVEL%
echo.
if not "%RC%"=="0" echo [ERRO] Promocao nao aplicada. Codigo %RC%
pause
exit /b %RC%
'''.replace("\n echo", "\necho")


def _readme() -> str:
    return """# NovelFinder 1.0.1 Stable - pacote de promocao autorizado\n\nEste ZIP foi gerado localmente pelo Foundation Pack 15 somente depois de o Foundation 14 autorizar uma promocao separada.\n\nEle NAO contem modelos, tokens, projetos, traducoes, WAVs ou credenciais.\n\nAntes de executar, feche completamente o NovelFinder. Execute `1_APLICAR_PROMOCAO_STABLE_1_0_1.bat`. O instalador revalida SHA-256 de todas as evidencias capturadas no momento da geracao. Se qualquer evidencia tiver mudado, a promocao e bloqueada.\n\nA promocao altera apenas metadados de release no manifesto e grava `data/diagnostics/stable_101_release_state.json`.\n"""


def build_stable_promotion_package(root: str | Path, *, output: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root).resolve()
    ok, problems, seal = _authorization(root_path)
    result: dict[str, Any] = {
        "version": VERSION,
        "created_at_utc": _now(),
        "authorized": ok,
        "problems": problems,
        "package_created": False,
        "automatic_stable_promotion": 0,
        "manifest_changed": False,
        "models_changed": 0,
        "tokens_changed": 0,
        "projects_changed": 0,
    }
    if not ok:
        _atomic_json(root_path / REPORT, result)
        return result

    hashes = {str(rel).replace("\\", "/"): _sha256(root_path / rel) for rel in SOURCE_FILES}
    out = Path(output).resolve() if output else root_path / OUTPUT
    out.parent.mkdir(parents=True, exist_ok=True)
    package_id = "novelfinder-1.0.1-stable-promotion-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    meta = {
        "package_id": package_id,
        "target": "NovelFinder 1.0.1 Stable",
        "generated_at_utc": _now(),
        "evidence_sha256": hashes,
        "promotion_evidence_sha256": _sha256(root_path / EVIDENCE),
        "source_seal_decision": seal.get("decision"),
        "automatic_stable_promotion": 0,
    }
    tmp = out.with_suffix(out.suffix + ".nf15tmp")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("1_APLICAR_PROMOCAO_STABLE_1_0_1.bat", _promotion_bat())
        zf.writestr("APLICAR_PROMOCAO_STABLE_1_0_1.py", _promotion_script())
        zf.writestr("PROMOTION_METADATA.json", json.dumps(meta, ensure_ascii=False, indent=2) + "\n")
        zf.writestr("README.md", _readme())
    os.replace(tmp, out)
    result.update({
        "package_created": True,
        "package_path": str(out),
        "package_sha256": _sha256(out),
        "package_id": package_id,
        "evidence_sha256": hashes,
    })
    _atomic_json(root_path / REPORT, result)
    return result
