"""Block 3.4 — build, validate and freeze baseline_manifest.yaml (Gate 4)."""
from __future__ import annotations

import hashlib
import json
import math
import platform
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .common import BENCH_DIR, CONFIG, HARNESS_DIR, ROOT, SLICES, load_yaml
from .preflight import check_lockfile, sha256_file, tree_sha256, verify_harness_pin

SHA1_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ICT = timezone(timedelta(hours=7))


def harness_commit_sha(path: Path = HARNESS_DIR) -> dict:
    """Commit SHA of the team harness.
    * inside a git work tree whose top level is this lab folder: ``git rev-parse HEAD`` + ``dirty`` =
      (``git status --porcelain -- <path>`` non-empty), source "git";
    * otherwise (e.g. a zip hand-out, or the lab unpacked inside some unrelated outer repository whose HEAD says
      nothing about this harness): sha1 of the tree_sha256 string of the harness folder, source "content-sha1",
      dirty False.
    Return {"sha": 40-hex, "source": ..., "dirty": bool}."""
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path, capture_output=True, text=True,
                             check=True).stdout.strip()
        if Path(top).resolve() != ROOT.resolve():
            raise subprocess.CalledProcessError(1, "git")
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=path, capture_output=True, text=True,
                             check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "."], cwd=path, capture_output=True,
                               text=True, check=True).stdout.strip() != ""
        if SHA1_RE.match(sha):
            return {"sha": sha, "source": "git", "dirty": dirty}
    except (OSError, subprocess.CalledProcessError):
        pass
    return {"sha": hashlib.sha1(tree_sha256(path).encode()).hexdigest(), "source": "content-sha1", "dirty": False}


def compute_budget_cap(full_run_cost_usd: float, sprint_plan: dict) -> float:
    """Hard budget cap for N21-N23 = full_run_cost x (sum of sprint full_runs + regression_runs) x (1 + safety_margin),
    rounded UP to the next cent (beware float noise: round to 6 decimals before the ceiling)."""
    from decimal import Decimal, ROUND_CEILING
    runs=sum(int(v.get("full_runs",0)) for v in sprint_plan.get("sprints",{}).values())+int(sprint_plan.get("regression_runs",0))
    raw=round(float(full_run_cost_usd)*runs*(1+float(sprint_plan.get("safety_margin",0))),6)
    return float((Decimal(str(raw))*100).to_integral_value(rounding=ROUND_CEILING)/100)


