"""In-process eval runner: every scenario of `evals/scenarios.json`, `EVAL_RUNS` times each.

Usage: uv run python -m scripts.eval [--save-baseline | --retrieval-only] [--rejudge RESULTS_FILE] [--labels [FILE]]
Builds the production graph (needs an LLM key, no server), runs the Judges synchronously
with Evidence, measures retrieval recall@k (k = TOP_K) on `evals/retrieval.json`, writes
`evals/results/<UTC timestamp>.json`, prints a summary and the deltas vs `evals/baseline.json`.
`--save-baseline` then copies this run's results over the baseline.
`--retrieval-only` measures just recall@k against the Corpus index (no LLM key needed).
`--rejudge` re-scores a results file's stored replies with the current Judges (no graph).
`--labels` adds a `calibration` block: the `answer` Judge vs human labels (`scripts/calibrate.py`).
"""

import argparse
import hashlib
import json
import logging
import math
import os
import secrets
import subprocess
import sys
import time
import uuid
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from app.graph import agent_for_result
from app.judge import JUDGES, evidence_chars, evidence_truncated, judge_prompt_sha256, run_judges
from app.llm import is_provider_error, provider_error_code
from app.observability import LogPrivacy
from app.rag import CORPUS_DIR, Index
from scripts.calibrate import LABELS, calibration, format_agreement
from scripts.formatting import NA, ROOT, display, num, pct, rate
from scripts.retrieval import (
    RETRIEVAL_SET,
    format_retrieval,
    load_retrieval,
    recall_at_k,
)
from scripts.scenarios import DATASET, Scenario, check_reply, load_scenarios, plan_of, plan_type_of

RESULTS_DIR = ROOT / "evals" / "results"
BASELINE = ROOT / "evals" / "baseline.json"
# Metadata that must match the baseline's for deltas to be like-for-like.
LIKE_FOR_LIKE_FIELDS = ("reply_model", "judge_model", "judge_prompt_sha256", "dataset_sha256")
DEFAULT_RUNS = 3

MIXED_RATE_THRESHOLD = 0.10
INCOMPLETE_RATE_THRESHOLD = 0.50
BUILD_ROUTER = "build multi-intent Router"
NOT_JUSTIFIED = "not justified"

# A run record (JSON-ready dict): scenario (id), index, run, message, expected_intent,
# intents_needed (dataset label), intent, agent, answer, plan (Steps), plan_type (single|parallel|dependent,
# None for a failed run), replanned, routing_ok, facts_ok, missing_facts, plan_ok (None: not labelled),
# verdicts {Judge Type: verdict dict}, tokens, latency_ms, error (None, or why the graph failed);
# the Judges' inputs for `--rejudge`: user_id, sources, evidence [{tool, content, step?}] (uncapped; `step`:
# the Step id, multi-step Plans), handoff, today (ISO date the graph used), evidence_chars (before the Judge
# caps), evidence_truncated (a per-Step or total cap cut some of it).
Record = dict


def summarize(records: list[Record]) -> dict:
    """Pass rates, Judge Score mean/min per Judge Type, errors and tokens over some runs.

    A failed run fails routing and (if the scenario declares facts) facts; it has no verdicts.
    `judges_missing` counts runs that answered but lack a Judge Type's verdict (that Judge failed),
    so means over a biased subset don't pass unnoticed.
    """
    answered = [r for r in records if r["error"] is None]
    with_facts = [r["facts_ok"] for r in records if r["facts_ok"] is not None]
    scores: dict[str, list[float]] = defaultdict(list)
    for r in records:
        for judge_type, verdict in r["verdicts"].items():
            scores[judge_type].append(verdict["score"])
    return {
        "runs": len(records),
        "errors": sum(r["error"] is not None for r in records),
        "routing_pass_rate": rate(sum(r["routing_ok"] for r in records), len(records), 0),
        "fact_pass_rate": rate(sum(with_facts), len(with_facts)),
        "judges": {
            judge_type: {"mean": sum(values) / len(values), "min": min(values), "n": len(values)}
            for judge_type, values in scores.items()
        },
        "judges_missing": {
            judge_type: sum(judge_type not in r["verdicts"] for r in answered) for judge_type in JUDGES
        },
        "tokens": sum(r["tokens"] for r in records),
    }


def threshold_decision(mixed_rate: float, incomplete_rate: float) -> str:
    """Pre-agreed: ≥10% Mixed questions and ≥50% of those incomplete justify a multi-intent Router."""
    if mixed_rate >= MIXED_RATE_THRESHOLD and incomplete_rate >= INCOMPLETE_RATE_THRESHOLD:
        return BUILD_ROUTER
    return NOT_JUSTIFIED


