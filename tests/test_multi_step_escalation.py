"""Escalation across Steps (multi-intent ticket 05): a Step that escalates doesn't stop the
others; the Synthesizer answers the rest, then the Escalator hands over with every Step's
Evidence. Fake Router, specialists, Synthesizer, Critic and Escalator; no model calls."""

import pytest

from app.graph import build_graph
from app.store import Store
from tests.test_conversations import chat, client_with
from tests.test_escalation import BRIEF, TRANSFER, SpyEscalator
from tests.test_executor import FakeSynthesizer, fake_specialist, plan_route

TWO_STEPS = (("support", "Why is Caixa 1 offline?"), ("knowledge", "How do I set up Wi-Fi?"))


def escalating_support(state):
    return {
        "answer": "",
        "escalation_reason": "terminal blocked; needs a replacement",
        "evidence": [{"tool": "get_terminal_status", "content": "Caixa 1: blocked"}],
        "sources": [],
        "steps": ["support", "get_terminal_status", "escalate_to_human"],
        "tokens": 5,
    }


class FakeCritic:
    def __init__(self):
        self.seen = []

    def __call__(self, state):
        self.seen.append(state)
        return {"uncovered": [1], "steps": ["critic"]}


def graph(escalator=None, critic=None, synthesizer=None, knowledge=None, support=escalating_support):
    return build_graph(
        plan_route(*TWO_STEPS),
        knowledge or fake_specialist("knowledge"),
        support,
        escalator=escalator or SpyEscalator(),
        synthesizer=synthesizer or FakeSynthesizer("Wi-Fi: open Settings > Network."),
        critic=critic or FakeCritic(),
    )


def run(user_id="cliente1988", **kwargs):
    return graph(**kwargs).invoke(
        {"message": "Why is Caixa 1 offline, and how do I set up Wi-Fi?", "user_id": user_id, "history": []}
    )


def test_a_step_that_escalates_still_lets_the_other_answer_then_the_escalator_gets_every_steps_evidence():
    escalator, knowledge = SpyEscalator(), fake_specialist("knowledge")

    result = run(escalator=escalator, knowledge=knowledge)

    assert [c["message"] for c in knowledge.calls] == ["How do I set up Wi-Fi?"]
    [state] = escalator.states
    assert {e["tool"] for e in state["evidence"]} == {"get_terminal_status", "knowledge_tool"}
    assert state["sources"] == [{"url": "https://knowledge.example", "title": "knowledge"}]
    assert "terminal blocked; needs a replacement" in state["escalation_reason"]
    assert result["answer"] == "Wi-Fi: open Settings > Network.\n\n" + TRANSFER
    assert result["handoff"] == BRIEF
    assert result["steps"][-2:] == ["synthesizer", "escalator"]


def test_no_critic_call_when_a_step_escalated():
    critic = FakeCritic()

    run(critic=critic)

    assert critic.seen == []


def test_two_escalated_steps_give_the_escalator_both_reasons():
    def escalating_knowledge(state):
        return {"answer": "", "escalation_reason": "chargeback not in the Corpus", "steps": ["knowledge"]}

    escalator = SpyEscalator()

    run(escalator=escalator, knowledge=escalating_knowledge)

    [state] = escalator.states
    assert state["escalation_reason"] == "terminal blocked; needs a replacement; chargeback not in the Corpus"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "conversations.db")


def test_chat_stores_one_assistant_turn_with_reply_and_transfer_and_opens_a_handoff(store):
    body = chat(client_with(store, graph()), "Why is Caixa 1 offline, and how do I set up Wi-Fi?").json()

    expected = "Wi-Fi: open Settings > Network.\n\n" + TRANSFER
    assert body["answer"] == expected
    assert body["mode"] == "waiting_human"
    assert body["agent"] == "escalator"
    turns = store.turns(body["conversation_id"])
    assert [(t.role, t.content) for t in turns][1:] == [("assistant", expected)]
    [handoff] = store.handoffs(body["conversation_id"])
    assert handoff.brief == BRIEF


def test_an_anonymous_mixed_plan_never_escalates():
    escalator, critic = SpyEscalator(), FakeCritic()
    knowledge = fake_specialist("knowledge")

    def escalating_knowledge(state):
        return {**knowledge(state), "escalation_reason": "wants a person"}

    result = graph(escalator=escalator, critic=critic, knowledge=escalating_knowledge).invoke(
        {"message": "What is Pix, and what are the fees?", "user_id": None, "history": []}
    )

    assert escalator.states == []
    assert "handoff" not in result
    assert all(not r["escalation_reason"] for r in result["step_results"].values())


def test_the_escalator_agent_sees_each_steps_sub_question_and_the_reply_already_given():
    from app.escalator import make_escalator
    from tests.test_escalation import FakeStructuredModel, escalator_output

    model = FakeStructuredModel(escalator_output())
    run(escalator=make_escalator(model))

    text = "\n".join(str(m.content) for m in model.seen)
    for expected in (
        "Why is Caixa 1 offline?", "How do I set up Wi-Fi?", "Wi-Fi: open Settings > Network.",
        "terminal blocked; needs a replacement", "Caixa 1: blocked", "knowledge evidence for How do I set up Wi-Fi?",
    ):
        assert expected in text


def test_a_single_step_escalation_never_shows_the_discarded_draft_to_the_escalator_agent():
    from app.escalator import make_escalator
    from tests.test_escalation import ESCALATION_STATE, FakeStructuredModel, escalator_output

    model = FakeStructuredModel(escalator_output())
    make_escalator(model)({**ESCALATION_STATE, "answer": "draft that must never be sent"})

    assert "draft that must never be sent" not in "\n".join(str(m.content) for m in model.seen)
