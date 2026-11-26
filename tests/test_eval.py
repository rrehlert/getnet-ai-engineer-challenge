import itertools
import json
from datetime import UTC, date, datetime
from typing import Any

import httpx
import openai
import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.outputs import ChatGeneration, ChatResult

from app.graph import build_graph
from scripts.eval import (
    aggregate,
    compare,
    eval_runs,
    format_comparison,
    format_summary,
    mixed_stats,
    rejudge,
    report,
    run_eval,
    success_checks,
    summarize,
    threshold_decision,
)
from tests.test_observability import coverage, grounded, verdict


def record(
    scenario="01",
    expected="knowledge",
    routing_ok=True,
    facts_ok=None,
    scores=None,
    coverage=None,
    tokens=10,
    error=None,
    intents_needed=(),
    plan_type="single",
    plan_ok=None,
    latency_ms=5,
    expected_plan_type=None,
):
    """A run record as the runner writes it; `coverage` is (intents_needed, fully_answered)."""
    verdicts = {judge_type: {"score": score, "reason": "r"} for judge_type, score in (scores or {}).items()}
    if coverage is not None:
        needed, full = coverage
        verdicts["coverage"] = {
            "score": 1.0 if full else 0.4,
            "reason": "r",
            "intents_needed": list(needed),
            "fully_answered": full,
            "missing": "" if full else "the other part",
        }
    return {
        "scenario": scenario,
        "message": f"message {scenario}",
        "expected_intent": expected,
        "intents_needed": list(intents_needed),
        "intent": None if error else expected,
        "routing_ok": routing_ok,
        "facts_ok": facts_ok,
        "missing_facts": [],
        "verdicts": verdicts,
        "tokens": tokens,
        "latency_ms": latency_ms,
        "error": error,
        "plan_type": None if error else plan_type,
        "plan_ok": plan_ok,
        "expected_plan_type": expected_plan_type,
        "replanned": False,
    }


def test_summarize_pass_rates_and_judge_mean_and_min():
    records = [
        record(routing_ok=True, facts_ok=True, scores={"route": 1.0, "answer": 0.5}, tokens=10),
        record(routing_ok=False, facts_ok=False, scores={"route": 0.0, "answer": 0.9}, tokens=20),
        record(routing_ok=True, facts_ok=True, scores={"route": 1.0}, tokens=30),
        record(routing_ok=True, facts_ok=None, tokens=40),
    ]

    stats = summarize(records)

    assert stats["runs"] == 4
    assert stats["routing_pass_rate"] == 0.75
    assert stats["fact_pass_rate"] == pytest.approx(2 / 3)  # runs without facts don't count
    assert stats["judges"]["route"] == {"mean": pytest.approx(2 / 3), "min": 0.0, "n": 3}
    assert stats["judges"]["answer"] == {"mean": pytest.approx(0.7), "min": 0.5, "n": 2}
    assert stats["tokens"] == 100


def test_summarize_counts_failed_runs_as_failures():
    records = [record(facts_ok=True), record(routing_ok=False, facts_ok=False, error="provider_unavailable", tokens=0)]

    stats = summarize(records)

    assert stats["errors"] == 1
    assert stats["routing_pass_rate"] == 0.5
    assert stats["fact_pass_rate"] == 0.5


def test_summarize_counts_missing_verdicts_per_judge_type():
    records = [
        record(scores={"route": 1.0, "answer": 1.0}, coverage=(["knowledge"], True)),
        record(scores={"route": 1.0}, coverage=(["knowledge"], True)),  # answer Judge failed
        record(scores={}),  # every Judge failed
        record(error="rate_limited"),  # graph failed: no Judges ran, nothing missing
    ]

    assert summarize(records)["judges_missing"] == {"route": 1, "answer": 2, "coverage": 1}


def test_summary_shows_missing_verdicts_only_when_some_are_missing(tmp_path):
    _, results = run_eval_with(tmp_path)
    assert "missing verdicts" not in format_summary(results)

    results["overall"]["judges_missing"]["answer"] = 2
    assert "missing verdicts: answer 2" in format_summary(results)


def test_summarize_without_facts_or_judges_reports_none():
    stats = summarize([record(facts_ok=None)])

    assert stats["fact_pass_rate"] is None
    assert stats["judges"] == {}


def test_mixed_and_incomplete_rates():
    records = [
        record(coverage=(["support", "knowledge"], False)),
        record(coverage=(["support", "knowledge"], True)),
        record(coverage=(["knowledge"], True)),
        record(coverage=(["knowledge"], True)),
        record(error="rate_limited"),  # no coverage verdict: not counted
    ]

    stats = mixed_stats(records)

    assert stats["judged"] == 4
    assert stats["mixed"] == 2
    assert stats["mixed_rate"] == 0.5
    assert stats["incomplete"] == 1
    assert stats["incomplete_rate"] == 0.5
    assert stats["decision"] == "build multi-intent Router"


def test_zero_mixed_questions_gives_zero_rates():
    stats = mixed_stats([record(coverage=(["knowledge"], True))])

    assert stats["mixed_rate"] == 0
    assert stats["incomplete_rate"] == 0
    assert stats["decision"] == "not justified"


def test_no_coverage_verdicts_gives_zero_rates():
    stats = mixed_stats([record(error="rate_limited")])

    assert (stats["judged"], stats["mixed_rate"], stats["incomplete_rate"]) == (0, 0, 0)


