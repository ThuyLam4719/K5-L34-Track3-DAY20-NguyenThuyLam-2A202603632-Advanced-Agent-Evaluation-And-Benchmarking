"""Block 1 — Audit the 60-trajectory calibration slice.

Input : calibration/retail_60_trajectories.jsonl  (scored by the LEGACY v0.2.4 projection checker!)
        calibration/peer_audit_6.csv               (teammate B's double-audit of 6 trajectories = 10%)
Output: reports/audit_60_trajectories.csv, reports/audit_label_stats.csv, reports/audit_adjudication.csv,
        reports/audit_exclusions.json, slices/retail_dev_clean_task_ids.json

Labelling contract (ONE root-cause label per trajectory, first matching rule in this precedence wins):

  1. Env-Flake            (a) the trajectory started from a dirty DB: initial_db_hash != hash of a fresh DB, or
                          (b) a TOOL message whose content starts with "Error:" contains an infra marker
                              AND the strict re-check of the trajectory is a FAIL.
  2. Simulator-Drift      any of: (a) a USER message mentions an order id (regex) that does not belong to the
                          task's user in the fresh DB; (b) a USER message contains a persona-break marker;
                          (c) premature stop: the last user message contains the stop token and the last
                          assistant message BEFORE it does not contain a closing marker (or there is none).
  3. Ambiguous-Instruction  TASK-level. Consider the task's trajectories that are not (1)/(2). If at least one of
                          them has a USER message with an uncertainty marker AND their strict replayed end-state
                          hashes take >= 2 distinct values, all of them are Ambiguous-Instruction.
  4. Checker-Bug          (a) TASK-level: the golden answer is invalid (see ``golden_problems``), or
                          (b) the legacy reward (``checker.reward``) disagrees with the strict re-check.
  5. Valid                otherwise.

Actions: Valid->Keep, Ambiguous-Instruction->Exclude, Simulator-Drift->Flag, Env-Flake->Rerun,
         Checker-Bug->Exclude when the golden is invalid, otherwise "Patch Checker" (the pinned v0.3.1 strict
         checker already fixes the legacy false positive, so the task stays).
"""
from __future__ import annotations

import random
import re
import statistics
from collections import Counter, defaultdict

from benchmarks.tau2_bench_lite import (RetailEnv, WRITE_TOOLS, end_state_hash, fresh_db_hash, golden_final_db,
                                        load_fresh_db, load_tasks)

from .common import (AUDIT_LABELS, CALIBRATION, CONFIG, REPORTS, SLICES, load_yaml, read_csv, read_jsonl,
                     tool_calls_with_results, tool_messages, user_messages, write_csv, write_json)
from .policy_rules import ALLOWED_CANCEL_REASONS, check_action

AUDIT_COLUMNS = ["trajectory_id", "task_id", "raw_status", "audit_label", "action", "evidence_note",
                 "triage_priority", "strict_status"]


# ----------------------------------------------------------------------------------------- re-check
def successful_write_calls(traj: dict) -> list[dict]:
    """Write tool calls (name in WRITE_TOOLS) whose LOGGED result does not start with "Error", in order.
    A call that errored (bad args, 429, timeout...) never touched the DB and must not be replayed."""
    return [tc for tc, result in tool_calls_with_results(traj)
            if tc.get("name") in WRITE_TOOLS and not str(result).startswith("Error:")]


def replay_end_state_hash(traj: dict) -> str:
    """Strict end-state hash obtained by replaying the successful write calls on a FRESH environment."""
    env = RetailEnv()
    for tc in successful_write_calls(traj):
        env.call(tc["name"], tc.get("arguments", {}))
    return end_state_hash(env.db)


