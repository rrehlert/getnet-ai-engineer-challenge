"""The Critic and the Replan (ticket 04): after the Synthesizer, the Critic lists the Steps the
reply leaves uncovered; a gap → the Router Agent replans once, for the gaps only. Fakes only."""

from app.graph import build_graph
from tests.test_executor import FakeSynthesizer, fake_specialist, plan_route


class CountingRoute:
    def __init__(self, *steps):
        self.route, self.calls = plan_route(*steps), 0

    def __call__(self, state):
        self.calls += 1
        return self.route(state)


class FakeCritic:
    """Says these Step ids are uncovered, every time it is called."""

    def __init__(self, uncovered):
        self.uncovered, self.seen = uncovered, []

    def __call__(self, state):
        self.seen.append(state)
        return {"uncovered": self.uncovered, "steps": ["critic"], "tokens": 2}


class FakeReplanner:
    """The Router Agent's Replan: these new Steps (ids 1..n, as `repair_plan` gives them)."""

    def __init__(self, *steps):
        self.steps, self.seen = steps, []

    def __call__(self, state):
        self.seen.append(state)
        return {
            "plan": [
                {"id": i, "agent": a, "sub_question": q, "depends_on": []} for i, (a, q) in enumerate(self.steps, 1)
            ],
            "steps": ["router"],
            "tokens": 5,
        }


def run(route, critic, replanner=None, synthesizer=None, knowledge=None, support=None, user_id="cliente1988"):
    knowledge = knowledge or fake_specialist("knowledge")
    graph = build_graph(
        route, knowledge, support or fake_specialist("support"), knowledge_corpus=knowledge,
        synthesizer=synthesizer or FakeSynthesizer(), critic=critic, replanner=replanner or FakeReplanner(),
    )
    return graph.invoke({"message": "Why is Caixa 1 offline, and how do I set up Wi-Fi?", "user_id": user_id})


TWO_STEPS = (("support", "Why is Caixa 1 offline?"), ("knowledge", "How do I set up Wi-Fi?"))


def test_a_covered_reply_ends_after_the_critic_and_the_router_is_called_once():
    route, critic, replanner = CountingRoute(*TWO_STEPS), FakeCritic([]), FakeReplanner(("knowledge", "x"))

    result = run(route, critic, replanner)

    assert route.calls == 1 and replanner.seen == []
    assert len(critic.seen) == 1
    assert critic.seen[0]["answer"] == "the one reply"
    assert result["answer"] == "the one reply"
    assert result["steps"][-1] == "critic"
    assert not result.get("replanned")


def test_a_gap_replans_once_runs_the_new_step_and_resynthesizes_with_the_missing_parts_rule():
    knowledge, synth = fake_specialist("knowledge"), FakeSynthesizer()
    route, critic = CountingRoute(*TWO_STEPS), FakeCritic([2])
    replanner = FakeReplanner(("knowledge", "Wi-Fi setup on the Get Smart?"))

    result = run(route, critic, replanner, synthesizer=synth, knowledge=knowledge)

    assert route.calls == 1
    [seen] = replanner.seen  # the Router Agent's second call, with the gaps
    assert seen["uncovered"] == [2] and set(seen["step_results"]) == {1, 2}
    assert [s["id"] for s in seen["plan"]] == [1, 2]
    assert sorted(c["message"] for c in knowledge.calls) == ["How do I set up Wi-Fi?", "Wi-Fi setup on the Get Smart?"]
    assert set(result["step_results"]) == {1, 2, 3}
    assert result["step_results"][3]["answer"] == "knowledge: Wi-Fi setup on the Get Smart?"
    assert len(synth.seen) == 2
    assert not synth.seen[0].get("replanned") and synth.seen[1]["replanned"] is True
    assert set(synth.seen[1]["step_results"]) == {1, 2, 3}
    assert len(critic.seen) == 1
    assert result["replanned"] is True
    assert result["plan"][-1] == {"id": 3, "agent": "knowledge", "sub_question": "Wi-Fi setup on the Get Smart?",
                                  "depends_on": []}
    assert result["steps"][-1] == "synthesizer"


def test_a_replan_never_happens_twice_even_if_a_gap_remains():
    critic, replanner = FakeCritic([1, 2]), FakeReplanner(("support", "again?"), ("knowledge", "again?"))

    result = run(CountingRoute(*TWO_STEPS), critic, replanner)

    assert len(replanner.seen) == 1 and len(critic.seen) == 1
    assert [s["id"] for s in result["plan"]] == [1, 2, 3]