@pytest.mark.parametrize(
    ("mixed_rate", "incomplete_rate", "decision"),
    [
        (0.10, 0.50, "build multi-intent Router"),
        (0.30, 0.90, "build multi-intent Router"),
        (0.09, 0.90, "not justified"),
        (0.50, 0.49, "not justified"),
        (0.0, 0.0, "not justified"),
    ],
)
def test_threshold_needs_ten_percent_mixed_and_half_of_those_incomplete(mixed_rate, incomplete_rate, decision):
    assert threshold_decision(mixed_rate, incomplete_rate) == decision


def test_aggregate_groups_by_scenario_and_expected_intent():
    records = [
        record("01", "knowledge", routing_ok=True, scores={"answer": 1.0}),
        record("01", "knowledge", routing_ok=False, scores={"answer": 0.0}),
        record("02", "support", routing_ok=True, facts_ok=True, scores={"answer": 0.8}),
    ]

    result = aggregate(records)

    assert set(result["per_scenario"]) == {"01", "02"}
    assert result["per_scenario"]["01"]["routing_pass_rate"] == 0.5
    assert result["per_scenario"]["01"]["judges"]["answer"]["min"] == 0.0
    assert result["per_scenario"]["01"]["message"] == "message 01"
    assert result["per_intent"]["knowledge"]["runs"] == 2
    assert result["per_intent"]["support"]["fact_pass_rate"] == 1.0
    assert result["overall"]["runs"] == 3
    assert result["overall"]["routing_pass_rate"] == pytest.approx(2 / 3)


def test_aggregate_reports_coverage_fields_per_scenario():
    records = [
        record("05", "support", coverage=(["support", "knowledge"], False), intents_needed=["support", "knowledge"]),
        record("05", "support", coverage=(["support", "knowledge"], True), intents_needed=["support", "knowledge"]),
    ]

    fields = aggregate(records)["per_scenario"]["05"]["coverage"]

    assert fields["fully_answered_rate"] == 0.5
    assert fields["intents_needed"] == [["support", "knowledge"], ["support", "knowledge"]]
    assert fields["missing"] == ["the other part"]


def test_labelled_mixed_scenarios_report_coverage_judge_agreement():
    needed = ["support", "knowledge"]
    records = [
        record("14", "support", coverage=(["knowledge", "support"], False), intents_needed=needed),  # order ignored
        record("14", "support", coverage=(["support"], True), intents_needed=needed),
        record("14", "support", error="rate_limited", intents_needed=needed),  # unjudged: not counted
        record("01", "knowledge", coverage=(["knowledge"], True)),  # not labelled mixed
    ]

    labelled = aggregate(records)["labelled_mixed"]

    assert labelled == {
        "scenarios": {"14": {"intents_needed": needed, "judged": 2, "agreed": 1, "agreement_rate": 0.5}},
        "judged": 2,
        "agreed": 1,
        "agreement_rate": 0.5,
    }


# --- Runner: fake graph and fake Judge model, no real LLM calls ---

NOW = datetime(2026, 11, 11, 20, 30, 5, tzinfo=UTC)


def dataset(tmp_path):
    path = tmp_path / "scenarios.json"
    path.write_text(
        json.dumps(
            {
                "scenarios": [
                    {"message": "What is Get Smart?", "user_id": "cliente1988", "intent": "knowledge", "facts": [["touchscreen"]]},
                    {"message": "Caixa 1 offline, how to set Wi-Fi?", "user_id": "cliente2024", "intent": "support",
                     "intents_needed": ["support", "knowledge"], "plan_type": "dependent"},
                ]
            }
        )
    )
    return path


def router(state):
    intent = "knowledge" if "Get Smart" in state["message"] else "support"
    return {"intent": intent, "steps": ["router"], "tokens": 3}


def knowledge(state):
    return {"answer": "Get Smart has a touchscreen.", "steps": ["knowledge"], "tokens": 10,
            "evidence": [{"tool": "search_corpus", "content": "Get Smart: touchscreen"}]}


def support(state):
    return {"answer": f"Terminal of {state['user_id']} is offline.", "steps": ["support"], "tokens": 20}


class SchemaJudgeModel(GenericFakeChatModel):
    """Answers each Judge with the schema it asks for: route 1.0; `answer` 0.5, as a claim checklist
    or a plain `Verdict` (escalated, anonymous login, unsupported); coverage incomplete at 0.4."""

    messages: Any = iter(())
    asked_for: str = ""  # the schema name of the Judge being answered

    def bind_tools(self, tools, **kw):
        [schema] = tools
        return self.model_copy(update={"asked_for": schema.__name__})

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.asked_for == "Verdict":
            message = verdict(1.0) if "judge the Router" in messages[0].content else verdict(0.5)
        elif self.asked_for == "ClaimsVerdict":
            message = grounded(0.5)
        else:
            message = coverage(["support", "knowledge"], False, "Wi-Fi steps", 0.4)
        return ChatResult(generations=[ChatGeneration(message=message)])


def judge_model():
    return SchemaJudgeModel()


def run_eval_with(tmp_path, graph=None, runs=2, **kwargs):
    path = run_eval(
        dataset(tmp_path),
        graph=graph or build_graph(router, knowledge, support),
        judge_model=judge_model(),
        runs=runs,
        out_dir=tmp_path / "results",
        reply_model="openai:reply",
        judge_model_name="openai:judge",
        now=NOW,
        **kwargs,
    )
    return path, json.loads(path.read_text())



