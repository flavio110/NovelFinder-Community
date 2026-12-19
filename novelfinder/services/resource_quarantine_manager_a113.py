
from __future__ import annotations
from novelfinder.services.unified_policy_authority_a11313a109 import policy_site_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_runtime_value
from novelfinder.services.unified_policy_authority_a11313a109 import policy_value, policy_object
from pathlib import Path
from datetime import datetime, timezone
import json, os, re, shutil, subprocess, sys, time, hashlib

VERSION="A1.13.12.10.13A.4.3.3"

class QuarantineActivationManager:
    def __init__(self,root:Path):
        self.root=Path(root).resolve()
        self.eco=self.root/"data"/"resource_intelligence"/"ecosystem"
        self.qroot=self.root/"tools"/"resource_quarantine"
        self.diag=self.root/"data"/"diagnostics"/"resource_quarantine"
        self.qroot.mkdir(parents=True,exist_ok=True); self.diag.mkdir(parents=True,exist_ok=True)
        self.cfg=json.loads((self.root/"data"/"work_control"/"resource_quarantine_433.json").read_text(encoding="utf-8"))
        self.validated=json.loads((self.eco/"validated_432_latest.json").read_text(encoding="utf-8-sig"))

    _REPO_RE=re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$")

    @classmethod
    def validate_repo(cls,repo):
        repo=str(repo or "").strip()
        if not cls._REPO_RE.match(repo) or ".." in repo:
            raise ValueError("QUARANTINE_REPO_INVALID")
        return repo

    @classmethod
    def slug(cls,repo):
        # Only a validated owner/name pair reaches the filesystem, so the
        # slug can never contain a separator or a parent reference.
        return cls.validate_repo(repo).replace("/","__")

    def contained_path(self,dst):
        """Resolve *dst* and refuse anything outside the quarantine root."""
        qroot=self.qroot.resolve()
        target=Path(dst).resolve()
        if target!=qroot and qroot not in target.parents:
            raise ValueError("QUARANTINE_PATH_ESCAPE")
        return target

    def select(self):
        rows={x["repo"]:x for x in self.validated.get("all_candidates",[]) if x.get("repo")}
        chosen=[]
        seen=set()
        for repo in self.cfg.get("strategic_pins",[]):
            if repo in rows and repo not in seen:
                chosen.append(rows[repo]);seen.add(repo)
        ranked=[x for x in self.validated.get("all_candidates",[])
                if x.get("decision") in {"QUARANTINE_TEST","KNOWLEDGE_SOURCE","ARCHITECTURE_REFERENCE"}]
        ranked.sort(key=lambda x:(-max(float(x.get("readme_score") or 0),float(x.get("previous_utility") or 0)),x["repo"].casefold()))
        for x in ranked:
            if x["repo"] not in seen:
                chosen.append(x);seen.add(x["repo"])
            if len(chosen)>=int(self.cfg.get("wave_size",8)): break
        return chosen[:int(self.cfg.get("wave_size",8))]

    def run_cmd(self,args,cwd=None,timeout=2.0,env=None):
        t=time.monotonic()
        try:
            p=subprocess.run(args,cwd=cwd or self.root,env=env,capture_output=True,text=True,
                             encoding="utf-8",errors="replace",timeout=timeout)
            return {"ok":p.returncode==0,"returncode":p.returncode,
                    "stdout_tail":(p.stdout or "")[-6000:],
                    "stderr_tail":(p.stderr or "")[-6000:],
                    "seconds":round(time.monotonic()-t,3)}
        except subprocess.TimeoutExpired as e:
            return {"ok":False,"timeout":True,"seconds":round(time.monotonic()-t,3),
                    "stdout_tail":str(e.stdout or "")[-3000:],"stderr_tail":str(e.stderr or "")[-3000:]}
        except Exception as e:
            return {"ok":False,"error":type(e).__name__+":"+str(e),
                    "seconds":round(time.monotonic()-t,3)}

    def clone(self,repo,dst):
        try:
            repo=self.validate_repo(repo); dst=self.contained_path(dst)
        except ValueError as e:
            return {"ok":False,"error":str(e)}
        git=shutil.which("git")
        if not git:return {"ok":False,"error":"GIT_NOT_FOUND"}
        if (dst/".git").is_dir():
            return self.run_cmd([git,"fetch","--depth","1","origin"],cwd=dst,timeout=120)
        if dst.exists():
            # Removal only ever inside the quarantine root (checked above).
            if dst==self.qroot.resolve():
                return {"ok":False,"error":"QUARANTINE_PATH_ESCAPE"}
            shutil.rmtree(dst,ignore_errors=True)
        return self.run_cmd([git,"clone","--depth","1","--filter=blob:none",
                             "https://github.com/"+repo+".git",str(dst)],timeout=180)

    def inventory(self,dst):
        names={p.name.casefold() for p in dst.iterdir()} if dst.is_dir() else set()
        readme=None
        for p in dst.iterdir() if dst.is_dir() else []:
            if p.is_file() and p.name.casefold().startswith("readme"):
                readme=p;break
        text=""
        if readme:
            try:text=readme.read_text(encoding="utf-8",errors="replace")[:250000]
            except Exception:pass
        low=text.casefold()
        return {
          "python":any(x in names for x in ("pyproject.toml","requirements.txt","setup.py","setup.cfg")),
          "node":"package.json" in names,
          "docker":any(x.startswith("dockerfile") for x in names) or "docker-compose.yml" in names or "compose.yml" in names,
          "mcp":"mcp" in low or "model context protocol" in low,
          "cli":" cli " in (" "+low+" ") or "command line" in low,
          "api":" api " in (" "+low+" ") or "rest api" in low,
          "tests":any(x in names for x in ("tests","test")),
          "license":next((p.name for p in dst.iterdir() if p.is_file() and p.name.casefold().startswith("license")),None) if dst.is_dir() else None,
          "readme_bytes":len(text.encode("utf-8"))
        }

    def python_quarantine(self,dst):
        # Disabled by design (fatia 6): pip install of an external repo
        # executes its build backend as the user; a venv is not isolation
        # (no sandbox, same account, full filesystem/network). Until a
        # disposable isolated environment exists, quarantine is static
        # inventory only and installation fails explicitly.
        try:
            self.contained_path(dst)
        except ValueError as e:
            return [("python_install_disabled",{"ok":False,"error":str(e)})]
        return [("python_install_disabled",
                 {"ok":False,"error":"EXTERNAL_INSTALL_DISABLED_NO_ISOLATED_ENVIRONMENT"})]

    def node_quarantine(self,dst):
        # Same rule: npm install runs package lifecycle/fetch code as the
        # user even with --ignore-scripts for the top level; disabled
        # until an isolated disposable environment exists.
        try:
            self.contained_path(dst)
        except ValueError as e:
            return [("node_install_disabled",{"ok":False,"error":str(e)})]
        return [("node_install_disabled",
                 {"ok":False,"error":"EXTERNAL_INSTALL_DISABLED_NO_ISOLATED_ENVIRONMENT"})]

    def score(self,inv,clone_ok,steps):
        success=sum(1 for _,r in steps if r.get("ok"))
        failures=sum(1 for _,r in steps if not r.get("ok"))
        capability=sum(int(inv.get(k,False)) for k in ("mcp","cli","api","python","node"))
        s=.20*float(clone_ok)+.12*min(1,capability/4)+.18*float(bool(inv.get("license")))
        if steps:s+=.40*(success/max(1,len(steps)))
        if failures:s-=.08*failures
        return round(max(0,min(1,s)),6)

    def decision(self,score,inv,steps):
        hard_fail=any(r.get("error") in {"GIT_NOT_FOUND"} for _,r in steps)
        if hard_fail:return "REJECT"
        if score>=.78 and any(inv.get(k) for k in ("mcp","api","cli")):return "ACTIVATE"
        if score>=.60:return "KEEP_ISOLATED"
        if score>=.40:return "LEARN_ONLY"
        return "REJECT"

    def evaluate(self,row):
        try:
            repo=self.validate_repo(row["repo"])
            dst=self.contained_path(self.qroot/self.slug(repo))
        except ValueError as e:
            return {"repo":str(row.get("repo") or ""),"clone":{"ok":False,"error":str(e)},
                    "decision":"REJECT","score":0.0}
        clone=self.clone(repo,dst)
        if not clone.get("ok"):
            return {"repo":repo,"clone":clone,"decision":"REJECT","score":0.0}
        inv=self.inventory(dst)
        steps=[]
        if inv["python"]:steps.extend(self.python_quarantine(dst))
        if inv["node"]:steps.extend(self.node_quarantine(dst))
        if not steps:
            # Static-only repository/catalog/reference.
            steps.append(("static_inventory",{"ok":True,"seconds":0.0}))
        sc=self.score(inv,True,steps)
        return {
          "repo":repo,"source_decision":row.get("decision"),"source_score":max(float(row.get("readme_score") or 0),float(row.get("previous_utility") or 0)),
          "path":str(dst),"clone":clone,"inventory":inv,"steps":steps,
          "score":sc,"decision":self.decision(sc,inv,steps)
        }

    def run(self):
        selected=self.select()
        results=[]
        for row in selected:
            results.append(self.evaluate(row))
        counts={}
        for r in results:counts[r["decision"]]=counts.get(r["decision"],0)+1
        report={
          "version":VERSION,"created_at":datetime.now(timezone.utc).isoformat(),
          "selected_count":len(selected),"results":results,"decision_counts":counts,
          "main_venv_mutation":False,"isolated_per_candidate":True,
          "automatic_paid_purchase":False,"external_publication":False,
          "credential_forwarding":False
        }
        raw=json.dumps(report,ensure_ascii=False,sort_keys=True)
        report["report_sha256"]=hashlib.sha256(raw.encode("utf-8")).hexdigest()
        stamp=datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
        p=self.diag/f"quarantine_wave_{stamp}.json"
        p.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        from novelfinder.services.safe_io import atomic_write_text
        atomic_write_text(self.eco/"quarantine_latest.json",json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        report["report_path"]=str(p)
        return report