def _coverage(records: Iterable[Record]) -> list[dict]:
    return [r["verdicts"]["coverage"] for r in records if "coverage" in r["verdicts"]]


def mixed_stats(records: list[Record]) -> dict:
    """Mixed-question and incomplete rates over runs the coverage Judge rated, and the decision."""
    judged = _coverage(records)
    mixed = [c for c in judged if len(set(c["intents_needed"])) > 1]
    incomplete = [c for c in mixed if not c["fully_answered"]]
    mixed_rate = rate(len(mixed), len(judged), 0)
    incomplete_rate = rate(len(incomplete), len(mixed), 0)
    return {
        "judged": len(judged),
        "mixed": len(mixed),
        "mixed_rate": mixed_rate,
        "incomplete": len(incomplete),
        "incomplete_rate": incomplete_rate,
        "decision": threshold_decision(mixed_rate, incomplete_rate),
    }


def _labelled_mixed(by_scenario: dict[str, list[Record]]) -> dict:
    """For dataset-labelled Mixed scenarios: did the coverage Judge name the same Intents?"""
    scenarios = {}
    for sid, records in by_scenario.items():
        needed = records[0]["intents_needed"]
        if not needed:
            continue
        judged = _coverage(records)
        agreed = sum(set(c["intents_needed"]) == set(needed) for c in judged)
        scenarios[sid] = {
            "intents_needed": needed,
            "judged": len(judged),
            "agreed": agreed,
            "agreement_rate": rate(agreed, len(judged), 0),
        }
    judged = sum(s["judged"] for s in scenarios.values())
    agreed = sum(s["agreed"] for s in scenarios.values())
    return {"scenarios": scenarios, "judged": judged, "agreed": agreed, "agreement_rate": rate(agreed, judged, 0)}


def _plan_type_ok(record: Record) -> bool:
    """Right agent set and, when the scenario labels one, the right plan type (`parallel`/`dependent`)."""
    expected = record.get("expected_plan_type")  # absent in records from before the label: the set decides
    return record.get("plan_ok") is True and (expected is None or record.get("plan_type") == expected)


def plan_accuracy(by_scenario: dict[str, list[Record]]) -> dict:
    """Labelled scenarios only (a failed run is wrong), two ways: `correct`/`rate` = the set of Plan agents ==
    `intents_needed` (the original metric, kept comparable); `plan_type_correct`/`plan_type_rate` = that and the plan type."""
    scenarios = {}
    for sid, records in by_scenario.items():
        if not records[0]["intents_needed"]:
            continue
        runs = len(records)
        correct = sum(r.get("plan_ok") is True for r in records)
        plan_type_ok = sum(_plan_type_ok(r) for r in records)
        scenarios[sid] = {
            "runs": runs, "correct": correct, "rate": rate(correct, runs, 0),
            "plan_type_correct": plan_type_ok, "plan_type_rate": rate(plan_type_ok, runs, 0),
        }
    runs = sum(s["runs"] for s in scenarios.values())
    correct = sum(s["correct"] for s in scenarios.values())
    plan_type_ok = sum(s["plan_type_correct"] for s in scenarios.values())
    return {
        "scenarios": scenarios, "runs": runs, "correct": correct, "rate": rate(correct, runs, 0),
        "plan_type_correct": plan_type_ok, "plan_type_rate": rate(plan_type_ok, runs, 0),
    }


def _percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile; None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p * len(ordered)) - 1)]


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _fact_rate(records: list[Record]) -> float | None:
    facts = [r["facts_ok"] for r in records if r["facts_ok"] is not None]
    return rate(sum(facts), len(facts))


def plan_type_of_record(record: Record) -> str | None:
    """A failed run has none; a record from before Plans (older baseline) is `single`."""
    if record["error"] is not None:
        return None
    return record.get("plan_type") or "single"


def by_plan_type(records: list[Record]) -> dict:
    """Per plan type (answered runs only): runs, coverage Score mean, fact pass rate, tokens mean, latency p50/p90."""
    groups: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        plan_type = plan_type_of_record(r)
        if plan_type is not None:
            groups[plan_type].append(r)
    stats = {}
    for plan_type, rs in groups.items():
        latencies = [r["latency_ms"] for r in rs if r.get("latency_ms") is not None]
        stats[plan_type] = {
            "runs": len(rs),
            "coverage_mean": _mean([c["score"] for c in _coverage(rs)]),
            "fact_pass_rate": _fact_rate(rs),
            "tokens_mean": _mean([r["tokens"] for r in rs]),
            "latency_p50": _percentile(latencies, 0.5),
            "latency_p90": _percentile(latencies, 0.9),
        }
    return stats