def build_manifest(team_name: str, baseline: dict, exclusions: list[dict], k: int, n_trials: int,
                   harness: str = "team", simulator: str = "ref", model: str = "team",
                   frozen_at: str | None = None) -> dict:
    """Assemble the manifest following the template in the lab guide (same keys, same order).

    * benchmark.repo_commit_sha  <- PIN.json commit_sha (only if the tree hash still matches PIN.json, else raise)
    * benchmark.task_ids_sha256  <- sha256 of the ORIGINAL slices/retail_dev_task_ids.json (must match SHA256SUMS)
    * benchmark.total_tasks      <- number of ids in that file; also add evaluated_tasks (after exclusions)
    * harness.git_commit_sha     <- harness_commit_sha() (the team's own commit) + sha_source + dirty
    * harness.release_sha / release_tree_match <- agent_harness/PIN.json and verify_harness_pin(HARNESS_DIR)
    * harness.system_prompt_sha256 <- sha256 of the prompt file of the harness used for the baseline
    * models.*                   <- SNAPSHOT ids (never aliases) + params from config/models.yaml
    * protocol.hard_budget_cap_usd_n21_n23 <- compute_budget_cap(baseline full_run_cost_usd, sprint_plan)
    * baseline_metrics           <- rounded: rates 4 d.p., USD 4 d.p., seconds 2 d.p.
    * environment                <- python version, requirements.lock sha256 and the INSTALLED versions
                                    (check_lockfile); refuse to build if the lockfile check fails
    """
    registry = load_yaml(CONFIG / "models.yaml")
    guard = load_yaml(CONFIG / "eval_config.yaml")["guardrails"]
    pin = json.loads((BENCH_DIR / "PIN.json").read_text())
    rel = baseline["reliability"]
    econ = baseline["economics"]
    from .preflight import verify_pin
    pin_result=verify_pin(BENCH_DIR)
    if not pin_result["ok"]: raise ValueError("benchmark does not match PIN.json")
    lock=check_lockfile(ROOT/"requirements.lock")
    if not lock["ok"]: raise ValueError("requirements.lock mismatch: "+"; ".join(lock["mismatches"]))
    ids=json.loads((SLICES/"retail_dev_task_ids.json").read_text(encoding="utf-8")); ids=ids["task_ids"] if isinstance(ids,dict) else ids
    sums=(SLICES/"SHA256SUMS").read_text(encoding="utf-8").splitlines()
    expected={line.split(maxsplit=1)[1].lstrip("*"):line.split(maxsplit=1)[0] for line in sums if line.strip() and not line.lstrip().startswith("#")}
    ids_rel="retail_dev_task_ids.json"
    ids_sha=sha256_file(SLICES/ids_rel)
    if expected.get(ids_rel)!=ids_sha: raise ValueError("original task ID file does not match SHA256SUMS")
    hinfo=harness_commit_sha(); hp=verify_harness_pin(HARNESS_DIR)
    prompt=Path(registry["harnesses"][harness]["system_prompt"]); prompt=ROOT/prompt if not prompt.is_absolute() else prompt
    models={"target_model":registry["targets"][model]["snapshot"],"target_params":registry["targets"][model]["params"],
            "user_simulator":registry["simulators"][simulator]["snapshot"],"simulator_params":registry["simulators"][simulator]["params"]}
    try:
        from importlib.metadata import version, PackageNotFoundError
        installed={}
        for line in (ROOT/"requirements.lock").read_text().splitlines():
            if "==" in line:
                name=line.split("==",1)[0].strip()
                try: installed[name]=version(name)
                except PackageNotFoundError: installed[name]=None
    except Exception: installed={}
    frozen_at=frozen_at or datetime.now(ICT).isoformat(timespec="seconds")
    return {"team_name":team_name,"frozen_at":frozen_at,
      "benchmark":{"name":"tau2-bench-retail","repo_commit_sha":pin["commit_sha"],"tree_sha256":pin["tree_sha256"],
                   "task_ids_sha256":ids_sha,"total_tasks":len(ids),"evaluated_tasks":len(ids)-len({e["id"] for e in exclusions})},
      "harness":{"git_commit_sha":hinfo["sha"],"sha_source":hinfo["source"],"dirty":hinfo["dirty"],
                 "release_sha":hp["release_sha"],"release_tree_match":hp["ok"],"system_prompt_sha256":sha256_file(prompt)},
      "models":models,
      "protocol":{"k":k,"n_trials":n_trials,"max_turns":guard["max_turns"],"max_budget_usd":guard["max_budget_usd"],
                  "hard_budget_cap_usd_n21_n23":compute_budget_cap(econ["full_run_cost_usd"],load_yaml(CONFIG/"sprint_plan.yaml"))},
      "baseline_metrics":{"pass_1":round(rel["pass_1"],4),"pass_k":round(rel["pass_k"],4),"ci_95_pass_k":[round(x,4) for x in rel["pass_k_bootstrap_ci"]],
          "cost_per_solved_task_usd":round(econ["cost_per_solved_task_usd"],4),"latency_per_solved_task_sec":round(econ["latency_per_solved_task_sec"],2),
          "p50_latency_sec":round(econ["p50_latency_sec"],2),"p95_latency_sec":round(econ["p95_latency_sec"],2),"eval_overhead_usd":round(econ["eval_overhead_usd"],4)},
      "audit_exclusions":exclusions,
      "environment":{"python":platform.python_version(),"requirements_lock_sha256":sha256_file(ROOT/"requirements.lock"),"installed_packages":installed}}