def test_runner_writes_timestamped_results_file_with_metadata(tmp_path):
    path, results = run_eval_with(tmp_path)

    assert path == tmp_path / "results" / "20261111T203005Z.json"
    meta = results["metadata"]
    assert meta["reply_model"] == "openai:reply"
    assert meta["judge_model"] == "openai:judge"
    assert meta["eval_runs"] == 2
    assert meta["date"] == "2026-11-11T20:30:05+00:00"
    assert len(meta["dataset_sha256"]) == 64
    assert isinstance(meta["commit"], str) and isinstance(meta["dirty"], bool)
    assert set(results) >= {"metadata", "runs", "per_scenario", "per_intent", "overall", "mixed", "labelled_mixed", "tokens"}


def test_runner_records_each_run_with_checks_and_verdicts(tmp_path):
    _, results = run_eval_with(tmp_path)

    first = results["runs"][0]
    assert first["index"] == 1
    assert first["intent"] == "knowledge"
    assert first["routing_ok"] is True and first["facts_ok"] is True
    assert first["verdicts"]["route"]["score"] == 1.0
    assert first["verdicts"]["coverage"]["intents_needed"] == ["support", "knowledge"]
    assert first["error"] is None and isinstance(first["latency_ms"], int)
    [mixed] = [s for s in results["per_scenario"].values() if s["expected_intent"] == "support"]
    assert mixed["routing_pass_rate"] == 0.0  # a one-Step Plan (`support`) misses `knowledge`
    assert results["labelled_mixed"]["agreement_rate"] == 1.0


def test_logged_in_scenarios_pass_user_id_into_graph_state(tmp_path):
    _, results = run_eval_with(tmp_path, runs=1)

    assert results["runs"][1]["answer"] == "Terminal of cliente2024 is offline."


def test_anonymous_scenarios_run_without_a_merchant(tmp_path):
    from app.graph import LOGIN_REPLY

    path = tmp_path / "scenarios.json"
    path.write_text(json.dumps({"scenarios": [
        {"message": "When is my deposit?", "user_id": None, "intent": "support", "facts": [["faça login"], ["log in"]]},
        {"message": "What is Get Smart?", "user_id": None, "intent": "knowledge"},
    ]}))
    seen = []

    def spy_support(state):
        seen.append(state)
        return support(state)

    results = json.loads(run_eval(
        path, graph=build_graph(router, knowledge, spy_support), judge_model=judge_model(), runs=1,
        out_dir=tmp_path / "results", reply_model="r", judge_model_name="j", now=NOW,
    ).read_text())

    account, product = results["runs"]
    assert account["answer"] == LOGIN_REPLY
    assert account["routing_ok"] is True and account["facts_ok"] is True
    assert product["answer"] == "Get Smart has a touchscreen."
    assert seen == []


def test_eval_runs_respected(tmp_path):
    _, results = run_eval_with(tmp_path, runs=3)

    assert [r["index"] for r in results["runs"]] == [1, 1, 1, 2, 2, 2]
    assert [r["run"] for r in results["runs"][:3]] == [1, 2, 3]


def test_token_totals_summed_from_graph_tokens(tmp_path):
    _, results = run_eval_with(tmp_path, runs=2)

    assert [r["tokens"] for r in results["runs"]] == [13, 13, 23, 23]
    assert results["tokens"]["total"] == 72
    assert results["per_intent"]["support"]["tokens"] == 46


def test_failing_run_is_recorded_not_fatal(tmp_path):
    calls = itertools.count()

    def flaky_router(state):
        if next(calls) == 0:
            raise openai.APITimeoutError(request=httpx.Request("POST", "https://llm.example"))
        return router(state)

    _, results = run_eval_with(tmp_path, graph=build_graph(flaky_router, knowledge, support), runs=2)

    failed, ok = results["runs"][0], results["runs"][1]
    assert failed["error"] == "provider_unavailable"
    assert failed["routing_ok"] is False and failed["facts_ok"] is False and failed["verdicts"] == {}
    assert ok["error"] is None
    assert results["overall"]["errors"] == 1
    assert len(results["runs"]) == 4


def test_scenario_ids_survive_reordering_the_dataset(tmp_path):
    _, results = run_eval_with(tmp_path, runs=1)
    path = tmp_path / "scenarios.json"
    data = json.loads(path.read_text())
    data["scenarios"].reverse()
    path.write_text(json.dumps(data))
    reordered = json.loads(
        run_eval(path, graph=build_graph(router, knowledge, support), judge_model=judge_model(), runs=1,
                 out_dir=tmp_path / "other", reply_model="r", judge_model_name="j", now=NOW).read_text()
    )

    ids = {r["message"]: r["scenario"] for r in results["runs"]}
    assert len(set(ids.values())) == 2
    assert {r["message"]: r["scenario"] for r in reordered["runs"]} == ids


def test_eval_runs_defaults_to_three_and_reads_env():
    assert eval_runs({}) == 3
    assert eval_runs({"EVAL_RUNS": "5"}) == 5
    with pytest.raises(ValueError):
        eval_runs({"EVAL_RUNS": "0"})


def test_summary_shows_intents_overall_threshold_and_tokens(tmp_path):
    _, results = run_eval_with(tmp_path)

    summary = format_summary(results)

    assert "knowledge" in summary and "support" in summary and "overall" in summary
    assert "build multi-intent Router" in summary
    assert "72" in summary


# --- Baseline comparison ---


