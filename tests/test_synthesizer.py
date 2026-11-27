"""The Synthesizer on a fake chat model: one call, the Step answers in, one reply out."""

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.graph import build_graph
from app.synthesizer import MISSING_PARTS_RULE, dropped_facts, make_synthesizer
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
                      "tokens": 11, "synth_dropped_facts": 0}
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


SUPPORT_ANSWER = ("Caixa 1 has been offline since 24/11; Wi-Fi signal weak (1 of 4 bars). It only supports "
                  "2.4 GHz. Declined R$ 1.817,26 (code 51): ask the customer for another card or Pix.")


def test_no_dropped_facts_when_the_reply_keeps_them_in_another_language_and_number_format():
    reply = ("A Caixa 1 está offline desde 24/11, com sinal Wi-Fi fraco (1 de 4 barras); ela só aceita 2,4 GHz. "
             "Recusa de R$ 1.817,26 (código 51): peça outro cartão ou Pix. Para configurar o Wi-Fi: Menu > Wi-Fi.")

    assert dropped_facts(SUPPORT_ANSWER, reply) == []


def test_dropped_facts_are_the_numbers_and_known_hints_missing_from_the_reply():
    reply = "Caixa 1 está offline desde 24/11. Para configurar o Wi-Fi: Menu > Wi-Fi. Recusa de R$ 1,817.26."

    assert dropped_facts(SUPPORT_ANSWER, reply) == ["4", "2.4", "51", "weak", "GHz", "another card", "Pix"]


WITH_FACTS = {**STATE, "step_results": {
    1: {**STATE["step_results"][1], "answer": "Offline since 24/11; it only supports 2.4 GHz."},
    2: {**STATE["step_results"][2], "answer": "Menu > Wi-Fi, pick a 5 GHz or 2.4 GHz network."},
}}


def test_the_reply_counts_and_warns_about_dropped_support_facts_but_is_kept(caplog):
    update = make_synthesizer(FakeChatModel(reply="A Caixa está offline. Wi-Fi: Menu > Wi-Fi."))(WITH_FACTS)

    assert update["answer"] == "A Caixa está offline. Wi-Fi: Menu > Wi-Fi."
    assert update["synth_dropped_facts"] == 3  # 24/11, 2.4, GHz; the Knowledge part's 5 GHz isn't checked
    assert "Synthesizer dropped 3 Customer Support fact(s)" in caplog.text
    assert "24/11" not in caplog.text  # the count only


def test_no_dropped_facts_count_zero_and_no_warning(caplog):
    update = make_synthesizer(FakeChatModel(reply="Offline desde 24/11; só 2,4 GHz. Menu > Wi-Fi."))(WITH_FACTS)

    assert update["synth_dropped_facts"] == 0
    assert "dropped" not in caplog.text


def test_an_escalated_support_step_has_no_facts_to_drop():
    update = make_synthesizer(FakeChatModel(reply="Wi-Fi: Menu > Wi-Fi."))(ESCALATED)

    assert update["synth_dropped_facts"] == 0


def test_the_prompt_keeps_differing_values_hedges_and_procedure_steps_as_the_answers_give_them():
    # Grounding rules (ticket 08); a scripted fake can't judge quality: this checks the rules reach the model.
    model = FakeChatModel()

    make_synthesizer(model)(STATE)

    text = model.seen[0][0].text
    assert "values that differ" in text and "keep them all with their sources" in text
    assert "keep each menu path as the part that gave it" in text
    assert "don't turn it into a yes or no" in text
    assert "a comparison" in text and "one side" in text


TERMINAL_EVIDENCE = {"tool": "get_terminal_status", "step": 1, "content": (
    '{"currency": "BRL", "records": [{"nickname": "Caixa 1", "status": "offline", "troubleshooting_hints": '
    '["Move the terminal closer to the router; it only supports 2.4 GHz Wi-Fi networks.", '
    '"Charge the battery and restart the terminal."]}, {"nickname": "Caixa 2", "troubleshooting_hints": []}]}')}
DECLINE_EVIDENCE = {"tool": "get_recent_transactions", "step": 1, "content": (
    '{"records": [{"date": "2026-11-26", "time": "08:57", "payment_method": "debit", "amount": 24.8, '
    '"status": "declined", "decline_code": "51", "hint": "Issuer decision, not a terminal problem: ask the '
    'customer for another card or Pix."}, {"date": "2026-11-25", "time": "16:05", "payment_method": "credit (1x)", '
    '"amount": 127.0, "status": "declined", "decline_code": "54", "hint": "The card is past its expiry date."}, '
    '{"status": "approved"}]}')}


def with_support_evidence(*evidence, escalated=""):
    support = {**STATE["step_results"][1], "evidence": list(evidence), "escalation_reason": escalated}
    return {**STATE, "step_results": {**STATE["step_results"], 1: support}}


def test_account_hints_come_from_the_support_tool_output_labelled_with_their_record():
    from app.synthesizer import account_hints

    result = with_support_evidence(TERMINAL_EVIDENCE, DECLINE_EVIDENCE,
                                   {"tool": "search_corpus", "content": "not json"})["step_results"][1]

    assert account_hints(result) == [
        "Caixa 1 (offline): Move the terminal closer to the router; it only supports 2.4 GHz Wi-Fi networks.",
        "Caixa 1 (offline): Charge the battery and restart the terminal.",
        "debit R$ 24.8 declined 2026-11-26 08:57 (code 51): Issuer decision, not a terminal problem: "
        "ask the customer for another card or Pix.",
        "credit (1x) R$ 127.0 declined 2026-11-25 16:05 (code 54): The card is past its expiry date.",
    ]


def test_the_prompt_lists_the_support_part_account_hints_verbatim_and_says_to_keep_them():
    model = FakeChatModel()

    make_synthesizer(model)(with_support_evidence(TERMINAL_EVIDENCE))

    text = model.seen[0][0].text
    part_1 = text[text.index("Part 1"):text.index("Part 2")]
    assert "it only supports 2.4 GHz Wi-Fi networks." in part_1
    assert "Account hints" in part_1
    assert "account hints" in text[:text.index("The parts and their answers")].lower()
    assert "only to the record" in text


def test_no_hints_line_for_a_knowledge_part_an_escalated_support_part_or_no_hints():
    model = FakeChatModel()
    synth = make_synthesizer(model)

    synth(STATE)
    synth(with_support_evidence(TERMINAL_EVIDENCE, escalated="asked for a person"))

    for messages in model.seen:
        parts = messages[0].text[messages[0].text.index("The parts and their answers"):]
        assert "Account hints" not in parts
