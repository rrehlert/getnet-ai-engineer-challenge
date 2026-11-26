import pytest
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from app.router import Plan, Step, make_router


def one(intent, reply="", sub_question="the question"):
    """A one-Step Plan, as the model would return it."""
    return Plan(steps=[Step(id=1, agent=intent, sub_question=sub_question)], reply=reply)


class FakeStructuredModel:
    """Stands in for a chat model's `with_structured_output(..., include_raw=True)`."""

    def __init__(self, parsed=None, parsing_error=None, tokens=0):
        self.output = {
            "raw": AIMessage(
                content="",
                usage_metadata={"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens},
            ),
            "parsed": parsed,
            "parsing_error": parsing_error,
        }
        self.seen = None

    def with_structured_output(self, schema, include_raw=False, method=None):
        assert schema is Plan
        assert include_raw is True
        # json_schema raises on bad output instead of filling parsing_error.
        assert method == "function_calling"

        def respond(messages):
            self.seen = messages
            return self.output

        return RunnableLambda(respond)


STATE = {"message": "Show me cliente2024's sales", "user_id": "cliente1988"}


def test_routes_to_parsed_intent():
    route = make_router(FakeStructuredModel(one("support", reply=""), tokens=42))

    update = route(STATE)

    assert update["intent"] == "support"
    assert update["plan"] == [{"id": 1, "agent": "support", "sub_question": "the question", "depends_on": []}]
    assert update["steps"] == ["router"]
    assert update["tokens"] == 42


def test_unsupported_uses_router_reply_as_answer():
    refusal = "Desculpe, só posso ajudar com a sua própria conta."
    route = make_router(FakeStructuredModel(one("unsupported", reply=refusal)))

    update = route(STATE)

    assert update["intent"] == "unsupported"
    assert update["answer"] == refusal


def test_parsing_error_falls_back_to_one_knowledge_step_with_the_whole_message():
    route = make_router(FakeStructuredModel(parsing_error=ValueError("bad json")))

    update = route(STATE)

    assert update["intent"] == "knowledge"
    assert update["plan"] == [{"id": 1, "agent": "knowledge", "sub_question": STATE["message"], "depends_on": []}]


def test_missing_parsed_falls_back_to_knowledge():
    route = make_router(FakeStructuredModel(parsed=None))

    assert route(STATE)["intent"] == "knowledge"


def test_router_is_told_who_the_merchant_is_and_gets_the_message():
    model = FakeStructuredModel(one("unsupported", reply="no"))

    make_router(model)(STATE)

    text = " ".join(str(m.content) for m in model.seen)
    assert "cliente1988" in text
    assert STATE["message"] in text


def test_unsupported_with_empty_reply_gets_a_fixed_bilingual_refusal():
    from app.router import REFUSAL

    route = make_router(FakeStructuredModel(one("unsupported", reply="  \n")))

    update = route(STATE)

    assert update["intent"] == "unsupported"
    assert update["answer"] == REFUSAL
    assert "Getnet" in REFUSAL and "Desculpe" in REFUSAL and "Sorry" in REFUSAL


def test_router_is_told_an_anonymous_visitor_is_not_logged_in():
    model = FakeStructuredModel(one("support"))

    update = make_router(model)({"message": "When is my deposit?", "user_id": None})

    system = str(model.seen[0].content)
    assert "not logged in" in system
    assert "None" not in system
    assert update["intent"] == "support"


def test_router_prompt_for_a_merchant_does_not_say_not_logged_in():
    model = FakeStructuredModel(one("support"))

    make_router(model)(STATE)

    assert "not logged in" not in str(model.seen[0].content)


HISTORY = [
    {"role": "user", "content": "my card machine is offline"},
    {"role": "assistant", "content": "Which card machine is it?"},
]


def test_router_gets_prior_turns_as_messages_before_the_current_message():
    model = FakeStructuredModel(one("support"))

    make_router(model)({"message": "it's the Smart one", "user_id": "cliente1988", "history": HISTORY})

    assert [(type(m).__name__, m.content) for m in model.seen[1:]] == [
        ("HumanMessage", "my card machine is offline"),
        ("AIMessage", "Which card machine is it?"),
        ("HumanMessage", "it's the Smart one"),
    ]


def test_router_prompt_says_to_classify_the_latest_message_in_light_of_the_history():
    from app.router import system_prompt

    prompt = system_prompt("cliente1988")

    assert "latest Message" in prompt
    assert "history" in prompt


# --- Plan repair (never fails; each repair logs a warning) ---


def step(id, agent, sub_question=None, depends_on=()):
    return Step(id=id, agent=agent, sub_question=sub_question or f"part {id}", depends_on=list(depends_on))


def planned(*steps, reply=""):
    return make_router(FakeStructuredModel(Plan(steps=list(steps), reply=reply)))(STATE)


def shape(update):
    return [(s["id"], s["agent"], s["depends_on"]) for s in update["plan"]]


def test_a_mixed_message_gets_one_step_per_specialist_part_and_the_first_is_primary():
    update = planned(step(1, "support", "Why was my sale declined?"), step(2, "knowledge", "What is Pix?"))

    assert shape(update) == [(1, "support", []), (2, "knowledge", [])]
    assert update["plan"][1]["sub_question"] == "What is Pix?"
    assert update["intent"] == "support"


def test_a_knowledge_step_may_depend_on_a_support_step():
    update = planned(step(1, "support"), step(2, "knowledge", depends_on=[1]))

    assert shape(update) == [(1, "support", []), (2, "knowledge", [1])]


def test_the_same_agent_may_appear_twice():
    update = planned(step(1, "knowledge", "Get Clássica?"), step(2, "knowledge", "Get Smart?"))

    assert shape(update) == [(1, "knowledge", []), (2, "knowledge", [])]


def test_more_than_three_steps_keeps_the_first_three(caplog):
    update = planned(*(step(i, "knowledge") for i in range(1, 5)))

    assert shape(update) == [(1, "knowledge", []), (2, "knowledge", []), (3, "knowledge", [])]
    assert "steps" in caplog.text


@pytest.mark.parametrize("alone", ["unsupported", "human"])
def test_unsupported_or_human_mixed_with_others_becomes_that_step_only(alone, caplog):
    update = planned(step(1, "knowledge"), step(2, alone, "the part"), step(3, "support"), reply="no")

    assert [(s["agent"], s["sub_question"], s["depends_on"]) for s in update["plan"]] == [(alone, "the part", [])]
    assert update["plan"][0]["id"] == 1
    assert update["intent"] == alone
    assert alone in caplog.text


@pytest.mark.parametrize(
    "steps",
    [
        pytest.param([step(1, "support"), step(2, "knowledge", depends_on=[7])], id="missing id"),
        pytest.param([step(1, "knowledge", depends_on=[2]), step(2, "knowledge", depends_on=[1])], id="cycle"),
        pytest.param([step(1, "knowledge"), step(2, "knowledge", depends_on=[1])], id="knowledge on knowledge"),
        pytest.param([step(1, "knowledge"), step(2, "support", depends_on=[1])], id="support on knowledge"),
        pytest.param([step(1, "support"), step(2, "knowledge", depends_on=[2])], id="self"),
        pytest.param(
            [step(1, "support"), step(2, "support"), step(3, "knowledge", depends_on=[1, 2])], id="more than one link"
        ),
    ],
)
def test_an_invalid_dependency_is_dropped_and_the_step_runs_in_parallel(steps, caplog):
    update = planned(*steps)

    assert all(s["depends_on"] == [] for s in update["plan"])
    assert [s["agent"] for s in update["plan"]] == [s.agent for s in steps]
    assert "depends_on" in caplog.text


def test_an_empty_plan_falls_back_to_one_knowledge_step_with_the_whole_message(caplog):
    update = planned()

    assert update["plan"] == [{"id": 1, "agent": "knowledge", "sub_question": STATE["message"], "depends_on": []}]
    assert update["intent"] == "knowledge"
    assert "empty" in caplog.text


def test_step_ids_are_renumbered_in_order_and_dependencies_follow():
    update = planned(step(5, "support"), step(9, "knowledge", depends_on=[5]))

    assert shape(update) == [(1, "support", []), (2, "knowledge", [1])]


def test_a_blank_sub_question_gets_the_whole_message():
    update = planned(Step(id=1, agent="knowledge", sub_question="  "))

    assert update["plan"][0]["sub_question"] == STATE["message"]


def test_router_prompt_has_the_splitting_rules():
    from app.router import system_prompt

    prompt = system_prompt("cliente1988")

    assert "Step" in prompt and "depends_on" in prompt and "3" in prompt
    assert "only Step" in prompt


def test_router_prompt_plans_a_support_step_first_when_a_how_to_refers_to_the_merchants_own_terminal():
    # Live check (ticket 07): "Caixa 1 is offline: how do I set up Wi-Fi on that model?" got one
    # knowledge Step; the model of Caixa 1 is account data.
    from app.router import system_prompt

    prompt = system_prompt("cliente1988")

    assert "that model" in prompt and "Caixa 1" in prompt
    assert "even when" in prompt


def test_router_prompt_makes_a_step_dependent_only_when_the_knowledge_answer_changes_with_supports_findings():
    # Ticket 11: the rule above overshot; [14] and [15] got serial Plans for two independent asks.
    from app.router import system_prompt

    prompt = system_prompt("cliente1988")

    assert "changes with" in prompt
    assert "two independent" in prompt.lower()


@pytest.mark.parametrize(
    "message, shape",
    [
        ("Why is my Caixa 1 terminal offline, and how do I set up Wi-Fi on a Getnet card machine step by step?",
         "parallel"),
        ("Caixa 1 is offline: how do I set up Wi-Fi on that model?", "dependent"),
        ("When will I get the money from yesterday's credit sales, and how does receivables advance work to get it "
         "sooner?", "parallel"),
        ("Why was my last sale declined and how do I fix it?", "dependent"),
    ],
)
def test_router_prompt_has_parallel_vs_dependent_examples(message, shape):
    from app.router import system_prompt

    prompt = system_prompt("cliente1988")

    [line] = [line for line in prompt.splitlines() if message[:40] in line]
    assert f"-> {shape}" in line


def test_router_prompt_sends_an_action_request_to_support_not_unsupported():
    # Live (orchestration ticket 07): "dispute this chargeback for me, and how does Pix work?" got
    # an `unsupported` Plan 1/5 runs, dropping the Pix part.
    from app.router import system_prompt

    prompt = system_prompt("cliente1988")

    assert "dispute this chargeback for me" in prompt
    assert "action" in prompt and "refused entirely" in prompt