def test_the_merged_plan_keeps_at_most_3_steps_and_a_kept_step_loses_a_dependency_that_was_cut():
    def replanner(state):
        return {"plan": [{"id": 1, "agent": "knowledge", "sub_question": "Wi-Fi on it?", "depends_on": [2]},
                         {"id": 2, "agent": "support", "sub_question": "Caixa 1 model?", "depends_on": []}]}

    result = run(CountingRoute(*TWO_STEPS), FakeCritic([2]), replanner)

    assert result["plan"][2:] == [{"id": 3, "agent": "knowledge", "sub_question": "Wi-Fi on it?", "depends_on": []}]
    assert set(result["step_results"]) == {1, 2, 3}


def test_a_full_plan_is_never_replanned():
    three = (("support", "a?"), ("knowledge", "b?"), ("knowledge", "c?"))
    critic, replanner = FakeCritic([1]), FakeReplanner(("knowledge", "again?"))

    result = run(CountingRoute(*three), critic, replanner)

    assert replanner.seen == []
    assert [s["id"] for s in result["plan"]] == [1, 2, 3]
    assert not result.get("replanned")


def test_a_one_step_plan_never_calls_the_critic():
    critic = FakeCritic([1])

    result = run(CountingRoute(("knowledge", "wifi?")), critic)

    assert critic.seen == []
    assert result["steps"] == ["router", "knowledge", "knowledge_tool"]


def test_a_replan_with_no_new_steps_still_resynthesizes_with_the_rule():
    synth = FakeSynthesizer()

    result = run(CountingRoute(*TWO_STEPS), FakeCritic([2]), FakeReplanner(), synthesizer=synth)

    assert len(synth.seen) == 2 and synth.seen[1]["replanned"] is True
    assert [s["id"] for s in result["plan"]] == [1, 2]


def test_the_critic_ignores_ids_outside_the_plan():
    replanner = FakeReplanner(("knowledge", "x"))

    result = run(CountingRoute(*TWO_STEPS), FakeCritic([7]), replanner)

    assert replanner.seen == [] and result["uncovered"] == []


def test_chat_plan_includes_the_replan_steps_and_the_request_line_logs_replanned(caplog):
    import logging

    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.test_auth import auth
    from tests.test_chat_api import post
    from tests.test_observability import lines

    caplog.set_level(logging.INFO)
    graph = build_graph(CountingRoute(*TWO_STEPS), fake_specialist("knowledge"), fake_specialist("support"),
                        critic=FakeCritic([2]), replanner=FakeReplanner(("knowledge", "Wi-Fi on the Get Smart?")))

    body = post(TestClient(create_app(graph=graph, auth=auth(), judge_enabled=False))).json()

    assert [(s["id"], s["agent"]) for s in body["plan"]] == [(1, "support"), (2, "knowledge"), (3, "knowledge")]
    assert body["replanned"] is True
    [(_, line)] = lines(caplog, "request")
    assert line["replanned"] is True
    assert [s["id"] for s in line["plan"]] == [1, 2, 3]


def test_without_a_replan_the_request_line_logs_replanned_false(caplog):
    import logging

    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.test_auth import auth
    from tests.test_chat_api import post
    from tests.test_observability import lines

    caplog.set_level(logging.INFO)
    graph = build_graph(CountingRoute(*TWO_STEPS), fake_specialist("knowledge"), fake_specialist("support"))

    body = post(TestClient(create_app(graph=graph, auth=auth(), judge_enabled=False))).json()

    assert body["replanned"] is False
    [(_, line)] = lines(caplog, "request")
    assert line["replanned"] is False


def test_an_escalated_step_skips_the_critic():
    def escalating_support(state):
        return {"answer": "", "escalation_reason": "terminal blocked", "steps": ["support"]}

    critic = FakeCritic([1])

    run(CountingRoute(*TWO_STEPS), critic, support=escalating_support)

    assert critic.seen == []


def test_an_anonymous_visitor_login_step_is_never_a_gap():
    # The login reply is the answer an anonymous visitor's account Step gets: never replanned.
    critic, replanner = FakeCritic([1, 2]), FakeReplanner(("support", "again?"))

    result = run(CountingRoute(*TWO_STEPS), critic, replanner, user_id=None)

    assert [s["id"] for s in critic.seen[0]["plan"]] == [2]  # the Critic checks the Knowledge Step only
    assert result["uncovered"] == [2]


def test_an_anonymous_plan_of_login_steps_only_never_calls_the_critic():
    critic, replanner = FakeCritic([1, 2]), FakeReplanner(("support", "again?"))

    result = run(CountingRoute(("support", "a?"), ("support", "b?")), critic, replanner, user_id=None)

    assert critic.seen == [] and replanner.seen == []
    assert not result.get("replanned")
