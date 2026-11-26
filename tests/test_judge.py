"""Judge inputs and rubrics (answer quality, ticket 04): Today, scope, no omission penalty."""

from datetime import date

from app.judge import JUDGES

TODAY = date(2026, 11, 26)  # a Thursday


def build(judge_type, **kw):
    args = {"message": "Quanto vendi ontem?", "intent": "support", "answer": "R$ 10,00.", "sources": [],
            "evidence": [], "user_id": "cliente1988", "today": TODAY, **kw}
    (_, system), (_, human) = JUDGES[judge_type][1](**args)
    return system, human


def test_answer_and_coverage_judges_see_today_and_resolve_relative_dates_against_it():
    for judge_type in ("answer", "coverage"):
        system, human = build(judge_type)

        assert "Today: 2026-11-26 (Thursday)" in human
        assert "Relative dates (today, yesterday) are resolved against Today." in system


def test_answer_judge_rates_only_what_the_reply_says_omissions_go_to_coverage():
    system, _ = build("answer", intent="knowledge")

    assert "Rate only correctness and grounding of what the reply says." in system
    assert "do not lower the score for omissions" in system


def test_support_rubric_requires_amounts_in_reais_only_for_money_questions():
    system, _ = build("answer", intent="support")

    assert "only when the Message asks about money (sales, deposits, fees, receivables)" in system
    assert "Otherwise the amounts rule does not apply." in system


def test_knowledge_rubric_accepts_grounded_web_answers_to_general_questions():
    system, _ = build("answer", intent="knowledge", message="Vai chover em São Paulo hoje?")

    assert "general questions (weather, exchange rates)" in system
    assert "grounded in the web_search Evidence" in system
    assert "not being about Getnet is not a fault" in system


def test_knowledge_rubric_names_picking_one_value_from_conflicting_evidence_as_a_fault():
    system, _ = build("answer", intent="knowledge")

    assert "Evidence sources conflict" in system
    assert "picks one value without saying so" in system


def test_escalation_rubric_checks_the_language_of_the_message_as_written():
    message = "I want to talk to a person"
    system, human = build("answer", intent="human", message=message, answer="I'm transferring you to an agent.",
                          handoff={"summary": "Merchant asked for a person"})

    assert "the language the Message is written in" in system
    assert f"Message: {message}" in human and "I'm transferring you to an agent." in human


def test_judge_prompt_hash_covers_the_date_rule(monkeypatch):
    import app.judge as judge_module

    before = judge_module.judge_prompt_sha256()
    monkeypatch.setattr(judge_module, "DATE_RULE", "\nA different date rule.")

    assert judge_module.judge_prompt_sha256() != before


def answer_and_coverage_inputs(model):
    """The human inputs the `answer` and `coverage` Judges were given (route, answer, coverage order)."""
    _route, answer, cov = model.seen
    return answer[-1].content, cov[-1].content


def recording_model():
    from tests.test_observability import RecordingJudgeModel, coverage, verdict

    return RecordingJudgeModel(messages=iter([verdict(0.9), verdict(0.9), coverage(["support"], True)]), seen=[])


def test_run_judges_passes_today_to_the_answer_and_coverage_judges():
    from tests.test_observability import judge_all

    model = recording_model()
    judge_all(model, today=TODAY)

    assert all("Today: 2026-11-26 (Thursday)" in text for text in answer_and_coverage_inputs(model))


def test_chat_judges_get_today_from_the_app_clock():
    from fastapi.testclient import TestClient

    from app.graph import build_graph
    from app.main import create_app
    from tests.test_auth import auth
    from tests.test_chat_api import knowledge, post, route_to, support

    model = recording_model()
    graph = build_graph(route_to("support"), knowledge, support)
    client = TestClient(create_app(graph=graph, judge_enabled=True, judge_model=model, auth=auth()))

    assert post(client).status_code == 200

    # tests.test_auth.NOW is 2026-11-11, a Wednesday.
    assert all("Today: 2026-11-11 (Wednesday)" in text for text in answer_and_coverage_inputs(model))


def test_eval_and_rejudge_judge_each_record_against_its_stored_today(tmp_path, monkeypatch):
    import json

    import scripts.eval as eval_module
    from tests.test_eval import NOW, judge_model, results_file, run_eval_with, stored

    seen = []
    real = eval_module.run_judges

    def spy(model, **kwargs):
        seen.append(kwargs)
        return real(model, **kwargs)

    monkeypatch.setattr(eval_module, "run_judges", spy)

    run_eval_with(tmp_path, runs=1, today=lambda: TODAY)
    source = results_file(tmp_path, [stored("01", "R$ 10,00 ontem.", today="2026-11-20")])
    path = eval_module.rejudge(source, judge_model=judge_model(), judge_model_name="j", out_dir=tmp_path / "r", now=NOW)

    assert {s["today"] for s in seen[:-1]} == {TODAY}
    assert seen[-1]["today"] == date(2026, 11, 20)
    assert json.loads(path.read_text())["runs"][0]["today"] == "2026-11-20"


# Ticket 05: the Evidence cap applies per Step, plus a total hard cap.

def item(step, chars, tool="search_corpus", fill="x"):
    e = {"tool": tool, "content": fill * chars}
    return e if step is None else {**e, "step": step}


