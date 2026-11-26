"""The Synthesizer on a fake chat model: one call, the Step answers in, one reply out."""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.graph import build_graph
from app.synthesizer import MISSING_PARTS_RULE, make_synthesizer
from tests.test_executor import fake_specialist, plan_route


class FakeChatModel:
    def __init__(self, reply="Caixa 1 is offline because X. For Wi-Fi, do Y.", tokens=11, error=None):
        self.reply, self.tokens, self.error, self.seen = reply, tokens, error, []

    def invoke(self, messages):
        self.seen.append(messages)
        if self.error is not None:
            raise self.error
        return AIMessage(
            content=self.reply,
            usage_metadata={"input_tokens": self.tokens, "output_tokens": 0, "total_tokens": self.tokens},
        )


STATE = {
    "message": "Por que a Caixa 1 está offline, e como configuro o Wi-Fi?",
    "user_id": "cliente1988",
    "history": [{"role": "user", "content": "oi"}, {"role": "assistant", "content": "olá"}],
    "step_results": {
        2: {"agent": "knowledge", "sub_question": "Como configuro o Wi-Fi?", "answer": "Menu > Wi-Fi.",
            "sources": [], "evidence": [], "escalation_reason": "", "trace": [], "tokens": 0},
        1: {"agent": "support", "sub_question": "Por que a Caixa 1 está offline?", "answer": "Sem sinal desde ontem.",
            "sources": [], "evidence": [], "escalation_reason": "", "trace": [], "tokens": 0},
    },
    "steps": [],
    "tokens": 0,
}


def test_one_call_with_every_step_sub_question_and_answer_then_the_conversation():
    model = FakeChatModel()

    update = make_synthesizer(model)(STATE)

    assert update == {"answer": "Caixa 1 is offline because X. For Wi-Fi, do Y.", "steps": ["synthesizer"],
                      "tokens": 11}
    [messages] = model.seen
    system, *conversation = messages
    assert isinstance(system, SystemMessage)
    # Step order, each sub-question with its answer.
    text = system.text
    assert text.index("Por que a Caixa 1 está offline?") < text.index("Sem sinal desde ontem.") \
        < text.index("Como configuro o Wi-Fi?") < text.index("Menu > Wi-Fi.")
    assert "language" in text.lower()
    assert [m.text for m in conversation] == ["oi", "olá", STATE["message"]]
    assert isinstance(conversation[-1], HumanMessage)


def test_a_model_error_gives_no_reply_and_the_graph_joins_the_step_answers(caplog):
    synthesizer = make_synthesizer(FakeChatModel(error=RuntimeError("provider down")))
    graph = build_graph(plan_route(("support", "offline?"), ("knowledge", "wifi?")),
                        fake_specialist("knowledge"), fake_specialist("support"), synthesizer=synthesizer)

    result = graph.invoke({"message": "both?", "user_id": "cliente1988"})

    assert result["answer"] == "support: offline?\n\nknowledge: wifi?"
    assert result["steps"][-1] == "synthesizer"
    assert "Synthesizer" in caplog.text


def test_after_a_replan_the_prompt_says_to_state_plainly_what_is_still_unanswered():
    first, after = FakeChatModel(), FakeChatModel()

    make_synthesizer(first)(STATE)
    make_synthesizer(after)({**STATE, "replanned": True})

    assert MISSING_PARTS_RULE not in first.seen[0][0].text
    assert MISSING_PARTS_RULE in after.seen[0][0].text


def test_an_empty_model_reply_is_no_reply():
    update = make_synthesizer(FakeChatModel(reply="  "))(STATE)

    assert update["answer"] == ""
    assert update["tokens"] == 11


def test_the_prompt_keeps_every_support_fact_and_puts_the_diagnosis_before_the_procedure():
    # A scripted fake can't judge quality: this checks the rules reach the model.
    model = FakeChatModel()

    make_synthesizer(model)(STATE)

    text = model.seen[0][0].text
    assert "Keep every concrete fact from the Customer Support part" in text
    for kind in ("amounts", "dates", "statuses", "signal", "battery", "codes", "hints"):
        assert kind in text
    assert "never drop facts" in text
    assert "diagnosis before the general procedure" in text
    assert "only supports 2.4 GHz" in text


ESCALATED = {**STATE, "step_results": {
    1: {**STATE["step_results"][1], "answer": "", "escalation_reason": "terminal blocked"},
    2: STATE["step_results"][2],
}}


def test_an_escalated_part_is_marked_as_handed_over_not_as_unanswered():
    model = FakeChatModel()

    make_synthesizer(model)(ESCALATED)

    text = model.seen[0][0].text
    part_1 = text[text.index("Part 1"):text.index("Part 2")]
    assert "(no answer)" not in part_1
    assert "handed over to a person" in part_1
    assert "don't say you couldn't find" in text
