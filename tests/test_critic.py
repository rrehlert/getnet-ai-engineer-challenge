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


def run(route, critic, replanner=None, synthesizer=None, knowledge=None, support=None):
    graph = build_graph(
        route, knowledge or fake_specialist("knowledge"), support or fake_specialist("support"),
        synthesizer=synthesizer or FakeSynthesizer(), critic=critic, replanner=replanner or FakeReplanner(),
    )
    return graph.invoke({"message": "Why is Caixa 1 offline, and how do I set up Wi-Fi?", "user_id": "cliente1988"})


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
