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
