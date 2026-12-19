from __future__ import annotations
from novelfinder.core.config import derive_project_root
from novelfinder.services.unified_policy_authority_a11313a109 import policy_dynamic_value

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

VERSION = "R2.2-student-dataset-builder-1"


def _read_jsonl(path: Path):
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except Exception:
            continue
        if isinstance(item, dict):
            yield item


def build(root: Path) -> dict[str, Any]:
    out_dir = root / "data" / "training" / "novelfinder_student_r22"
    out_dir.mkdir(parents=True, exist_ok=True)
    output = out_dir / "student_sft_verified_r22.jsonl"
    sources = []
    r1 = root / "data" / "training" / "local_cognitive_foundry_r1" / "teacher_distillation_dataset_r1.jsonl"
    if r1.exists():
        sources.append(r1)
    # Some installations may place the R1 export directly under a sibling folder.
    sources.extend(sorted((root / "data" / "training").glob("**/teacher_distillation_dataset_r1.jsonl")))
    seen_paths = set()
    examples = 0
    with output.open("w", encoding="utf-8", newline="\n") as fh:
        for source in sources:
            key = str(source.resolve())
            if key in seen_paths:
                continue
            seen_paths.add(key)
            for item in _read_jsonl(source) or ():
                messages = item.get("messages")
                if not isinstance(messages, list) or len(messages) < 2:
                    continue
                clean = []
                for msg in messages:
                    if not isinstance(msg, dict):
                        continue
                    role = str(msg.get("role") or "").strip()
                    content = policy_dynamic_value('dyn_d4606e70eefaa6c213243cba', str(msg.get("content") or "").strip())
                    if role in {"system", "user", "assistant"} and content:
                        clean.append({"role": role, "content": content})
                if len(clean) < 2 or clean[-1].get("role") != "assistant":
                    continue
                record = {"messages": clean, "metadata": item.get("metadata") or {}}
                fh.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
                examples += 1
    manifest = {
        "version": VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "dataset": str(output),
        "examples": examples,
        "source_files": sorted(seen_paths),
        "policy": {
            "teacher_verified_examples_only": True,
            "student_gaps_are_not_treated_as_correct_answers": True,
            "internet_text_is_not_direct_training_authority": True,
            "math_physics_rewards_are_external_verifiers": True,
        },
    }
    (out_dir / "student_sft_verified_r22.manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    dataset_info = {
        "novelfinder_student_r22": {
            "file_name": str(output),
            "formatting": "sharegpt",
            "columns": {"messages": "messages"},
            "tags": {"role_tag": "role", "content_tag": "content", "user_tag": "user", "assistant_tag": "assistant", "system_tag": "system"},
        }
    }
    (out_dir / "dataset_info.json").write_text(json.dumps(dataset_info, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=str(derive_project_root()))
    args = parser.parse_args()
    result = build(Path(args.root))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
