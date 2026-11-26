"""The Executor and the Synthesizer (ticket 02): a Plan with 2 or more Steps runs every
Step and gets one reply. Fake Router, specialists and Synthesizer; no model calls."""

from app.graph import build_graph


def plan_route(*steps):
    """A Router that returns this Plan: (agent, sub_question) per Step, ids 1..n, no dependencies."""

    def route(state):
        return {
            "plan": [
                {"id": i, "agent": agent, "sub_question": q, "depends_on": []}
                for i, (agent, q) in enumerate(steps, 1)
            ],
            "steps": ["router"],
            "tokens": 1,
        }

    return route


def fake_specialist(name, sources=None):
    calls = []

    def specialist(state):
        calls.append(state)
        return {
            "answer": f"{name}: {state['message']}",
            "sources": sources if sources is not None else [{"url": f"https://{name}.example", "title": name}],
            "evidence": [{"tool": f"{name}_tool", "content": f"{name} evidence for {state['message']}"}],
            "steps": [name, f"{name}_tool"],
            "tokens": 7,
        }

    specialist.calls = calls
    return specialist


class FakeSynthesizer:
    def __init__(self, answer="the one reply", tokens=3):
        self.answer, self.tokens, self.seen = answer, tokens, []

    def __call__(self, state):
        self.seen.append(state)
        return {"answer": self.answer, "steps": ["synthesizer"], "tokens": self.tokens}


def run(route, knowledge=None, support=None, synthesizer=None, user_id="cliente1988", history=None):
    graph = build_graph(
        route,
        knowledge or fake_specialist("knowledge"),
        support or fake_specialist("support"),
        synthesizer=synthesizer or FakeSynthesizer(),
    )
    return graph.invoke({"message": "Why is Caixa 1 offline, and how do I set up Wi-Fi?", "user_id": user_id,
                         "history": history or []})


def test_two_steps_both_run_each_in_its_slot_and_the_synthesizer_gets_both():
    knowledge, support, synth = fake_specialist("knowledge"), fake_specialist("support"), FakeSynthesizer()
    history = [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}]

    result = run(plan_route(("support", "Why is Caixa 1 offline?"), ("knowledge", "How do I set up Wi-Fi?")),
                 knowledge, support, synth, history=history)

    # Each specialist got its sub-question as the Message, plus the history.
    assert [c["message"] for c in support.calls] == ["Why is Caixa 1 offline?"]
    assert [c["message"] for c in knowledge.calls] == ["How do I set up Wi-Fi?"]
    assert knowledge.calls[0]["history"] == history
    slots = result["step_results"]
    assert slots[1]["agent"] == "support" and slots[1]["answer"] == "support: Why is Caixa 1 offline?"
    assert slots[1]["sub_question"] == "Why is Caixa 1 offline?"
    assert slots[2]["agent"] == "knowledge" and slots[2]["answer"] == "knowledge: How do I set up Wi-Fi?"
    assert slots[2]["trace"] == ["knowledge", "knowledge_tool"] and slots[2]["tokens"] == 7
    assert len(synth.seen) == 1
    assert set(synth.seen[0]["step_results"]) == {1, 2}
    assert result["answer"] == "the one reply"
    assert sorted(result["steps"]) == sorted(
        ["router", "support", "support_tool", "knowledge", "knowledge_tool", "synthesizer"]
    )
    assert result["steps"][0] == "router" and result["steps"][-1] == "synthesizer"
    assert result["tokens"] == 1 + 7 + 7 + 3


def test_sources_are_deduplicated_across_steps_and_evidence_from_both_is_kept():
    shared = {"url": "https://getnet.example/wifi", "title": "Wi-Fi"}
    support = fake_specialist("support", sources=[shared, {"url": "https://support.example", "title": "s"}])
    knowledge = fake_specialist("knowledge", sources=[shared])

    result = run(plan_route(("support", "offline?"), ("knowledge", "wifi?")), knowledge, support)

    assert result["sources"] == [shared, {"url": "https://support.example", "title": "s"}]
    assert result["evidence"] == [
        {"tool": "support_tool", "content": "support evidence for offline?", "step": 1},
        {"tool": "knowledge_tool", "content": "knowledge evidence for wifi?", "step": 2},
    ]


