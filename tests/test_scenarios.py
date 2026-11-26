import json
from typing import get_args

import pytest

from app.graph import Agent, Intent
from scripts.scenarios import (
    AGENTS,
    INTENTS,
    DatasetError,
    Scenario,
    auth_headers,
    brl,
    check_reply,
    load_scenarios,
    parse_scenario,
)


def test_correct_intent_with_missing_fact_passes_routing_but_fails_facts():
    scenario = Scenario(
        "When will the money from yesterday's sales be deposited?",
        "cliente1988",
        "support",
        facts=[["1.817,26"], ["955,20"]],
    )
    body = {"intent": "support", "answer": "R$ 1.817,26 lands today."}

    result = check_reply(body, scenario)

    assert result.routing_ok is True
    assert result.facts_ok is False
    assert result.missing_facts == [["955,20"]]


def test_wrong_intent_with_facts_present_fails_routing_but_passes_facts():
    scenario = Scenario("Quando cai o dinheiro?", "cliente1988", "support", facts=[["1.817,26"]])
    body = {"intent": "knowledge", "answer": "Você recebe R$ 1.817,26 hoje."}

    result = check_reply(body, scenario)

    assert result.routing_ok is False
    assert result.facts_ok is True
    assert result.missing_facts == []


def test_a_fact_passes_when_any_alternative_appears():
    scenario = Scenario("m", "cliente1988", "support", facts=[["R$ 1.817,26", "R$1.817,26"]])
    body = {"intent": "support", "answer": "Debit: R$1.817,26 today."}

    assert check_reply(body, scenario).facts_ok is True


def test_facts_match_case_insensitively():
    scenario = Scenario("m", "cliente1988", "support", facts=[["Insufficient Funds"], ["offline"]])
    body = {"intent": "support", "answer": "Declined for INSUFFICIENT FUNDS; Caixa 1 is Offline."}

    assert check_reply(body, scenario).facts_ok is True


def test_scenario_without_facts_reports_facts_not_applicable():
    scenario = Scenario("What's the euro exchange rate today?", "cliente1988", "knowledge")
    body = {"intent": "knowledge", "answer": "About R$ 6,20."}

    result = check_reply(body, scenario)

    assert result.routing_ok is True
    assert result.facts_ok is None
    assert result.missing_facts == []


def test_error_body_without_answer_fails_declared_facts():
    scenario = Scenario("m", "cliente1988", "support", facts=[["offline"]])
    body = {"error": {"code": "internal_error", "message": "Internal server error."}}

    result = check_reply(body, scenario)

    assert result.routing_ok is False
    assert result.facts_ok is False
    assert result.missing_facts == [["offline"]]


# Shared dataset (evals/scenarios.json)


def test_dataset_intents_match_the_graph():
    assert INTENTS == set(get_args(Intent))


def test_dataset_agents_match_the_graph():
    assert AGENTS == set(get_args(Agent))


def test_plan_helpers_match_the_graph():
    # scripts/scenarios.py runs without importing `app`, so it keeps its own copies.
    from app.graph import plan_type, single_step_plan
    from scripts.scenarios import plan_of, plan_type_of

    assert plan_of({"intent": "support"}) == single_step_plan("support", "")
    parallel = [{"id": 1, "agent": "support", "sub_question": "a", "depends_on": []},
                {"id": 2, "agent": "knowledge", "sub_question": "b", "depends_on": []}]
    dependent = [parallel[0], {**parallel[1], "depends_on": [1]}]
    for plan in (single_step_plan("knowledge", "m"), parallel, dependent):
        assert plan_type_of({"plan": plan}) == plan_type(plan)


def test_dataset_starts_with_the_original_scenarios():
    scenarios = load_scenarios()

    assert len(scenarios) >= 13
    assert scenarios[0].message == "What's the difference between the Get Clássica and the Get Smart?"
    assert scenarios[12].message == "Quando cai o dinheiro das vendas de ontem?"
    assert all(not s.intents_needed for s in scenarios[:13])


DEPENDENT_MESSAGES = {
    "Why was my last sale declined and how do I fix it?",
    "Caixa 1 is offline: how do I set up Wi-Fi on that model?",
}