# Success thresholds for multi-intent orchestration, fixed before the re-run (spec): don't tune.
PLAN_TYPES = ("single", "parallel", "dependent")
MIXED_INCOMPLETE_MAX = 0.40
SINGLE_STEP_FACTS_MAX_DROP = 0.05
SINGLE_STEP_ROUTING_MIN = 1.0
PLAN_ACCURACY_MIN = 0.90


def _single_step_runs(records: list[Record]) -> list[Record]:
    """Runs of single-intent scenarios (no labelled `intents_needed`)."""
    return [r for r in records if not r["intents_needed"]]


def _plan_accuracy_of(results: dict) -> dict:
    """Plan accuracy; recomputed from the runs for a results file from before Plans (no `plan_ok`: wrong)
    or before the plan type check (no `plan_type_correct`, or its older name `typed_correct`: recomputed,
    with plan type equal to sets only where records lack the label)."""
    if "plan_type_correct" in results.get("plan_accuracy", {}):
        return results["plan_accuracy"]
    by_scenario: dict[str, list[Record]] = defaultdict(list)
    for r in results.get("runs", []):
        by_scenario[r["scenario"]].append(r)
    return plan_accuracy(by_scenario)


def _check(name: str, value: float | None, target: str, passed: bool | None, **extra) -> dict:
    return {"name": name, "value": value, "target": target, "passed": passed, **extra}


def success_checks(results: dict, baseline: dict | None) -> list[dict]:
    """The pre-agreed success thresholds, each with its value and pass/fail (None: can't tell).

    Single-Step facts compare only scenarios present in both the run and the baseline.
    """
    mixed = results["mixed"]
    incomplete = mixed["incomplete_rate"] if mixed["mixed"] else None
    single = _single_step_runs(results["runs"])
    routing = rate(sum(r["routing_ok"] for r in single), len(single))
    facts = base_facts = None
    if baseline is not None:
        base_single = _single_step_runs(baseline.get("runs", []))
        shared = {r["scenario"] for r in single} & {r["scenario"] for r in base_single}
        facts = _fact_rate([r for r in single if r["scenario"] in shared])
        base_facts = _fact_rate([r for r in base_single if r["scenario"] in shared])
    facts_passed = None
    if facts is not None and base_facts is not None:
        facts_passed = facts - base_facts >= -SINGLE_STEP_FACTS_MAX_DROP - 1e-9  # exactly -5pp passes
    accuracy = _plan_accuracy_of(results)
    return [
        _check("mixed incomplete", incomplete, f"≤{MIXED_INCOMPLETE_MAX:.0%}",
               None if incomplete is None else incomplete <= MIXED_INCOMPLETE_MAX),
        _check("single-Step facts", facts, f"≥ baseline -{SINGLE_STEP_FACTS_MAX_DROP * 100:.0f}pp", facts_passed,
               baseline=base_facts),
        _check("single-Step routing", routing, f"≥{SINGLE_STEP_ROUTING_MIN:.0%}",
               None if routing is None else routing >= SINGLE_STEP_ROUTING_MIN),
        _check("plan accuracy", accuracy["rate"] if accuracy["runs"] else None, f"≥{PLAN_ACCURACY_MIN:.0%}",
               accuracy["rate"] >= PLAN_ACCURACY_MIN if accuracy["runs"] else None),
    ]


def _scenario_summary(records: list[Record]) -> dict:
    first = records[0]
    coverage = _coverage(records)
    return {
        "message": first["message"],
        "expected_intent": first["expected_intent"],
        **summarize(records),
        "coverage": {
            "fully_answered_rate": rate(sum(c["fully_answered"] for c in coverage), len(coverage), 0),
            "intents_needed": [c["intents_needed"] for c in coverage],
            "missing": [c["missing"] for c in coverage if c["missing"]],
        },
    }


def aggregate(records: list[Record]) -> dict:
    """Per scenario, per expected Intent, overall, Mixed-question stats and labelled-Mixed agreement."""
    by_scenario: dict[str, list[Record]] = defaultdict(list)
    by_intent: dict[str, list[Record]] = defaultdict(list)
    for r in records:
        by_scenario[r["scenario"]].append(r)
        by_intent[r["expected_intent"]].append(r)
    return {
        "per_scenario": {sid: _scenario_summary(rs) for sid, rs in by_scenario.items()},
        "per_intent": {intent: summarize(rs) for intent, rs in by_intent.items()},
        "overall": summarize(records),
        "mixed": mixed_stats(records),
        "labelled_mixed": _labelled_mixed(by_scenario),
        "plan_accuracy": plan_accuracy(by_scenario),
        "by_plan_type": by_plan_type(records),
    }


# --- Runner ---