def kept(text):
    """The Evidence text before the truncation marker."""
    return text.split("\n[Evidence truncated:")[0]


def test_single_step_evidence_is_cut_at_6000_characters_with_the_marker_and_no_step_header():
    from app.judge import evidence_truncated, format_evidence

    text = format_evidence([item(None, 7000)])

    assert "Step" not in text
    assert len(kept(text)) == 6000 and "[Evidence truncated:" in text
    assert evidence_truncated([item(None, 7000)]) is True
    assert evidence_truncated([item(None, 5000)]) is False


def test_each_step_gets_its_own_cap_so_a_long_step_does_not_crowd_out_the_next():
    from app.judge import evidence_truncated, format_evidence

    both_under = [item(1, 5000, fill="a"), item(2, 5000, fill="b")]
    text = format_evidence(both_under)
    # 10000 characters in total, each Step under 6000: nothing cut.
    assert "truncated" not in text and "a" * 5000 in text and "b" * 5000 in text
    assert evidence_truncated(both_under) is False

    long_first = [item(1, 9000, fill="a"), item(2, 100, fill="b")]
    step1, step2 = format_evidence(long_first).split("Step 2")
    assert "[Evidence truncated:" in step1 and "a" * 6100 not in step1
    assert "b" * 100 in step2 and "truncated" not in step2
    assert evidence_truncated(long_first) is True


def test_multi_step_evidence_is_grouped_by_step_with_a_header_per_step():
    from app.judge import format_evidence

    evidence = [item(1, 10, "get_terminals"), item(2, 10, "search_corpus"), item(1, 10, "get_sales")]
    step1, step2 = format_evidence(evidence).split("Step 2")

    assert step1.startswith("Step 1") and "get_terminals" in step1 and "get_sales" in step1
    assert "search_corpus" in step2 and "get_sales" not in step2


def test_total_cap_cuts_all_the_evidence_at_18000_characters_with_the_marker():
    from app.judge import evidence_truncated, format_evidence

    evidence = [item(i, 5900) for i in (1, 2, 3, 4)]  # a Replan can add Steps; each under its cap
    text = format_evidence(evidence)

    assert len(kept(text)) == 18000 and "[Evidence truncated:" in text
    assert evidence_truncated(evidence) is True


PLAN = [
    {"id": 1, "agent": "support", "sub_question": "Por que o Caixa 1 está offline?", "depends_on": []},
    {"id": 2, "agent": "knowledge", "sub_question": "Como configuro o Wi-Fi?", "depends_on": []},
]
PLAN_EVIDENCE = [
    {"tool": "get_terminals", "content": "Caixa 1 offline desde ontem", "step": 1},
    {"tool": "search_corpus", "content": "Wi-Fi: Menu > Configurações > Rede", "step": 2},
]


def answer_input(model):
    _route, answer, _cov = model.seen
    return answer[0].content, answer[-1].content


def test_multi_step_answer_judge_gets_the_plan_a_rubric_per_step_and_evidence_by_step():
    from app.judge import ANSWER_RUBRICS
    from tests.test_observability import judge_all

    model = recording_model()
    judge_all(model, plan=PLAN, evidence=PLAN_EVIDENCE, today=TODAY)
    system, human = answer_input(model)

    assert "Step 1 (support): " + ANSWER_RUBRICS["support"] in system
    assert "Step 2 (knowledge): " + ANSWER_RUBRICS["knowledge"] in system
    assert "Rubric for Intent" not in system
    assert "Plan:" in human and "Por que o Caixa 1 está offline?" in human and "Como configuro o Wi-Fi?" in human
    step1, step2 = human.split("Evidence: ")[1].split("Step 2:")
    assert step1.startswith("Step 1:") and "get_terminals" in step1 and "search_corpus" not in step1
    assert "search_corpus" in step2


def test_anonymous_multi_step_login_step_gets_the_login_rubric():
    from app.judge import ANONYMOUS_SUPPORT_RUBRIC, ANSWER_RUBRICS
    from tests.test_observability import judge_all

    model = recording_model()
    judge_all(model, plan=PLAN, evidence=PLAN_EVIDENCE[1:], user_id=None)
    system, _ = answer_input(model)

    assert "Step 1 (support): " + ANONYMOUS_SUPPORT_RUBRIC in system
    assert "Step 2 (knowledge): " + ANSWER_RUBRICS["knowledge"] in system


def test_single_step_answer_judge_input_has_one_rubric_and_no_plan():
    from tests.test_observability import judge_all

    model = recording_model()
    judge_all(model, plan=PLAN[:1], evidence=[{"tool": "get_terminals", "content": "Caixa 1 offline", "step": 1}])
    system, human = answer_input(model)

    assert "Rubric for Intent 'support':" in system and "Step 1 (support)" not in system
    assert "Plan:" not in human and "Step 1:" not in human


def test_judge_prompt_hash_covers_the_total_evidence_cap(monkeypatch):
    import app.judge as judge_module

    before = judge_module.judge_prompt_sha256()
    monkeypatch.setattr(judge_module, "EVIDENCE_TOTAL_CAP", 1)

    assert judge_module.judge_prompt_sha256() != before