def test_dataset_has_two_dependent_scenarios_needing_support_then_knowledge():
    dependent = [s for s in load_scenarios() if s.message in DEPENDENT_MESSAGES]

    assert len(dependent) == 2
    for s in dependent:
        assert s.user_id == "cliente1988" and s.intent == "support"
        assert s.intents_needed == ["support", "knowledge"]
        assert len(s.facts) >= 3


def test_dataset_has_mixed_questions_with_two_or_more_intents():
    mixed = [s for s in load_scenarios() if s.intents_needed and s.message not in DEPENDENT_MESSAGES]

    assert 3 <= len(mixed) <= 5  # 4 parallel + the action + product one (ticket 11)
    assert all(len(set(s.intents_needed)) >= 2 for s in mixed)


def test_brl_fact_expands_to_spellings():
    raw = {"message": "m", "user_id": "u", "intent": "support", "facts": [{"brl": "1817.26"}]}

    assert parse_scenario(raw, "s").facts == [brl("1817.26")]


@pytest.mark.parametrize(
    "raw, needle",
    [
        ({"message": "m", "user_id": "u"}, "intent"),
        ({"message": "m", "user_id": "u", "intent": "sales"}, "intent"),
        ({"message": "m", "user_id": "u", "intent": "support", "intents_needed": ["support"]}, "intents_needed"),
        ({"message": "m", "user_id": "u", "intent": "support", "intents_needed": ["support", "billing"]}, "intents_needed"),
        ({"message": "m", "user_id": "u", "intent": "support", "facts": [[]]}, "fact"),
        ({"message": "m", "user_id": "u", "intent": "support", "facts": [[""]]}, "fact"),
        ({"message": "", "user_id": "u", "intent": "support"}, "message"),
        ({"message": "m", "intent": "support"}, "user_id"),
        ({"message": "m", "user_id": "", "intent": "support"}, "user_id"),
    ],
)
def test_invalid_scenarios_are_rejected_naming_the_scenario(raw, needle, tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"scenarios": [{"message": "ok", "user_id": "u", "intent": "knowledge"}, raw]}))

    with pytest.raises(DatasetError, match=r"scenario 2") as exc:
        load_scenarios(path)
    assert needle in str(exc.value)


# Anonymous scenarios (`"user_id": null`): sent without a token


def test_null_user_id_is_an_anonymous_scenario():
    raw = {"message": "m", "user_id": None, "intent": "knowledge"}

    assert parse_scenario(raw, "s").user_id is None


def test_dataset_has_anonymous_product_and_account_scenarios():
    from app.graph import LOGIN_REPLY

    anonymous = [s for s in load_scenarios() if s.user_id is None]

    assert {s.intent for s in anonymous} == {"knowledge", "support", "human"}
    [account] = [s for s in anonymous if s.intent == "support"]
    assert account.facts
    assert check_reply({"intent": "support", "answer": LOGIN_REPLY}, account).facts_ok is True
    assert check_reply({"intent": "support", "answer": "R$ 1.817,26 today."}, account).facts_ok is False


def test_anonymous_scenarios_send_no_token_and_merchants_log_in_once():
    logins = []

    def login(user_id):
        logins.append(user_id)
        return f"token-{user_id}"

    tokens: dict[str, str] = {}
    anonymous = Scenario("m", None, "knowledge")
    merchant = Scenario("m", "cliente1988", "support")

    assert auth_headers(anonymous, tokens, login) == {}
    assert auth_headers(merchant, tokens, login) == {"Authorization": "Bearer token-cliente1988"}
    assert auth_headers(merchant, tokens, login) == {"Authorization": "Bearer token-cliente1988"}
    assert logins == ["cliente1988"]


def test_expected_agent_must_match_when_declared():
    scenario = Scenario("I want a person", "cliente1988", "human", agent="escalator")

    assert check_reply({"intent": "human", "agent": "escalator", "answer": "ok"}, scenario).routing_ok
    assert not check_reply({"intent": "human", "agent": "router", "answer": "ok"}, scenario).routing_ok


def test_unknown_expected_agent_is_rejected():
    with pytest.raises(DatasetError, match="agent"):
        parse_scenario({"message": "m", "user_id": None, "intent": "human", "agent": "operator"}, "scenario 1")


def test_dataset_has_takeover_scenarios():
    takeover = [s for s in load_scenarios() if s.intent == "human" or s.agent == "escalator"]
    by_kind = {(s.user_id is None, s.intent, s.agent) for s in takeover}

    assert (False, "human", "escalator") in by_kind  # explicit request for a person
    assert (False, "support", "escalator") in by_kind  # specialist Escalation via tool
    assert (True, "human", "router") in by_kind  # anonymous: login reply