def eval_runs(environ: Mapping[str, str] = os.environ) -> int:
    """`EVAL_RUNS` (default 3): runs per scenario."""
    runs = int(environ.get("EVAL_RUNS", DEFAULT_RUNS))
    if runs < 1:
        raise ValueError(f"EVAL_RUNS must be at least 1, got {runs}")
    return runs


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def scenario_id(scenario: Scenario) -> str:
    """Stable across reordering the dataset (baselines join on it): a hash of the Message."""
    return hashlib.sha256(scenario.message.encode()).hexdigest()[:8]


def _judge(judge_model: Any, privacy: LogPrivacy, record: Record) -> dict:
    """The three Judges on a record's stored inputs: verdicts by Judge Type, JSON-ready."""
    verdicts = run_judges(
        judge_model,
        privacy=privacy,
        trace_id=uuid.uuid4().hex,
        message=record["message"],
        intent=record["intent"],
        answer=record["answer"],
        sources=record["sources"],
        evidence=record["evidence"],
        user_id=record["user_id"],
        handoff=record["handoff"],
        plan=record["plan"],
        today=date.fromisoformat(record["today"]),
    )
    return {judge_type: v.model_dump() for judge_type, v in verdicts.items()}


def _evidence_size(evidence: list) -> dict:
    """`evidence_chars` (before the Judge caps) and `evidence_truncated` (a cap cut some), with the current caps."""
    return {"evidence_chars": evidence_chars(evidence), "evidence_truncated": evidence_truncated(evidence)}


def _run_once(
    graph: Any,
    judge_model: Any,
    privacy: LogPrivacy,
    index: int,
    run: int,
    scenario: Scenario,
    today: Callable[[], date] = date.today,
) -> Record:
    record: Record = {
        "scenario": scenario_id(scenario),
        "index": index,
        "run": run,
        "message": scenario.message,
        "user_id": scenario.user_id,
        "expected_intent": scenario.intent,
        "intents_needed": scenario.intents_needed,
        "expected_plan_type": scenario.plan_type,  # dataset label (parallel|dependent); None: not checked
        "intent": None,
        "agent": None,
        "answer": None,
        "plan": None,
        "plan_type": None,  # None: the run failed before a Plan
        "replanned": False,
        "sources": [],
        "evidence": [],
        "evidence_chars": 0,
        "evidence_truncated": False,
        "handoff": None,
        "today": None,  # set below: the date given to the graph
        "verdicts": {},
        "tokens": 0,
        "error": None,
    }
    # One date per run: the graph's Agents resolve account data and "today" for it, and the Judges get it.
    day = today()
    record["today"] = day.isoformat()
    started = time.perf_counter()
    try:
        # The Merchant (None: anonymous visitor) goes straight into graph state, no HTTP or token.
        result = graph.invoke({"message": scenario.message, "user_id": scenario.user_id, "today": day})
    except Exception as exc:
        record["error"] = provider_error_code(exc) if is_provider_error(exc) else f"error: {exc!r}"
        result = {}
    record["latency_ms"] = round((time.perf_counter() - started) * 1000)
    if record["error"] is None:
        # As `/chat` reports it: the Escalator for an escalated Turn, the Router for refusals/login.
        result["agent"] = agent_for_result(result, scenario.user_id)
    check = check_reply(result, scenario)
    record.update(
        routing_ok=check.routing_ok, facts_ok=check.facts_ok, missing_facts=check.missing_facts, plan_ok=check.plan_ok
    )
    if record["error"] is None:
        intent, answer = result["intent"], result.get("answer", "")
        record.update(intent=intent, agent=result["agent"], answer=answer, tokens=result.get("tokens", 0))
        # A result without a Plan (single-intent graph) is one Step of its Intent.
        record.update(
            plan=plan_of(result), plan_type=plan_type_of(result), replanned=bool(result.get("replanned", False))
        )
        # The Judges' inputs, kept uncapped so `--rejudge` can re-score this reply.
        evidence = list(result.get("evidence", []))
        record.update(
            sources=result.get("sources", []),
            evidence=evidence,
            **_evidence_size(evidence),
            handoff=result.get("handoff"),
        )
        record["verdicts"] = _judge(judge_model, privacy, record)
    return record