def results_of(records, **metadata):
    meta = {"reply_model": "openai:reply", "judge_model": "openai:judge", "dataset_sha256": "abc"} | metadata
    aggregates = aggregate(records)
    return {"metadata": meta, **aggregates, "tokens": {"total": aggregates["overall"]["tokens"]}, "runs": records}


def test_compare_reports_improvements_and_regressions():
    baseline = results_of([
        record(expected="knowledge", routing_ok=False, facts_ok=False, scores={"answer": 0.5}, tokens=100),
        record(expected="knowledge", routing_ok=True, facts_ok=True, scores={"answer": 0.7}, tokens=100),
    ])
    current = results_of([
        record(expected="knowledge", routing_ok=True, facts_ok=True, scores={"answer": 0.4}, tokens=150),
        record(expected="knowledge", routing_ok=True, facts_ok=True, scores={"answer": 0.4}, tokens=150),
    ])

    deltas = compare(current, baseline)

    knowledge = deltas["per_intent"]["knowledge"]
    assert knowledge["routing_pass_rate"] == pytest.approx(0.5)
    assert knowledge["fact_pass_rate"] == pytest.approx(0.5)
    assert knowledge["judges"]["answer"] == pytest.approx(-0.2)
    assert deltas["overall"]["judges"]["answer"] == pytest.approx(-0.2)
    assert deltas["tokens_per_run"] == 50


def test_compare_mixed_and_incomplete_rates():
    baseline = results_of([record(coverage=(["support"], True)), record(coverage=(["support", "knowledge"], True))])
    current = results_of([record(coverage=(["support", "knowledge"], False)), record(coverage=(["support", "knowledge"], True))])

    deltas = compare(current, baseline)

    assert deltas["mixed"]["mixed_rate"] == pytest.approx(0.5)
    assert deltas["mixed"]["incomplete_rate"] == pytest.approx(0.5)


def test_compare_tokens_per_run_so_run_counts_can_differ():
    baseline = results_of([record(tokens=100)] * 3)
    current = results_of([record(tokens=100)])

    assert compare(current, baseline)["tokens_per_run"] == 0


def test_compare_incomplete_rate_is_none_when_a_side_has_no_mixed_questions():
    baseline = results_of([record(coverage=(["support"], True))])
    current = results_of([record(coverage=(["support", "knowledge"], False))])

    deltas = compare(current, baseline)

    assert deltas["mixed"]["mixed_rate"] == 1.0
    assert deltas["mixed"]["incomplete_rate"] is None


def test_compare_marks_intents_and_judge_types_present_on_one_side_only():
    baseline = results_of([record(expected="knowledge", scores={"route": 1.0}), record(expected="support")])
    current = results_of([record(expected="knowledge", scores={"answer": 1.0}), record(expected="general")])

    deltas = compare(current, baseline)

    assert deltas["per_intent"]["general"] == {"only_in": "run"}
    assert deltas["per_intent"]["support"] == {"only_in": "baseline"}
    assert deltas["per_intent"]["knowledge"]["judges"] == {"route": None, "answer": None}


def test_compare_fact_rate_is_none_when_either_side_has_no_facts():
    deltas = compare(results_of([record(facts_ok=True)]), results_of([record(facts_ok=None)]))

    assert deltas["overall"]["fact_pass_rate"] is None


def test_comparison_shows_signed_deltas():
    baseline = results_of([record(routing_ok=False, scores={"answer": 0.5}, tokens=100)])
    current = results_of([record(routing_ok=True, scores={"answer": 0.3}, tokens=90)])

    text = format_comparison(current, baseline)

    assert "routing +100pp" in text
    assert "answer -0.20" in text
    assert "tokens/run -10" in text
    assert "not like-for-like" not in text


@pytest.mark.parametrize("field", ["judge_model", "reply_model", "dataset_sha256"])
def test_comparison_warns_when_baseline_differs_in_models_or_dataset(field):
    baseline = results_of([record()])
    current = results_of([record()], **{field: "other"})

    text = format_comparison(current, baseline)

    assert f"WARNING: {field} differs" in text
    assert "not like-for-like" in text


def test_comparison_without_baseline_prints_note():
    text = format_comparison(results_of([record()]), None)

    assert "no baseline" in text


def test_report_without_baseline_file_prints_summary_and_note(tmp_path):
    path, _ = run_eval_with(tmp_path)

    text = report(path, baseline_path=tmp_path / "baseline.json")

    assert "overall" in text and "no baseline" in text
    assert not (tmp_path / "baseline.json").exists()


def test_report_compares_against_baseline_file(tmp_path):
    path, _ = run_eval_with(tmp_path)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")

    text = report(path, baseline_path=baseline)

    assert "vs baseline" in text and "routing +0pp" in text


def test_save_baseline_copies_the_results_file(tmp_path):
    path, _ = run_eval_with(tmp_path)
    baseline = tmp_path / "evals" / "baseline.json"

    text = report(path, baseline_path=baseline, save_baseline=True)

    assert baseline.read_text(encoding="utf-8") == path.read_text(encoding="utf-8")
    assert "baseline saved" in text


