"""The Critic on a fake structured model: one call, the sub-questions and the drafted reply in,
the uncovered Step ids out; unparseable or a model error → covered."""

from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.runnables import RunnableLambda

from app.critic import CriticOutput, make_critic


class FakeStructuredModel:
    def __init__(self, parsed=None, parsing_error=None, tokens=4, error=None):
        self.output = {
            "raw": AIMessage(content="", usage_metadata={"input_tokens": tokens, "output_tokens": 0,
                                                         "total_tokens": tokens}),
            "parsed": parsed,
            "parsing_error": parsing_error,
        }
        self.error, self.seen = error, []

    def with_structured_output(self, schema, include_raw=False, method=None):
        assert schema is CriticOutput and include_raw is True and method == "function_calling"

        def respond(messages):
            self.seen.append(messages)
            if self.error is not None:
                raise self.error
            return self.output

        return RunnableLambda(respond)


def result(sub_question, answer):
    return {"agent": "knowledge", "sub_question": sub_question, "answer": answer, "sources": [], "evidence": [],
            "escalation_reason": "", "trace": [], "tokens": 0}


STATE = {
    "message": "Why is Caixa 1 offline, and how do I set up Wi-Fi?",
    "user_id": "cliente1988",
    "plan": [
        {"id": 1, "agent": "support", "sub_question": "Why is Caixa 1 offline?", "depends_on": []},
        {"id": 2, "agent": "knowledge", "sub_question": "How do I set up Wi-Fi?", "depends_on": []},
    ],
    "step_results": {1: result("Why is Caixa 1 offline?", "No signal."), 2: result("How do I set up Wi-Fi?", "")},
    "answer": "Caixa 1 has no signal. I couldn't find the Wi-Fi steps.",
    "steps": [],
    "tokens": 0,
}


def test_one_call_with_each_sub_question_and_the_drafted_reply_returns_the_uncovered_ids():
    model = FakeStructuredModel(CriticOutput(uncovered=[2]), tokens=9)

    update = make_critic(model)(STATE)

    assert update == {"uncovered": [2], "steps": ["critic"], "tokens": 9}
    [[system, *_]] = model.seen
    assert isinstance(system, SystemMessage)
    text = system.text
    assert "1: Why is Caixa 1 offline?" in text and "2: How do I set up Wi-Fi?" in text
    assert STATE["answer"] in text
    assert "not found" in text.lower()


def test_unparseable_output_is_covered(caplog):
    update = make_critic(FakeStructuredModel(parsing_error=ValueError("bad")))(STATE)

    assert update["uncovered"] == [] and update["steps"] == ["critic"]
    assert "Critic" in caplog.text


def test_a_model_error_is_covered(caplog):
    update = make_critic(FakeStructuredModel(error=RuntimeError("provider down")))(STATE)

    assert update["uncovered"] == []
    assert "Critic" in caplog.text