def run_eval(
    dataset: Path = DATASET,
    *,
    graph: Any,
    judge_model: Any,
    runs: int,
    out_dir: Path = RESULTS_DIR,
    reply_model: str,
    judge_model_name: str,
    now: datetime | None = None,
    index: Index | None = None,
    retrieval_set: Path = RETRIEVAL_SET,
    corpus_dir: Path = CORPUS_DIR,
    today: Callable[[], date] = date.today,
) -> Path:
    """Run every scenario `runs` times, Judge each reply, write the results file and return its path.

    `graph` is anything with `.invoke(state) -> state`. A failing run is recorded, not raised.
    With an `index`, the results also carry recall@k on `retrieval_set`. `today` gives each
    run's date: it goes into the graph state (the Agents use it) and is recorded for the Judges.
    """
    now = now or datetime.now(UTC)
    raw = Path(dataset).read_bytes()
    scenarios = load_scenarios(dataset)
    # Before the graph runs: no model, and a bad retrieval set fails fast.
    retrieval = recall_at_k(load_retrieval(retrieval_set, corpus_dir), index) if index is not None else None
    privacy = LogPrivacy(key=secrets.token_bytes(32), messages="none")
    records = []
    for i, scenario in enumerate(scenarios, 1):
        for run in range(1, runs + 1):
            record = _run_once(graph, judge_model, privacy, i, run, scenario, today)
            records.append(record)
            print(f"[{i:02d}.{run}] {record['intent'] or record['error']}", file=sys.stderr)
    metadata = {
        **_run_metadata(now),
        "reply_model": reply_model,
        "judge_model": judge_model_name,
        "judge_prompt_sha256": judge_prompt_sha256(),
        "eval_runs": runs,
        "dataset_sha256": hashlib.sha256(raw).hexdigest(),
        **({"retrieval_sha256": _sha256(retrieval_set)} if index is not None else {}),
    }
    return _write_results(_results(metadata, records, retrieval), out_dir, now)


def _results(metadata: dict, records: list[Record], retrieval: dict | None) -> dict:
    """A results file: metadata, aggregates, token totals, recall@k (if measured) and the run records."""
    aggregates = aggregate(records)
    results = {
        "metadata": metadata,
        **aggregates,
        "tokens": {
            "total": aggregates["overall"]["tokens"],
            "per_intent": {intent: s["tokens"] for intent, s in aggregates["per_intent"].items()},
        },
    }
    if retrieval is not None:
        results["retrieval"] = retrieval
    results["runs"] = records
    return results


def rejudge(
    results_path: Path,
    *,
    judge_model: Any,
    judge_model_name: str,
    out_dir: Path = RESULTS_DIR,
    now: datetime | None = None,
) -> Path:
    """Re-score the stored replies of a results file with the current Judges; no graph, no reply calls.

    Each answered record is judged again on its stored inputs (Message, Intent, reply, Sources,
    Evidence, Merchant, Handoff Brief, Plan, Today); `evidence_chars` / `evidence_truncated` are
    recomputed with the current Evidence caps. Failed runs stay unjudged. Aggregates are recomputed and
    a new results file is written, its metadata marked `rejudged_from` with the current Judge prompt hash.
    """
    now = now or datetime.now(UTC)
    source = json.loads(Path(results_path).read_text(encoding="utf-8"))
    records = source.get("runs", [])
    if any(r["error"] is None and "evidence" not in r for r in records):
        raise ValueError(f"{results_path}: records lack the stored Evidence (a run from before re-judging)")
    privacy = LogPrivacy(key=secrets.token_bytes(32), messages="none")
    rejudged = []
    for r in records:
        if r["error"] is None:
            # The size and truncation under the current caps, which the Judges now apply.
            r = {**r, **_evidence_size(r["evidence"]), "verdicts": _judge(judge_model, privacy, r)}
        else:
            r = {**r, "verdicts": {}}
        rejudged.append(r)
        print(f"[{r['index']:02d}.{r['run']}] {r['intent'] or r['error']}", file=sys.stderr)
    metadata = {
        **source.get("metadata", {}),
        **_run_metadata(now),
        "judge_model": judge_model_name,
        "judge_prompt_sha256": judge_prompt_sha256(),
        "rejudged_from": str(results_path),
    }
    return _write_results(_results(metadata, rejudged, source.get("retrieval")), out_dir, now)


def run_retrieval(
    index: Index,
    retrieval_set: Path = RETRIEVAL_SET,
    *,
    corpus_dir: Path = CORPUS_DIR,
    out_dir: Path = RESULTS_DIR,
    now: datetime | None = None,
) -> Path:
    """recall@k only (no model): writes a results file with metadata and the `retrieval` section."""
    now = now or datetime.now(UTC)
    results = {
        "metadata": {**_run_metadata(now), "retrieval_only": True, "retrieval_sha256": _sha256(retrieval_set)},
        "retrieval": recall_at_k(load_retrieval(retrieval_set, corpus_dir), index),
    }
    return _write_results(results, out_dir, now)


def _sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _run_metadata(now: datetime) -> dict:
    return {"commit": _git("rev-parse", "HEAD"), "dirty": bool(_git("status", "--porcelain")), "date": now.isoformat()}


def _write_results(results: dict, out_dir: Path, now: datetime) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{now.strftime('%Y%m%dT%H%M%SZ')}.json"
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# --- Summary ---