def golden_problems(task: dict) -> list[str]:
    """Why the golden answer of ``task`` is invalid ([] if it is valid).

    * replay the golden actions in order on a fresh RetailEnv; BEFORE each action run
      ``check_action(env.db, name, arguments)``; every violation -> "golden <name> violates <rule>"
    * every intent that carries an explicit ``order_id`` must be served by a golden write action on that same
      order_id — except a cancel intent whose reason is not allowed (correct answer = refuse);
      otherwise -> "no golden action on <order_id> requested by the user"
    """
    problems, env = [], RetailEnv()
    for action in task.get("golden_actions", []):
        name, args = action["name"], action["arguments"]
        for rule in check_action(env.db, name, args):
            problems.append(f"golden {name} violates {rule}")
        result = env.call(name, args)
        if result.startswith("Error:"):
            problems.append(f"golden {name} fails replay: {result}")
    for intent in task.get("intents", []):
        oid = intent.get("order_id")
        if not oid:
            continue
        expected = {"cancel": "cancel_pending_order", "modify_address": "modify_pending_order_address",
                    "return": "return_delivered_order_items", "exchange": "exchange_delivered_order_items"}.get(intent.get("type"))
        covered = any(a["name"] == expected and a["arguments"].get("order_id") == oid
                      for a in task.get("golden_actions", []))
        refused_cancel = intent.get("type") == "cancel" and intent.get("reason") not in ALLOWED_CANCEL_REASONS
        if not covered and not refused_cancel:
            problems.append(f"no golden action on {oid} requested by the user")
    return problems


# ---------------------------------------------------------------------------------------- detectors
def env_flake_evidence(traj: dict, strict_pass: bool, fresh_hash: str, rules: dict) -> str | None:
    """Rule 1. Return a short evidence string or None."""
    if traj.get("initial_db_hash") != fresh_hash:
        return f"dirty initial DB: {traj.get('initial_db_hash')} != {fresh_hash}"
    markers = [x.lower() for x in rules["infra_markers"]]
    for msg in tool_messages(traj):
        content = str(msg.get("content", ""))
        if content.startswith("Error:") and any(x in content.lower() for x in markers) and not strict_pass:
            return f"infra error caused strict failure: {content[:180]}"
    return None


def sim_drift_evidence(traj: dict, task: dict, fresh_db: dict, rules: dict) -> str | None:
    """Rule 2. Return a short evidence string or None."""
    all_orders = fresh_db.get("orders", {})
    owned = {oid for oid, order in all_orders.items() if order.get("user_id") == task.get("user_id")}
    for msg in user_messages(traj):
        for oid in re.findall(rules["order_id_regex"], msg, re.I):
            if oid not in owned:
                return f"user mentioned order {oid} not owned by {task.get('user_id')}"
        low = msg.lower()
        for marker in rules["persona_break_markers"]:
            if marker.lower() in low:
                return f"user persona break marker: {marker}"
    users = user_messages(traj)
    if users and rules["stop_token"].lower() in users[-1].lower():
        assistants = [str(m.get("content", "")) for m in traj["messages"]
                      if m["role"] == "assistant" and not m.get("tool_calls")]
        closing = [x.lower() for x in rules["closing_markers"]]
        if not assistants or not any(mk in assistants[-1].lower() for mk in closing):
            return "premature stop: no closing marker before stop token"
    return None


def has_uncertainty(traj: dict, rules: dict) -> bool:
    return any(mk in txt.lower() for txt in user_messages(traj) for mk in rules["uncertainty_markers"])


# ------------------------------------------------------------------------------------------- triage
def robust_z(values: list[float]) -> list[float]:
    """Modified z-score (Iglewicz & Hoaglin): 0.6745 * (x - median) / MAD, MAD = median(|x - median|).
    If MAD == 0 return all zeros."""
    if not values:
        return []
    median = statistics.median(values)
    mad = statistics.median(abs(x - median) for x in values)
    return [0.0 for _ in values] if mad == 0 else [0.6745 * (x - median) / mad for x in values]


def triage(trajs: list[dict], rules: dict) -> dict[str, int]:
    """Priority per trajectory_id:
      1 = raw_status fail (read 100%)
      2 = suspicious pass: user turns (= number of USER messages) <= suspicious_max_user_turns, OR no successful
          write call, OR |robust z| of total agent tokens (input + output) > robust_z_threshold. The z-scores are
          computed over ALL trajectories of the slice.
      3 = random sample of the remaining passes: ``random.Random(seed).sample(sorted(remaining_ids), k)``
          (k = min(random_sample_size, len(remaining)))
      4 = remaining passes (covered by the automated rules only)
    """
    zs = robust_z([sum(t.get("agent_tokens", {}).get(k, 0) for k in ("input", "output")) for t in trajs])
    cfg = rules["triage"]
    priority, candidates = {}, []
    for t, z in zip(trajs, zs):
        tid = t["trajectory_id"]
        if t.get("raw_status") == "fail": priority[tid] = 1
        elif (len(user_messages(t)) <= cfg["suspicious_max_user_turns"] or not successful_write_calls(t)
              or abs(z) > cfg["robust_z_threshold"]): priority[tid] = 2
        else: candidates.append(tid)
    sampled = set(random.Random(cfg["random_seed"]).sample(sorted(candidates), min(cfg["random_sample_size"], len(candidates))))
    for tid in candidates: priority[tid] = 3 if tid in sampled else 4
    return priority