def validate_manifest(m: dict) -> list[str]:
    """Gate 4 checks. Return problems (empty == OK):
      * team_name set and not a template placeholder (contains '<' or '>');
      * frozen_at parses as ISO-8601 WITH a timezone offset;
      * benchmark.repo_commit_sha and harness.git_commit_sha are 40 lowercase hex;
        benchmark.task_ids_sha256 and harness.system_prompt_sha256 are 64 lowercase hex;
      * models.target_model / models.user_simulator present and contain neither 'latest' nor 'preview';
      * protocol: 1 <= k <= n_trials (ints) and hard_budget_cap_usd_n21_n23 > 0;
      * baseline_metrics: pass_1, pass_k in [0, 1]; ci_95_pass_k = [lo, hi] with lo <= pass_k <= hi;
        cost/latency/overhead values >= 0;
      * every audit_exclusions entry has id and reason in {Ambiguous-Instruction, Checker-Bug}.
      * harness.dirty is not True: a manifest frozen from uncommitted harness changes is not reproducible.
    """
    problems=[]
    if not m.get("team_name") or "<" in str(m.get("team_name")) or ">" in str(m.get("team_name")): problems.append("team_name missing or placeholder")
    try:
        dt=datetime.fromisoformat(m["frozen_at"])
        if dt.tzinfo is None or dt.utcoffset() is None: problems.append("frozen_at must include timezone")
    except Exception: problems.append("frozen_at is not valid ISO-8601")
    b,h,models,proto,base=m.get("benchmark",{}),m.get("harness",{}),m.get("models",{}),m.get("protocol",{}),m.get("baseline_metrics",{})
    if not SHA1_RE.fullmatch(str(b.get("repo_commit_sha",""))): problems.append("invalid benchmark.repo_commit_sha")
    if not SHA1_RE.fullmatch(str(h.get("git_commit_sha",""))): problems.append("invalid harness.git_commit_sha")
    for key,obj in (("benchmark.task_ids_sha256",b.get("task_ids_sha256")),("harness.system_prompt_sha256",h.get("system_prompt_sha256"))):
        if not SHA256_RE.fullmatch(str(obj or "")): problems.append(f"invalid {key}")
    for key in ("target_model","user_simulator"):
        value=str(models.get(key,""))
        if not value or any(x in value.lower() for x in ("latest","preview")): problems.append(f"invalid models.{key}")
    k,n=proto.get("k"),proto.get("n_trials")
    if not isinstance(k,int) or isinstance(k,bool) or not isinstance(n,int) or isinstance(n,bool) or not 1<=k<=n: problems.append("protocol k/n_trials invalid")
    if not isinstance(proto.get("hard_budget_cap_usd_n21_n23"),(int,float)) or proto.get("hard_budget_cap_usd_n21_n23",0)<=0: problems.append("hard budget cap must be positive")
    p1,pk=base.get("pass_1"),base.get("pass_k"); ci=base.get("ci_95_pass_k",[])
    if not all(isinstance(x,(int,float)) and 0<=x<=1 for x in (p1,pk)): problems.append("baseline pass rates outside [0,1]")
    if not isinstance(ci,list) or len(ci)!=2 or not all(isinstance(x,(int,float)) for x in ci) or ci[0]>pk or pk>ci[1]: problems.append("ci_95_pass_k must enclose pass_k")
    for key in ("cost_per_solved_task_usd","latency_per_solved_task_sec","p50_latency_sec","p95_latency_sec","eval_overhead_usd"):
        if key in base and (not isinstance(base.get(key),(int,float)) or base[key]<0): problems.append(f"baseline_metrics.{key} must be nonnegative")
    for e in m.get("audit_exclusions",[]):
        if not e.get("id") or e.get("reason") not in {"Ambiguous-Instruction","Checker-Bug"}: problems.append("invalid audit exclusion")
    if h.get("dirty") is True: problems.append("harness is dirty")
    return problems


def write_manifest(m: dict, path: Path) -> None:
    problems = validate_manifest(m)
    if problems:
        raise ValueError("manifest invalid:\n - " + "\n - ".join(problems))
    path.write_text("# Frozen baseline contract — Milestone C-M1. Do NOT edit by hand after the freeze.\n"
                    + yaml.safe_dump(m, sort_keys=False, allow_unicode=True), encoding="utf-8")