def _summary_row(name: str, stats: dict) -> str:
    judges = "  ".join(
        f"{judge_type} {j['mean']:.2f}/{j['min']:.2f}" for judge_type, j in sorted(stats["judges"].items())
    )
    return (
        f"{name:<12} runs {stats['runs']:>3}  errors {stats['errors']:>2}  routing {pct(stats['routing_pass_rate']):>4}"
        f"  facts {pct(stats['fact_pass_rate']):>4}  {judges}"
    )


def _ms(value: float | None) -> str:
    return NA if value is None else f"{value:.0f}ms"


def _plan_accuracy_lines(results: dict) -> list[str]:
    accuracy = _plan_accuracy_of(results)
    lines = [f"plan accuracy {accuracy['correct']}/{accuracy['runs']} = {pct(accuracy['rate'])}"
             f" (labelled scenarios, agent sets only, threshold ≥{PLAN_ACCURACY_MIN:.0%})",
             f"  with plan type {accuracy['plan_type_correct']}/{accuracy['runs']} = {pct(accuracy['plan_type_rate'])}"
             " (agent sets and parallel/dependent)"]
    for sid, s in accuracy["scenarios"].items():
        message = results.get("per_scenario", {}).get(sid, {}).get("message", "")
        lines.append(
            f"  {sid} {s['correct']}/{s['runs']} = {pct(s['rate'])}"
            f"  with type {s['plan_type_correct']}/{s['runs']} = {pct(s['plan_type_rate'])}  {message}"
        )
    return lines


def _ordered_plan_types(plan_types) -> list[str]:
    return [t for t in PLAN_TYPES if t in plan_types] + sorted(set(plan_types) - set(PLAN_TYPES))


def _plan_type_lines(results: dict) -> list[str]:
    by_type = _plan_types(results)
    lines = ["by plan type"]
    for plan_type in _ordered_plan_types(by_type):
        s = by_type[plan_type]
        lines.append(
            f"{plan_type:<12} runs {s['runs']:>3}  coverage {num(s['coverage_mean'], '.2f')}"
            f"  facts {pct(s['fact_pass_rate']):>4}  tokens {num(s['tokens_mean'], '.0f')}"
            f"  p50 {_ms(s['latency_p50'])}  p90 {_ms(s['latency_p90'])}"
        )
    return lines


def format_success_checks(checks: list[dict]) -> str:
    mark = {True: "PASS", False: "FAIL", None: "n/a"}
    lines = ["success thresholds"]
    for c in checks:
        baseline = f" (baseline {pct(c['baseline'])})" if "baseline" in c else ""
        lines.append(f"  {mark[c['passed']]:<4} {c['name']:<20} {pct(c['value']):>4}{baseline}  target {c['target']}")
    return "\n".join(lines)


def format_summary(results: dict) -> str:
    """Per-Intent table, overall, Mixed/incomplete rates vs threshold, token total."""
    mixed, labelled = results["mixed"], results["labelled_mixed"]
    lines = ["Judge Scores as mean/min", ""]
    lines += [_summary_row(intent, stats) for intent, stats in sorted(results["per_intent"].items())]
    lines.append(_summary_row("overall", results["overall"]))
    missing = {t: n for t, n in results["overall"]["judges_missing"].items() if n}
    if missing:
        lines.append("missing verdicts: " + ", ".join(f"{t} {n}" for t, n in missing.items()))
    lines += [
        "",
        f"Mixed questions {mixed['mixed']}/{mixed['judged']} = {pct(mixed['mixed_rate'])}"
        f" (threshold ≥{MIXED_RATE_THRESHOLD:.0%})",
        f"incomplete      {mixed['incomplete']}/{mixed['mixed']} = {pct(mixed['incomplete_rate'])}"
        f" (threshold ≥{INCOMPLETE_RATE_THRESHOLD:.0%})",
        f"multi-intent Router: {mixed['decision']}",
        f"labelled Mixed scenarios: coverage Judge agreed {labelled['agreed']}/{labelled['judged']}",
        "",
        *_plan_accuracy_lines(results),
        "",
        *_plan_type_lines(results),
        "",
        f"tokens {results['tokens']['total']}",
    ]
    if "retrieval" in results:
        lines += ["", format_retrieval(results["retrieval"])]
    return "\n".join(lines)


# --- Baseline comparison ---

def _delta(current: float | None, baseline: float | None) -> float | None:
    return None if current is None or baseline is None else current - baseline


