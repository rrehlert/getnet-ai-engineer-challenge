"""Synthesizer: one model call that turns the answers of a Plan with 2 or more Steps
into one reply in the Merchant's language (ADR 0007).

It adds no facts: only what the Steps returned. Sources and Evidence are not its
job: the graph's Synthesizer node takes them from every Step. A model error or an
empty reply gives `answer` "", and the node joins the Step answers instead.
"""

import logging

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage

from app.agents import LANGUAGE_RULE, conversation_messages
from app.graph import SYNTHESIZER_NODE, GraphState, Node, ordered_results

log = logging.getLogger(__name__)

PROMPT = """You are the Synthesizer of Getnet's support assistant for merchants.
The Merchant's latest Message was split into parts, and each part was answered separately
by a specialist. Write ONE reply to the Merchant from those answers.

Rules:
- Use only what the answers below say. Add no facts of your own: no amounts, dates, codes,
  steps, product details or links that aren't in the answers.
- Keep every useful detail of each answer, in a natural order; don't repeat greetings or sign-offs.
- If one or more parts couldn't be found or answered, say so once, in one plain statement
  naming those parts, instead of one "not found" per part.{missing}
- Reply in the SAME language as the Merchant's latest Message, whatever the language of the answers. """ + LANGUAGE_RULE + """

The parts and their answers:
{parts}"""


# After a Replan (ADR 0007): some parts were asked again; whatever is still missing is said plainly.
MISSING_PARTS_RULE = (
    "- Some parts were asked a second time. State plainly any part of the Message that the answers\n"
    "  below still don't answer, so the Merchant knows what is missing."
)


def system_prompt(state: GraphState) -> str:
    """The Synthesizer prompt; after a Replan it adds the missing-parts rule."""
    missing = "\n" + MISSING_PARTS_RULE if state.get("replanned") else ""
    return PROMPT.format(parts=format_parts(state), missing=missing)


def format_parts(state: GraphState) -> str:
    """Each Step's sub-question and answer, in Step order."""
    return "\n\n".join(
        f"Part {step_id} ({r['agent']}): {r['sub_question']}\nAnswer: {r['answer'].strip() or '(no answer)'}"
        for step_id, r in ordered_results(state)
    )


def make_synthesizer(model: BaseChatModel) -> Node:
    def synthesize(state: GraphState) -> dict:
        update = {"answer": "", "steps": [SYNTHESIZER_NODE], "tokens": 0}
        try:
            reply = model.invoke([SystemMessage(system_prompt(state)), *conversation_messages(state)])
        except Exception as exc:
            log.warning("Synthesizer model call failed: %r", exc)
            return update
        usage = getattr(reply, "usage_metadata", None) or {}
        return {**update, "answer": reply.text.strip(), "tokens": usage.get("total_tokens", 0)}

    return synthesize