def test_each_evidence_item_carries_the_id_of_the_step_that_produced_it():
    result = run(plan_route(("support", "offline?"), ("knowledge", "wifi?"), ("support", "fees?")))

    assert [(e["tool"], e["step"]) for e in result["evidence"]] == [
        ("support_tool", 1), ("knowledge_tool", 2), ("support_tool", 3)
    ]
    assert result["step_results"][2]["evidence"] == [
        {"tool": "knowledge_tool", "content": "knowledge evidence for wifi?", "step": 2}
    ]


def test_the_same_agent_twice_runs_twice():
    knowledge = fake_specialist("knowledge")

    result = run(plan_route(("knowledge", "Get Clássica?"), ("knowledge", "Get Smart?")), knowledge)

    assert sorted(c["message"] for c in knowledge.calls) == ["Get Clássica?", "Get Smart?"]
    assert {i: r["answer"] for i, r in result["step_results"].items()} == {
        1: "knowledge: Get Clássica?", 2: "knowledge: Get Smart?",
    }


def test_an_empty_synthesized_reply_falls_back_to_the_step_answers_joined(caplog):
    result = run(plan_route(("support", "offline?"), ("knowledge", "wifi?")), synthesizer=FakeSynthesizer(answer=" "))

    assert result["answer"] == "support: offline?\n\nknowledge: wifi?"
    assert "Synthesizer" in caplog.text


def test_an_anonymous_mixed_plan_gets_the_login_reply_for_the_support_step_only():
    from app.graph import LOGIN_REPLY

    support, synth = fake_specialist("support"), FakeSynthesizer()

    result = run(plan_route(("support", "offline?"), ("knowledge", "wifi?")), support=support, synthesizer=synth,
                 user_id=None)

    assert support.calls == []
    slots = synth.seen[0]["step_results"]
    assert slots[1]["answer"] == LOGIN_REPLY and slots[1]["trace"] == ["login"]
    assert slots[2]["answer"] == "knowledge: wifi?"
    assert result["answer"] == "the one reply"


def test_a_one_step_plan_never_calls_the_synthesizer():
    synth = FakeSynthesizer()

    result = run(plan_route(("knowledge", "wifi?")), synthesizer=synth)

    assert synth.seen == []
    assert result["steps"] == ["router", "knowledge", "knowledge_tool"]
    assert not result.get("step_results")


# Ticket 03: a Step that depends on another runs after it, with its answer as findings.


def dependent_route(*steps):
    """A Router that returns this Plan: (agent, sub_question, depends_on) per Step, ids 1..n."""

    def route(state):
        return {
            "plan": [
                {"id": i, "agent": agent, "sub_question": q, "depends_on": deps}
                for i, (agent, q, deps) in enumerate(steps, 1)
            ],
            "steps": ["router"],
            "tokens": 1,
        }

    return route


SUPPORT_THEN_KNOWLEDGE = dependent_route(
    ("support", "Which model is Caixa 1?", []),
    ("knowledge", "How do I set up Wi-Fi on that model?", [1]),
)


def run_dependent(route, knowledge=None, support=None, knowledge_corpus=None, synthesizer=None, user_id="cliente1988"):
    graph = build_graph(
        route,
        knowledge or fake_specialist("knowledge"),
        support or fake_specialist("support"),
        synthesizer=synthesizer or FakeSynthesizer(),
        knowledge_corpus=knowledge_corpus or fake_specialist("knowledge_corpus"),
    )
    return graph.invoke({"message": "Caixa 1 Wi-Fi?", "user_id": user_id, "history": []})


def test_a_dependent_step_gets_the_dependency_answer_as_findings_but_not_its_evidence():
    knowledge_corpus = fake_specialist("knowledge_corpus")

    run_dependent(SUPPORT_THEN_KNOWLEDGE, knowledge_corpus=knowledge_corpus)

    [seen] = knowledge_corpus.calls
    assert seen["message"].startswith("How do I set up Wi-Fi on that model?")
    assert "Findings from earlier Steps" in seen["message"]
    assert "support: Which model is Caixa 1?" in seen["message"]  # the Support Step's answer
    assert "support evidence" not in seen["message"]


def test_a_dependent_knowledge_step_runs_on_the_corpus_only_agent_never_the_web_one():
    knowledge, knowledge_corpus = fake_specialist("knowledge"), fake_specialist("knowledge_corpus")

    result = run_dependent(SUPPORT_THEN_KNOWLEDGE, knowledge=knowledge, knowledge_corpus=knowledge_corpus)

    assert knowledge.calls == []
    assert len(knowledge_corpus.calls) == 1
    assert result["step_results"][2]["agent"] == "knowledge"