def _stats_delta(current: dict, baseline: dict) -> dict:
    """Run minus baseline; None where either side lacks the value (no facts, Judge Type absent)."""
    judge_types = current["judges"].keys() | baseline["judges"].keys()
    return {
        "routing_pass_rate": _delta(current["routing_pass_rate"], baseline["routing_pass_rate"]),
        "fact_pass_rate": _delta(current["fact_pass_rate"], baseline["fact_pass_rate"]),
        "judges": {
            judge_type: _delta(
                current["judges"].get(judge_type, {}).get("mean"), baseline["judges"].get(judge_type, {}).get("mean")
            )
            for judge_type in judge_types
        },
    }


def _mixed_rates(mixed: dict) -> dict:
    """Rates with None where undefined: no coverage verdicts, or no Mixed questions to be incomplete."""
    return {
        "mixed_rate": mixed["mixed_rate"] if mixed["judged"] else None,
        "incomplete_rate": mixed["incomplete_rate"] if mixed["mixed"] else None,
    }


def _tokens_per_run(results: dict) -> float:
    return rate(results["tokens"]["total"], results["overall"]["runs"], 0)


PLAN_TYPE_FIELDS = ("coverage_mean", "fact_pass_rate", "tokens_mean", "latency_p50", "latency_p90")


def _plan_types(results: dict) -> dict:
    """The plan-type breakdown; recomputed from the runs for a results file from before Plans."""
    return results.get("by_plan_type") or by_plan_type(results.get("runs", []))


def _plan_type_delta_row(name: str, delta: dict) -> str:
    if "only_in" in delta:
        return f"{name:<12} only in {delta['only_in']}"
    return (
        f"{name:<12} coverage {_signed(delta['coverage_mean'], '+.2f')}  facts {_points(delta['fact_pass_rate'])}"
        f"  tokens {_signed(delta['tokens_mean'], '+.0f')}"
        f"  p50 {_signed(delta['latency_p50'], '+.0f')}ms  p90 {_signed(delta['latency_p90'], '+.0f')}ms"
    )


def compare(results: dict, baseline: dict) -> dict:
    """Deltas (run minus baseline) per expected Intent, overall, Mixed/incomplete rates and tokens per run.

    An Intent on one side only is marked `{"only_in": "run" | "baseline"}`.
    """
    per_intent: dict[str, dict] = {}
    for intent in results["per_intent"].keys() | baseline["per_intent"].keys():
        current, base = results["per_intent"].get(intent), baseline["per_intent"].get(intent)
        if current is None or base is None:
            per_intent[intent] = {"only_in": "run" if base is None else "baseline"}
        else:
            per_intent[intent] = _stats_delta(current, base)
    current_mixed, base_mixed = _mixed_rates(results["mixed"]), _mixed_rates(baseline["mixed"])
    current_types, base_types = _plan_types(results), _plan_types(baseline)
    plan_types: dict[str, dict] = {}
    for plan_type in current_types.keys() | base_types.keys():
        current, base = current_types.get(plan_type), base_types.get(plan_type)
        if current is None or base is None:
            plan_types[plan_type] = {"only_in": "run" if base is None else "baseline"}
        else:
            plan_types[plan_type] = {field: _delta(current[field], base[field]) for field in PLAN_TYPE_FIELDS}
    return {
        "per_intent": per_intent,
        "by_plan_type": plan_types,
        "overall": _stats_delta(results["overall"], baseline["overall"]),
        "mixed": {rate: _delta(current_mixed[rate], base_mixed[rate]) for rate in current_mixed},
        # Per run: totals scale with EVAL_RUNS, which may differ from the baseline's.
        "tokens_per_run": _tokens_per_run(results) - _tokens_per_run(baseline),
    }


def baseline_warnings(results: dict, baseline: dict) -> list[str]:
    """One line per like-for-like metadata field that differs from the baseline."""
    run, base = results["metadata"], baseline["metadata"]
    return [
        f"WARNING: {field} differs (run {run.get(field)}, baseline {base.get(field)}): deltas are not like-for-like"
        for field in LIKE_FOR_LIKE_FIELDS
        if run.get(field) != base.get(field)
    ]


def _signed(delta: float | None, fmt: str) -> str:
    return "-" if delta is None else format(delta, fmt)


def _points(delta: float | None) -> str:
    """A rate delta in percentage points."""
    return "-" if delta is None else f"{delta * 100:+.0f}pp"


def _delta_row(name: str, delta: dict) -> str:
    if "only_in" in delta:
        return f"{name:<12} only in {delta['only_in']}"
    judges = "  ".join(f"{judge_type} {_signed(d, '+.2f')}" for judge_type, d in sorted(delta["judges"].items()))
    return (
        f"{name:<12} routing {_points(delta['routing_pass_rate'])}  facts {_points(delta['fact_pass_rate'])}  {judges}"
    )