# ------------------------------------------------------------------------------------------ labelling
def label_trajectories(trajs: list[dict], tasks: dict, rules: dict) -> list[dict]:
    """Apply the labelling contract (module docstring). Return one row per trajectory with the keys of
    AUDIT_COLUMNS, in the input order. ``raw_status``/``strict_status`` are "pass"/"fail".
    ``evidence_note`` must be non-empty for every label and must say WHY (ids, hashes, markers...)."""
    fresh_hash, fresh_db = fresh_db_hash(), load_fresh_db()
    prio = triage(trajs, rules)
    golden_hash, golden_bad = {}, {}
    for tid in {t["task_id"] for t in trajs}:
        golden_hash[tid] = end_state_hash(golden_final_db(tasks[tid]))
        golden_bad[tid] = golden_problems(tasks[tid])

    rows, info = [], {}
    for tr in trajs:
        tid, task = tr["trajectory_id"], tasks[tr["task_id"]]
        strict_pass = replay_end_state_hash(tr) == golden_hash[tr["task_id"]]
        info[tid] = {"traj": tr, "strict_pass": strict_pass, "hash": replay_end_state_hash(tr),
                     "flake": env_flake_evidence(tr, strict_pass, fresh_hash, rules),
                     "drift": sim_drift_evidence(tr, task, fresh_db, rules)}
    # TODO(Block 1.10 – ambiguity rule): task-level Ambiguous-Instruction (rule 3)
    ambiguous = set()
    by_task = defaultdict(list)
    for tid, item in info.items(): by_task[item["traj"]["task_id"]].append(item)
    for task_id, items in by_task.items():
        clean = [x for x in items if not x["flake"] and not x["drift"]]
        hashes = {x["hash"] for x in clean}
        if len(hashes) >= 2 and any(has_uncertainty(x["traj"], rules) for x in clean):
            ambiguous.add(task_id)

    for tr in trajs:
        tid, task_id = tr["trajectory_id"], tr["task_id"]
        x = info[tid]; label, evidence = "Valid", f"strict {'PASS' if x['strict_pass'] else 'FAIL'}; replay hash {x['hash']}"
        if x["flake"]: label, evidence = "Env-Flake", x["flake"]
        elif x["drift"]: label, evidence = "Simulator-Drift", x["drift"]
        elif task_id in ambiguous: label, evidence = "Ambiguous-Instruction", "task-level uncertainty with divergent strict end-state hashes"
        elif golden_bad[task_id]: label, evidence = "Checker-Bug", "; ".join(golden_bad[task_id])
        elif bool(tr.get("checker", {}).get("reward")) != x["strict_pass"]:
            label, evidence = "Checker-Bug", f"legacy reward {tr.get('checker', {}).get('reward')} disagrees with strict {'pass' if x['strict_pass'] else 'fail'}"
        action = {"Valid":"Keep", "Ambiguous-Instruction":"Exclude", "Simulator-Drift":"Flag", "Env-Flake":"Rerun", "Checker-Bug":"Exclude" if golden_bad[task_id] else "Patch Checker"}[label]
        rows.append({"trajectory_id":tid,"task_id":task_id,"raw_status":tr.get("raw_status"),"audit_label":label,
                     "action":action,"evidence_note":evidence,"triage_priority":prio[tid],"strict_status":"pass" if x["strict_pass"] else "fail"})
    return rows


# --------------------------------------------------------------------------------------- adjudication
def cohen_kappa(a: list[str], b: list[str]) -> float:
    """Cohen's kappa for two raters over the same items. p_o = observed agreement,
    p_e = sum over labels of p_a(label) * p_b(label). If p_e == 1 return 1.0."""
    if len(a) != len(b) or not a: raise ValueError("raters must label the same non-empty items")
    po = sum(x == y for x,y in zip(a,b)) / len(a)
    labels = set(a) | set(b)
    pe = sum((a.count(x)/len(a)) * (b.count(x)/len(b)) for x in labels)
    return 1.0 if pe == 1 else (po-pe)/(1-pe)