def test_without_a_corpus_only_agent_a_dependent_knowledge_step_fails_closed_never_reaching_the_web_one():
    import pytest

    knowledge = fake_specialist("knowledge")
    graph = build_graph(SUPPORT_THEN_KNOWLEDGE, knowledge, fake_specialist("support"), synthesizer=FakeSynthesizer())

    with pytest.raises(ValueError, match="Corpus-only"):
        graph.invoke({"message": "Caixa 1 Wi-Fi?", "user_id": "cliente1988", "history": []})
    assert knowledge.calls == []


def test_the_dependent_step_never_starts_before_the_dependency_result_exists():
    order = []
    support, knowledge_corpus = fake_specialist("support"), fake_specialist("knowledge_corpus")

    def logged(name, specialist):
        def node(state):
            order.append(name)
            return specialist(state)
        return node

    synth = FakeSynthesizer()
    run_dependent(SUPPORT_THEN_KNOWLEDGE, support=logged("support", support),
                  knowledge_corpus=logged("knowledge_corpus", knowledge_corpus), synthesizer=synth)

    assert order == ["support", "knowledge_corpus"]
    assert set(synth.seen[0]["step_results"]) == {1, 2}


def escalating_support(state):
    return {"answer": "", "escalation_reason": "needs a person", "steps": ["support"], "tokens": 2}


def empty_support(state):
    return {"answer": " ", "steps": ["support"], "tokens": 2}


def test_an_escalated_or_empty_dependency_leaves_the_dependent_step_without_findings():
    for support in (escalating_support, empty_support):
        knowledge_corpus = fake_specialist("knowledge_corpus")

        run_dependent(SUPPORT_THEN_KNOWLEDGE, support=support, knowledge_corpus=knowledge_corpus)

        assert [c["message"] for c in knowledge_corpus.calls] == ["How do I set up Wi-Fi on that model?"]


def test_an_anonymous_visitor_dependency_login_reply_is_no_finding():
    knowledge_corpus = fake_specialist("knowledge_corpus")

    run_dependent(SUPPORT_THEN_KNOWLEDGE, knowledge_corpus=knowledge_corpus, user_id=None)

    assert [c["message"] for c in knowledge_corpus.calls] == ["How do I set up Wi-Fi on that model?"]


def test_a_mixed_plan_runs_the_independent_step_on_the_web_agent_and_the_dependent_one_after_its_dependency():
    knowledge, support, knowledge_corpus = (
        fake_specialist("knowledge"), fake_specialist("support"), fake_specialist("knowledge_corpus"))
    synth = FakeSynthesizer()
    route = dependent_route(
        ("support", "Which model is Caixa 1?", []),
        ("knowledge", "Dollar rate today?", []),
        ("knowledge", "Wi-Fi on that model?", [1]),
    )

    result = run_dependent(route, knowledge, support, knowledge_corpus, synth)

    assert [c["message"] for c in knowledge.calls] == ["Dollar rate today?"]
    [seen] = knowledge_corpus.calls
    assert seen["message"].startswith("Wi-Fi on that model?") and "support: Which model is Caixa 1?" in seen["message"]
    assert len(synth.seen) == 1 and set(synth.seen[0]["step_results"]) == {1, 2, 3}
    assert result["plan_type"] == "dependent"
    assert result["answer"] == "the one reply"
    assert result["tokens"] == 1 + 7 * 3 + 3


def test_every_step_specialist_gets_the_request_date_from_the_state():
    from datetime import date

    knowledge, support, knowledge_corpus = (
        fake_specialist("knowledge"), fake_specialist("support"), fake_specialist("knowledge_corpus"))
    graph = build_graph(SUPPORT_THEN_KNOWLEDGE, knowledge, support, synthesizer=FakeSynthesizer(),
                        knowledge_corpus=knowledge_corpus)

    graph.invoke({"message": "Caixa 1 Wi-Fi?", "user_id": "cliente1988", "history": [], "today": date(2026, 11, 2)})

    assert [c["today"] for c in support.calls + knowledge_corpus.calls] == [date(2026, 11, 2)] * 2