def test_report_with_labels_adds_a_calibration_block(tmp_path):
    path, _ = run_eval_with(tmp_path)
    runs = json.loads(path.read_text(encoding="utf-8"))["runs"]
    labels = tmp_path / "labels.jsonl"
    labels.write_text(
        "".join(
            json.dumps({"id": f"{r['scenario']}.{r['run']}", "labeller": "ana", "grounded": "pass", "score": 1,
                        "unsupported_claims": [], "note": ""}) + "\n"
            for r in runs
            if r["error"] is None
        ),
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"

    text = report(path, baseline_path=baseline, labels_path=labels, save_baseline=True)

    assert "calibration" in text and "raw agreement" in text
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["calibration"]["labeller"] == "ana"
    assert saved["calibration"]["items"] == sum(r["error"] is None for r in runs)
    assert json.loads(baseline.read_text(encoding="utf-8"))["calibration"] == saved["calibration"]


def test_report_without_labels_has_no_calibration_block(tmp_path):
    path, _ = run_eval_with(tmp_path)
    text = report(path, baseline_path=tmp_path / "baseline.json")
    assert "calibration" not in text
    assert "calibration" not in json.loads(path.read_text(encoding="utf-8"))


def test_eval_checks_the_agent_and_judges_escalations_with_the_brief(tmp_path, monkeypatch):
    import scripts.eval as eval_module

    path = tmp_path / "scenarios.json"
    path.write_text(json.dumps({"scenarios": [
        {"message": "I want to talk to a person", "user_id": "cliente1988", "intent": "human", "agent": "escalator"},
        {"message": "I want to talk to a person", "user_id": None, "intent": "human", "agent": "router"},
    ]}))
    seen = []
    real = eval_module.run_judges

    def spy(model, **kwargs):
        seen.append(kwargs)
        return real(model, **kwargs)

    monkeypatch.setattr(eval_module, "run_judges", spy)

    def human_router(state):
        return {"intent": "human", "steps": ["router"], "tokens": 1}

    results = json.loads(run_eval(
        path, graph=build_graph(human_router, knowledge, support), judge_model=judge_model(), runs=1,
        out_dir=tmp_path / "results", reply_model="r", judge_model_name="j", now=NOW,
    ).read_text())

    merchant, anonymous = results["runs"]
    assert merchant["agent"] == "escalator" and merchant["routing_ok"] is True
    assert anonymous["agent"] == "router" and anonymous["routing_ok"] is True
    assert seen[0]["handoff"] is not None
    assert seen[1]["handoff"] is None
    # Both are judged with a plain Verdict (Handoff Brief; login reply): no verdict goes missing.
    assert merchant["verdicts"]["answer"] == anonymous["verdicts"]["answer"] == {"score": 0.5, "reason": "r"}
    assert results["overall"]["judges_missing"] == {"route": 0, "answer": 0, "coverage": 0}


# --- Orchestration: Plans in records, plan accuracy, plan-type breakdown, thresholds ---

DEPENDENT_PLAN = [
    {"id": 1, "agent": "support", "sub_question": "Why is Caixa 1 offline?", "depends_on": []},
    {"id": 2, "agent": "knowledge", "sub_question": "Wi-Fi setup on that model", "depends_on": [1]},
]


class PlanGraph:
    """A graph result as the orchestrating graph returns it (Plan, plan type, Replan flag)."""

    def invoke(self, state):
        if "Get Smart" in state["message"]:  # an older-shape result: no Plan at all
            return {"intent": "knowledge", "answer": "Get Smart has a touchscreen.", "tokens": 5}
        return {"intent": "support", "answer": "Offline; Wi-Fi steps.", "tokens": 50,
                "plan": DEPENDENT_PLAN, "plan_type": "dependent", "replanned": True}


def test_runner_records_plan_plan_type_and_replanned(tmp_path):
    _, results = run_eval_with(tmp_path, graph=PlanGraph(), runs=1)

    single, mixed = results["runs"]
    assert mixed["plan"] == DEPENDENT_PLAN
    assert mixed["plan_type"] == "dependent" and mixed["replanned"] is True
    assert mixed["routing_ok"] is True and mixed["plan_ok"] is True
    assert single["plan"] == [{"id": 1, "agent": "knowledge", "sub_question": "", "depends_on": []}]
    assert single["plan_type"] == "single" and single["replanned"] is False
    assert single["plan_ok"] is None
    assert mixed["expected_plan_type"] == "dependent" and single["expected_plan_type"] is None
    assert results["plan_accuracy"]["plan_type_correct"] == 1


def test_runner_passes_the_plan_to_the_judges(tmp_path, monkeypatch):
    import scripts.eval as eval_module

    seen = []
    real = eval_module.run_judges

    def spy(model, **kwargs):
        seen.append(kwargs)
        return real(model, **kwargs)

    monkeypatch.setattr(eval_module, "run_judges", spy)

    run_eval_with(tmp_path, graph=PlanGraph(), runs=1)

    assert seen[1]["plan"] == DEPENDENT_PLAN
    assert [s["agent"] for s in seen[0]["plan"]] == ["knowledge"]


def test_plan_accuracy_overall_and_per_labelled_scenario():
    needed = ["support", "knowledge"]
    records = [
        record("14", "support", intents_needed=needed, plan_ok=True, plan_type="parallel"),
        record("14", "support", intents_needed=needed, plan_ok=False),
        record("15", "support", intents_needed=needed, plan_ok=True, plan_type="dependent"),
        record("15", "support", intents_needed=needed, error="rate_limited"),  # failed: counts as wrong
        record("01", "knowledge"),  # not labelled: left out
    ]

    accuracy = aggregate(records)["plan_accuracy"]

    assert {sid: (s["runs"], s["correct"], s["rate"]) for sid, s in accuracy["scenarios"].items()} == {
        "14": (2, 1, 0.5),
        "15": (2, 1, 0.5),
    }
    assert (accuracy["runs"], accuracy["correct"], accuracy["rate"]) == (4, 2, 0.5)


def test_plan_accuracy_with_plan_type_needs_the_agent_set_and_the_labelled_shape():
    def run(plan_ok, plan_type, expected):
        return record("14", "support", intents_needed=NEEDED, plan_ok=plan_ok, plan_type=plan_type,
                      expected_plan_type=expected)

    records = [
        run(True, "parallel", "parallel"),  # right set, right shape
        run(True, "dependent", "parallel"),  # right set, serial for nothing: wrong with type
        run(False, "parallel", "parallel"),  # wrong set: wrong both ways
        record("23", "support", intents_needed=NEEDED, plan_ok=True, plan_type="dependent",
               expected_plan_type="dependent"),
        record("15", "support", intents_needed=NEEDED, plan_ok=True, plan_type="dependent"),  # unlabelled shape
    ]

    accuracy = aggregate(records)["plan_accuracy"]

    assert (accuracy["correct"], accuracy["rate"]) == (4, 0.8)  # sets only, as before
    assert (accuracy["plan_type_correct"], accuracy["plan_type_rate"]) == (3, 0.6)  # sets + plan type
    assert accuracy["scenarios"]["14"]["correct"] == 2 and accuracy["scenarios"]["14"]["plan_type_correct"] == 1
    assert accuracy["scenarios"]["15"]["plan_type_correct"] == 1  # no label: the set alone decides


def test_plan_accuracy_with_plan_type_for_records_from_before_the_label_equals_sets_only():
    old = record("14", "support", intents_needed=NEEDED, plan_ok=True, plan_type="dependent")
    del old["expected_plan_type"]

    accuracy = aggregate([old])["plan_accuracy"]

    assert accuracy["plan_type_correct"] == accuracy["correct"] == 1


def test_a_results_file_with_the_older_typed_correct_key_still_reads():
    rec = record("14", "support", intents_needed=NEEDED, plan_ok=True, plan_type="dependent",
                 expected_plan_type="parallel")
    results = results_of([rec])
    results["plan_accuracy"] = {"runs": 1, "correct": 1, "rate": 1.0, "typed_correct": 0, "typed_rate": 0.0,
                                "scenarios": {}}

    text = format_summary(results)

    assert "with plan type 0/1 = 0%" in text  # recomputed from the runs


def test_breakdown_by_plan_type():
    records = [
        record("01", tokens=10, latency_ms=100, facts_ok=True, coverage=(["knowledge"], True)),
        record("02", tokens=20, latency_ms=200, facts_ok=False, coverage=(["support"], False)),
        record("03", tokens=30, latency_ms=300),
        record("14", "support", plan_type="dependent", tokens=100, latency_ms=1000, facts_ok=True),
        record("14", "support", error="rate_limited"),  # no Plan: counted in errors, not a plan type
    ]

    by_type = aggregate(records)["by_plan_type"]

    assert set(by_type) == {"single", "dependent"}
    single = by_type["single"]
    assert single["runs"] == 3
    assert single["coverage_mean"] == pytest.approx(0.7)  # 1.0 and 0.4
    assert single["fact_pass_rate"] == 0.5
    assert single["tokens_mean"] == 20
    assert single["latency_p50"] == 200 and single["latency_p90"] == 300
    assert by_type["dependent"]["coverage_mean"] is None and by_type["dependent"]["fact_pass_rate"] == 1.0


def checks_by_name(results, baseline):
    return {c["name"]: c for c in success_checks(results, baseline)}


NEEDED = ["support", "knowledge"]


def orchestration_run(single_facts, single_routing=True, plan_ok=True, full=False):
    """Two single-intent runs (facts as given) and one labelled Mixed run."""
    return [
        record("01", facts_ok=single_facts[0], routing_ok=single_routing),
        record("02", facts_ok=single_facts[1]),
        record("14", "support", intents_needed=NEEDED, plan_ok=plan_ok, coverage=(NEEDED, full)),
    ]


def test_success_thresholds_pass():
    results = results_of(orchestration_run([True, False], full=True))
    baseline = results_of(orchestration_run([True, True]))  # baseline facts 100%, run 50%: -50pp

    checks = checks_by_name(results, results)

    assert checks["mixed incomplete"]["value"] == 0 and checks["mixed incomplete"]["passed"] is True
    assert checks["single-Step facts"]["passed"] is True  # equal to itself
    assert checks["single-Step routing"]["passed"] is True
    assert checks["plan accuracy"]["value"] == 1.0 and checks["plan accuracy"]["passed"] is True
    assert checks_by_name(results, baseline)["single-Step facts"]["passed"] is False


def test_success_thresholds_fail():
    results = results_of(orchestration_run([True, True], single_routing=False, plan_ok=False, full=False))

    checks = checks_by_name(results, None)

    assert checks["mixed incomplete"]["value"] == 1.0 and checks["mixed incomplete"]["passed"] is False
    assert checks["single-Step routing"]["value"] == 0.5 and checks["single-Step routing"]["passed"] is False
    assert checks["plan accuracy"]["passed"] is False
    assert checks["single-Step facts"]["passed"] is None  # no baseline to compare with


def test_single_step_facts_threshold_is_five_points_below_baseline():
    def run(facts):
        return results_of([record(f"{i:02d}", facts_ok=f) for i, f in enumerate(facts)])

    twenty = [True] * 20
    nineteen = [True] * 19 + [False]  # 95%: exactly -5pp
    eighteen = [True] * 18 + [False] * 2

    assert checks_by_name(run(nineteen), run(twenty))["single-Step facts"]["passed"] is True
    assert checks_by_name(run(eighteen), run(twenty))["single-Step facts"]["passed"] is False


def test_single_step_facts_compare_only_scenarios_on_both_sides():
    results = results_of([record("01", facts_ok=True)])
    baseline = results_of([record("01", facts_ok=True), record("99", facts_ok=False)])  # 99 dropped since

    check = checks_by_name(results, baseline)["single-Step facts"]

    assert check["baseline"] == 1.0 and check["passed"] is True


def test_summary_shows_plan_accuracy_and_plan_types():
    results = results_of([
        record("01", tokens=10, latency_ms=100, facts_ok=True),
        record("14", "support", intents_needed=NEEDED, plan_ok=True, plan_type="dependent", tokens=90, latency_ms=900,
               expected_plan_type="parallel"),
        record("14", "support", intents_needed=NEEDED, plan_ok=False, plan_type="dependent", tokens=110, latency_ms=1100,
               expected_plan_type="parallel"),
    ])
    results["per_scenario"]["14"]["message"] = "Caixa 1 is offline: how do I set up Wi-Fi on that model?"

    summary = format_summary(results)

    assert "plan accuracy 1/2 = 50%" in summary  # sets only: the old number
    assert "with plan type 0/2 = 0%" in summary
    assert "14 1/2 = 50%  with type 0/2 = 0%" in summary and "Caixa 1 is offline" in summary
    [dependent] = [line for line in summary.splitlines() if line.startswith("dependent")]
    assert "runs   2" in dependent and "tokens 100" in dependent
    assert "p50 900ms" in dependent and "p90 1100ms" in dependent
    assert any(line.startswith("single") for line in summary.splitlines())


def test_comparison_shows_plan_type_deltas_and_old_baselines_are_single():
    old = record("01", tokens=100, latency_ms=1000, facts_ok=False)
    del old["plan_type"], old["plan_ok"], old["replanned"]  # a baseline from before Plans
    baseline = results_of([old])
    del baseline["by_plan_type"]
    current = results_of([
        record("01", tokens=120, latency_ms=800, facts_ok=True),
        record("14", "support", intents_needed=NEEDED, plan_type="parallel"),
    ])

    text = format_comparison(current, baseline)

    [single] = [line for line in text.splitlines() if line.startswith("single")]
    assert "facts +100pp" in single and "tokens +20" in single and "p50 -200ms" in single
    assert any(line.startswith("parallel") and "only in run" in line for line in text.splitlines())


def test_report_prints_success_thresholds_with_pass_fail(tmp_path):
    path, _ = run_eval_with(tmp_path, graph=PlanGraph())
    baseline = tmp_path / "baseline.json"
    baseline.write_text(path.read_text(encoding="utf-8"), encoding="utf-8")

    text = report(path, baseline_path=baseline)

    lines = text.splitlines()
    assert "success thresholds" in text
    assert any("mixed incomplete" in line and "≤40%" in line and "FAIL" in line for line in lines)  # 1/1 incomplete
    assert any("single-Step facts" in line and "PASS" in line for line in lines)
    assert any("single-Step routing" in line and "PASS" in line for line in lines)
    assert any("plan accuracy" in line and "≥90%" in line and "PASS" in line for line in lines)


# --- Records keep Evidence; re-judge mode ---


class EvidenceGraph:
    """A graph result with Evidence over the Judge cap, Sources and a Handoff Brief."""

    def invoke(self, state):
        if "Get Smart" in state["message"]:
            return {"intent": "knowledge", "answer": "Get Smart has a touchscreen.", "tokens": 5,
                    "sources": ["https://getnet.example/smart"],
                    "evidence": [{"tool": "search_corpus", "content": "x" * 7000}]}
        return {"intent": "support", "answer": "Offline.", "tokens": 5,
                "evidence": [{"tool": "get_terminals", "content": "Caixa 1 offline"}],
                "handoff": {"summary": "terminal offline"}}


def test_records_keep_evidence_sources_today_and_truncation(tmp_path):
    _, results = run_eval_with(tmp_path, graph=EvidenceGraph(), runs=1, today=lambda: date(2026, 11, 11))

    product, account = results["runs"]
    assert product["evidence"] == [{"tool": "search_corpus", "content": "x" * 7000}]  # uncapped
    assert product["sources"] == ["https://getnet.example/smart"]
    assert product["user_id"] == "cliente1988" and product["handoff"] is None
    assert product["today"] == "2026-11-11"
    assert product["evidence_chars"] > 7000 and product["evidence_truncated"] is True
    assert account["handoff"] == {"summary": "terminal offline"}
    assert account["evidence_chars"] < 100 and account["evidence_truncated"] is False


def test_the_graph_gets_the_recorded_date_called_once_per_run(tmp_path):
    seen = []
    days = iter([date(2026, 11, 11), date(2026, 11, 12)])

    class DateGraph:
        def invoke(self, state):
            seen.append(state["today"])
            return {"intent": "knowledge", "answer": "a", "tokens": 1}

    _, results = run_eval_with(tmp_path, graph=DateGraph(), runs=1, today=lambda: next(days))

    assert seen == [date(2026, 11, 11), date(2026, 11, 12)]
    assert [r["today"] for r in results["runs"]] == ["2026-11-11", "2026-11-12"]


class TwoStepEvidenceGraph:
    """Two Steps of 5000 characters of Evidence each: over 6000 in total, under the per-Step cap."""

    def invoke(self, state):
        return {"intent": "support", "answer": "Offline; set up Wi-Fi in Settings.", "tokens": 5,
                "evidence": [{"tool": "get_terminals", "content": "a" * 5000, "step": 1},
                             {"tool": "search_corpus", "content": "b" * 5000, "step": 2}]}


def test_evidence_truncated_follows_the_per_step_cap(tmp_path):
    _, results = run_eval_with(tmp_path, graph=TwoStepEvidenceGraph(), runs=1)

    record = results["runs"][0]
    assert record["evidence_chars"] > 10000
    assert record["evidence_truncated"] is False
    assert record["evidence"][1]["step"] == 2  # the Step id is kept for `--rejudge`


def test_metadata_carries_the_judge_prompt_hash_which_changes_with_a_rubric(tmp_path, monkeypatch):
    import app.judge as judge_module

    _, results = run_eval_with(tmp_path, runs=1)
    before = results["metadata"]["judge_prompt_sha256"]
    monkeypatch.setitem(judge_module.ANSWER_RUBRICS, "knowledge", "A different rubric.")

    assert len(before) == 64
    assert judge_module.judge_prompt_sha256() != before


def test_comparison_warns_when_the_judge_prompts_differ():
    text = format_comparison(results_of([record()], judge_prompt_sha256="new"), results_of([record()]))

    assert "WARNING: judge_prompt_sha256 differs" in text


def stored(scenario, answer, *, error=None, scores=None, **inputs):
    """A record as a results file stores it, with the Judges' inputs."""
    return record(scenario, scores=scores or {"route": 0.1, "answer": 0.1}, error=error) | {
        "index": 1, "run": 1, "answer": None if error else answer, "plan": None, "user_id": "cliente1988", "sources": [],
        "evidence": [], "evidence_chars": 0, "evidence_truncated": False, "handoff": None, "today": "2026-11-11",
        **inputs,
    }


def results_file(tmp_path, records):
    results = results_of(records, judge_prompt_sha256="old", eval_runs=1)
    results["retrieval"] = {"recall_at_4": 0.9}
    path = tmp_path / "20261110T000000Z.json"
    path.write_text(json.dumps(results))
    return path


def test_rejudge_rescores_stored_replies_without_the_graph(tmp_path, monkeypatch):
    import scripts.eval as eval_module

    seen = []
    real = eval_module.run_judges

    def spy(model, **kwargs):
        seen.append(kwargs)
        return real(model, **kwargs)

    monkeypatch.setattr(eval_module, "run_judges", spy)
    evidence = [{"tool": "search_corpus", "content": "Get Smart: touchscreen"}]
    source = results_file(tmp_path, [
        stored("01", "Get Smart has a touchscreen.", evidence=evidence, sources=["s1"], plan=DEPENDENT_PLAN),
        stored("02", None, error="rate_limited", scores={}),
    ])

    path = rejudge(source, judge_model=judge_model(), judge_model_name="openai:judge2",
                   out_dir=tmp_path / "results", now=NOW)

    results = json.loads(path.read_text())
    answered, failed = results["runs"]
    assert answered["verdicts"]["route"]["score"] == 1.0 and answered["verdicts"]["answer"]["score"] == 0.5
    assert answered["verdicts"]["coverage"]["fully_answered"] is False
    assert failed["verdicts"] == {} and failed["error"] == "rate_limited"
    [inputs] = seen  # the failed run is not judged
    assert inputs["evidence"] == evidence and inputs["sources"] == ["s1"] and inputs["plan"] == DEPENDENT_PLAN
    assert inputs["message"] == "message 01" and inputs["user_id"] == "cliente1988"
    assert results["overall"]["judges"]["route"]["mean"] == 1.0  # aggregates recomputed
    meta = results["metadata"]
    assert meta["rejudged_from"] == str(source)
    assert meta["judge_model"] == "openai:judge2" and meta["judge_prompt_sha256"] != "old"
    assert meta["reply_model"] == "openai:reply" and meta["dataset_sha256"] == "abc"
    assert results["retrieval"] == {"recall_at_4": 0.9}
    assert path == tmp_path / "results" / "20261111T203005Z.json"


def test_rejudge_refuses_a_results_file_without_stored_evidence(tmp_path):
    old = record("01", scores={"route": 1.0}) | {"answer": "a", "plan": None}
    source = results_file(tmp_path, [old])

    with pytest.raises(ValueError, match="Evidence"):
        rejudge(source, judge_model=judge_model(), judge_model_name="j", out_dir=tmp_path / "results", now=NOW)


def test_rejudge_recomputes_evidence_size_and_truncation_with_the_current_caps(tmp_path, monkeypatch):
    import app.judge as judge_module

    monkeypatch.setattr(judge_module, "EVIDENCE_CAP", 100)
    evidence = [{"tool": "search_corpus", "content": "x" * 500}]
    # Stored under older, larger caps: not truncated then.
    source = results_file(tmp_path, [stored("01", "Get Smart has a touchscreen.", evidence=evidence,
                                            evidence_chars=1, evidence_truncated=False)])

    path = rejudge(source, judge_model=judge_model(), judge_model_name="j", out_dir=tmp_path / "results", now=NOW)

    [rejudged] = json.loads(path.read_text())["runs"]
    assert rejudged["evidence_chars"] > 500
    assert rejudged["evidence_truncated"] is True
