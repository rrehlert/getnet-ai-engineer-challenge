"""The Replan on a fake structured model: the Router Agent's second call, for the gaps only,
returning new Steps through the same `Plan` schema and repair rules."""

from langchain_core.messages import HumanMessage, SystemMessage

from app.router import Plan, Step, make_replanner
from tests.test_router import FakeStructuredModel


def result(agent, sub_question, answer):
    return {"agent": agent, "sub_question": sub_question, "answer": answer, "sources": [], "evidence": [],
            "escalation_reason": "", "steps": [], "tokens": 0}


STATE = {
    "message": "Why is Caixa 1 offline, and how do I set up Wi-Fi?",
    "user_id": "cliente1988",
    "plan": [
        {"id": 1, "agent": "support", "sub_question": "Why is Caixa 1 offline?", "depends_on": []},
        {"id": 2, "agent": "knowledge", "sub_question": "How do I set up Wi-Fi?", "depends_on": []},
    ],
    "step_results": {
        1: result("support", "Why is Caixa 1 offline?", "No signal since yesterday."),
        2: result("knowledge", "How do I set up Wi-Fi?", "I couldn't find that."),
    },
    "uncovered": [2],
    "answer": "No signal. Wi-Fi not found.",
    "steps": [],
    "tokens": 0,
}


def test_one_call_with_the_plan_its_results_and_the_gaps_returns_the_new_steps():
    model = FakeStructuredModel(Plan(steps=[Step(id=1, agent="knowledge", sub_question="Wi-Fi on the Get Smart?")]),
                                tokens=8)

    update = make_replanner(model)(STATE)

    assert update == {
        "plan": [{"id": 1, "agent": "knowledge", "sub_question": "Wi-Fi on the Get Smart?", "depends_on": []}],
        "steps": ["router"],
        "tokens": 8,
    }
    system, *conversation = model.seen
    assert isinstance(system, SystemMessage)
    text = system.text
    assert "How do I set up Wi-Fi?" in text and "I couldn't find that." in text
    assert "No signal since yesterday." in text
    assert "Uncovered: 2" in text
    assert "cliente1988" in text
    assert isinstance(conversation[-1], HumanMessage) and conversation[-1].text == STATE["message"]


def test_unsupported_or_human_steps_are_never_replanned(caplog):
    model = FakeStructuredModel(Plan(steps=[Step(id=1, agent="human", sub_question="a person"),
                                            Step(id=2, agent="knowledge", sub_question="Wi-Fi?")]))

    update = make_replanner(model)(STATE)

    assert [s["agent"] for s in update["plan"]] == ["knowledge"]


def test_unparseable_or_empty_output_gives_no_new_steps(caplog):
    assert make_replanner(FakeStructuredModel(parsing_error=ValueError("bad")))(STATE)["plan"] == []
    assert make_replanner(FakeStructuredModel(Plan(steps=[])))(STATE)["plan"] == []
    assert "Replan" in caplog.text


def test_the_replan_only_gets_room_for_the_steps_left_under_the_plan_limit():
    # A 2-Step Plan: the merged Plan stays at 3 Steps at most, so 1 new Step.
    model = FakeStructuredModel(Plan(steps=[Step(id=1, agent="knowledge", sub_question="Wi-Fi on the Get Smart?"),
                                            Step(id=2, agent="support", sub_question="Caixa 1 model?")]))

    update = make_replanner(model)(STATE)

    assert [s["sub_question"] for s in update["plan"]] == ["Wi-Fi on the Get Smart?"]
    system, *_ = model.seen
    assert "At most 1 new Step" in system.text
