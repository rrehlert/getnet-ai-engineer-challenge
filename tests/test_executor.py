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
    assert slots[2]["steps"] == ["knowledge", "knowledge_tool"] and slots[2]["tokens"] == 7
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
        {"tool": "support_tool", "content": "support evidence for offline?"},
        {"tool": "knowledge_tool", "content": "knowledge evidence for wifi?"},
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
    assert slots[1]["answer"] == LOGIN_REPLY and slots[1]["steps"] == ["login"]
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