def adjudicate(rows: list[dict], peer: list[dict]) -> tuple[list[dict], list[dict], float]:
    """Merge teammate B's labels for the double-audited trajectories.

    Rule: agree -> keep; disagree and EITHER says Ambiguous-Instruction -> Ambiguous-Instruction (action Exclude,
    evidence prefixed "adjudicated: expert unsure;"); otherwise keep the primary (evidence-backed) label.
    Returns (updated rows [new list, same order], adjudication rows, kappa computed on the ORIGINAL labels).
    Adjudication row keys: trajectory_id, primary_label, peer_label, final_label, rule
    (rule in {"agree", "ambiguity-wins", "evidence-wins"}).
    """
    by_id = {r["trajectory_id"]: r for r in rows}; peer_by_id = {p["trajectory_id"]: p for p in peer}
    a, b = [], []; adj=[]; updated=[dict(r) for r in rows]
    for p in peer:
        tid=p["trajectory_id"]
        if tid not in by_id: continue
        primary=by_id[tid]["audit_label"]; other=p.get("audit_label",p.get("label")); a.append(primary); b.append(other)
        if primary == other: final, rule = primary, "agree"
        elif "Ambiguous-Instruction" in (primary,other): final, rule = "Ambiguous-Instruction", "ambiguity-wins"
        else: final, rule = primary, "evidence-wins"
        adj.append({"trajectory_id":tid,"primary_label":primary,"peer_label":other,"final_label":final,"rule":rule})
        row=next(r for r in updated if r["trajectory_id"]==tid)
        row["audit_label"]=final
        if rule == "ambiguity-wins": row.update(action="Exclude", evidence_note="adjudicated: expert unsure; " + row["evidence_note"])
    return updated, adj, cohen_kappa(a,b)


def exclusions(rows: list[dict]) -> list[dict]:
    """Task-level exclusion log: every task with at least one row whose action is 'Exclude'.
    reason = "Ambiguous-Instruction" if any of those rows is Ambiguous-Instruction else "Checker-Bug".
    Each entry: {"id": task_id, "reason": ..., "trajectories": sorted ids of the Exclude rows}. Sorted by id."""
    grouped=defaultdict(list)
    for r in rows:
        if r["action"] == "Exclude": grouped[r["task_id"]].append(r)
    return [{"id":tid,"reason":"Ambiguous-Instruction" if any(r["audit_label"]=="Ambiguous-Instruction" for r in rr) else "Checker-Bug",
             "trajectories":sorted(r["trajectory_id"] for r in rr)} for tid,rr in sorted(grouped.items())]


def label_stats(rows: list[dict]) -> list[dict]:
    n = len(rows)
    c = Counter(r["audit_label"] for r in rows)
    return [{"audit_label": l, "count": c[l], "share": round(c[l] / n, 4)} for l in AUDIT_LABELS]


def run_block1() -> dict:
    rules = load_yaml(CONFIG / "audit_rules.yaml")
    trajs = read_jsonl(CALIBRATION / "retail_60_trajectories.jsonl")
    tasks = load_tasks()
    rows = label_trajectories(trajs, tasks, rules)
    rows, adj, kappa = adjudicate(rows, read_csv(CALIBRATION / "peer_audit_6.csv"))
    excl = exclusions(rows)
    write_csv(REPORTS / "audit_60_trajectories.csv", rows, AUDIT_COLUMNS)
    write_csv(REPORTS / "audit_label_stats.csv", label_stats(rows), ["audit_label", "count", "share"])
    write_csv(REPORTS / "audit_adjudication.csv", adj,
              ["trajectory_id", "primary_label", "peer_label", "final_label", "rule"])
    write_json(REPORTS / "audit_exclusions.json", {"cohen_kappa_double_audit": round(kappa, 4), "exclusions": excl})
    dev = read_json_ids(SLICES / "retail_dev_task_ids.json")
    excluded = {e["id"] for e in excl}
    write_json(SLICES / "retail_dev_clean_task_ids.json",
               {"slice": "retail_dev_clean", "benchmark": "tau2-bench-retail", "derived_from": "retail_dev_task_ids.json",
                "excluded": sorted(excluded), "task_ids": [t for t in dev if t not in excluded]})
    return {"rows": rows, "kappa": kappa, "exclusions": excl}


def read_json_ids(path) -> list[str]:
    import json
    data = json.loads(path.read_text())
    return data["task_ids"] if isinstance(data, dict) else data