def format_comparison(results: dict, baseline: dict | None) -> str:
    """Deltas vs baseline (Judge Score deltas on means), with warnings when not like-for-like."""
    if baseline is None:
        return "no baseline (evals/baseline.json): run with --save-baseline to create one"
    deltas = compare(results, baseline)
    base = baseline["metadata"]
    lines = [f"vs baseline {base.get('date', '?')} ({str(base.get('commit', ''))[:7] or '?'})"]
    lines += baseline_warnings(results, baseline)
    lines.append("")
    lines += [_delta_row(intent, d) for intent, d in sorted(deltas["per_intent"].items())]
    lines += [
        _delta_row("overall", deltas["overall"]),
        "",
        f"Mixed questions {_points(deltas['mixed']['mixed_rate'])}"
        f"  incomplete {_points(deltas['mixed']['incomplete_rate'])}",
        f"tokens/run {_signed(deltas['tokens_per_run'], '+.0f')}",
        "",
        "by plan type (run minus baseline; a baseline from before Plans is all single)",
    ]
    lines += [_plan_type_delta_row(t, deltas["by_plan_type"][t]) for t in _ordered_plan_types(deltas["by_plan_type"])]
    return "\n".join(lines)


def report(
    results_path: Path,
    *,
    baseline_path: Path = BASELINE,
    save_baseline: bool = False,
    labels_path: Path | None = None,
) -> str:
    """Summary plus comparison against the baseline file; then optionally make this run the baseline.

    With `labels_path` (human labels, `scripts/calibrate.py`), the `answer` Judge's agreement with the
    labels is printed and kept in the results file as its `calibration` block.
    """
    raw = results_path.read_text(encoding="utf-8")
    results = json.loads(raw)
    if labels_path is not None:
        results["calibration"] = calibration(results, labels_path)
        raw = json.dumps(results, ensure_ascii=False, indent=2)
        results_path.write_text(raw, encoding="utf-8")
    baseline = json.loads(baseline_path.read_text(encoding="utf-8")) if baseline_path.exists() else None
    text = format_summary(results) + "\n\n" + format_comparison(results, baseline)
    if "runs" in results:
        text += "\n\n" + format_success_checks(success_checks(results, baseline))
    if labels_path is not None:
        text += "\n\ncalibration\n" + format_agreement(results["calibration"])
    if save_baseline:
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(raw, encoding="utf-8")
        text += f"\n\nbaseline saved: {display(baseline_path)}"
    return text


def main(argv: list[str] | None = None) -> int:
    from app.llm import make_chat_model
    from app.main import build_default_graph, load_default_index
    from app.settings import get_settings, warn_if_judge_not_independent

    parser = argparse.ArgumentParser(description="In-process eval runner")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--save-baseline", action="store_true", help=f"copy this run's results to {display(BASELINE)}")
    modes.add_argument("--retrieval-only", action="store_true", help="only recall@k on the Corpus index (no LLM key)")
    parser.add_argument(
        "--rejudge", type=Path, metavar="RESULTS_FILE",
        help="re-score the stored replies of a results file with the current Judges on JUDGE_MODEL (no graph)",
    )
    parser.add_argument(
        "--labels", type=Path, nargs="?", const=LABELS, metavar="LABELS_FILE",
        help=f"add the answer Judge's agreement with human labels (default {display(LABELS)})",
    )
    args = parser.parse_args(argv)
    if args.rejudge and args.retrieval_only:
        parser.error("--rejudge and --retrieval-only are exclusive")
    if args.labels and args.retrieval_only:
        parser.error("--labels and --retrieval-only are exclusive")

    logging.basicConfig(level=logging.WARNING)
    if args.rejudge:
        logging.getLogger("app.events").setLevel(logging.ERROR)
        settings = get_settings()
        warn_if_judge_not_independent(settings)
        path = rejudge(
            args.rejudge,
            judge_model=make_chat_model(settings, settings.judge_model),
            judge_model_name=settings.judge_model,
        )
        print(report(path, save_baseline=args.save_baseline, labels_path=args.labels))
        print(f"\nresults: {display(path)}")
        return 0

    index = load_default_index()
    if args.retrieval_only:
        path = run_retrieval(index)
        print(format_retrieval(json.loads(path.read_text(encoding="utf-8"))["retrieval"]))
        print(f"\nresults: {display(path)}")
        return 0

    logging.getLogger("app.events").setLevel(logging.ERROR)  # Judge lines: the results file has them
    settings = get_settings()
    warn_if_judge_not_independent(settings)
    path = run_eval(
        graph=build_default_graph(index),
        judge_model=make_chat_model(settings, settings.judge_model),
        runs=eval_runs(),
        reply_model=settings.llm_model,
        judge_model_name=settings.judge_model,
        index=index,
    )
    print(report(path, save_baseline=args.save_baseline, labels_path=args.labels))
    print(f"\nresults: {display(path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