# Plans (multi-intent orchestration): routing on the set of Plan agents


def plan(*agents, depends=None):
    return [
        {"id": i, "agent": a, "sub_question": f"q{i}", "depends_on": (depends or {}).get(i, [])}
        for i, a in enumerate(agents, 1)
    ]


MIXED = Scenario("Caixa 1 is offline: how do I set up Wi-Fi on that model?", "cliente1988", "support",
                 intents_needed=["support", "knowledge"])
SINGLE = Scenario("When will the money be deposited?", "cliente1988", "support")


def test_mixed_scenario_routing_needs_every_needed_intent_in_the_plan():
    assert check_reply({"intent": "support", "plan": plan("support", "knowledge")}, MIXED).routing_ok is True
    assert check_reply({"intent": "support", "plan": plan("support")}, MIXED).routing_ok is False


def test_mixed_scenario_routing_accepts_a_superset_plan():
    body = {"intent": "support", "plan": plan("support", "knowledge", "human")}

    assert check_reply(body, MIXED).routing_ok is True


def test_single_intent_scenario_routing_needs_exactly_the_expected_intent():
    assert check_reply({"intent": "support", "plan": plan("support")}, SINGLE).routing_ok is True
    assert check_reply({"intent": "support", "plan": plan("support", "knowledge")}, SINGLE).routing_ok is False


def test_body_without_a_plan_counts_as_a_one_step_plan_of_its_intent():
    assert check_reply({"intent": "support"}, SINGLE).routing_ok is True
    assert check_reply({"intent": "support"}, MIXED).routing_ok is False


def test_plan_lines_show_plan_type_and_each_step():
    from scripts.scenarios import plan_lines

    body = {"intent": "support", "plan_type": "dependent", "replanned": True,
            "plan": plan("support", "knowledge", depends={2: [1]})}

    lines = plan_lines(body)

    assert lines[0] == "plan: dependent · replanned"
    assert lines[1] == "  [1] support: q1"
    assert lines[2] == "  [2] knowledge: q2 (after 1)"


def test_plan_lines_for_a_body_without_a_plan():
    from scripts.scenarios import plan_lines

    assert plan_lines({"intent": "knowledge"}) == ["plan: single", "  [1] knowledge"]


def test_plan_ok_only_for_labelled_scenarios_when_agents_equal_intents_needed():
    assert check_reply({"intent": "support", "plan": plan("knowledge", "support")}, MIXED).plan_ok is True
    assert check_reply({"intent": "support", "plan": plan("support", "knowledge", "human")}, MIXED).plan_ok is False
    assert check_reply({"intent": "support", "plan": plan("support")}, SINGLE).plan_ok is None


# Plan shape (ticket 11): labelled Mixed scenarios say whether their Steps run in parallel or dependent.


def test_every_labelled_mixed_scenario_has_a_plan_type_and_the_dependent_ones_are_the_two_dependent():
    mixed = [s for s in load_scenarios() if s.intents_needed]

    assert all(s.plan_type in ("parallel", "dependent") for s in mixed)
    assert {s.message for s in mixed if s.plan_type == "dependent"} == DEPENDENT_MESSAGES


def test_dataset_has_an_action_plus_product_scenario_planned_as_support_and_knowledge():
    # Live (orchestration ticket 07): 1/5 runs planned this as `unsupported` and refused in Portuguese.
    [s] = [s for s in load_scenarios() if "chargeback for me" in s.message]

    assert s.intents_needed == ["support", "knowledge"] and s.plan_type == "parallel"


def test_plan_type_is_none_when_not_labelled():
    raw = {"message": "m", "user_id": "u", "intent": "support"}

    assert parse_scenario(raw, "s").plan_type is None


@pytest.mark.parametrize(
    "raw",
    [
        {"message": "m", "user_id": "u", "intent": "support", "intents_needed": ["support", "knowledge"],
         "plan_type": "serial"},
        {"message": "m", "user_id": "u", "intent": "support", "plan_type": "parallel"},  # not a Mixed scenario
    ],
)
def test_invalid_plan_type_is_rejected(raw):
    with pytest.raises(DatasetError, match="plan_type"):
        parse_scenario(raw, "s")
