"""Critic: one structured call that checks each sub-question of a Plan with 2 or more Steps
against the drafted reply and lists the Steps left uncovered (ADR 0007).

It reports; it decides nothing (the graph replans once on a gap). Unparseable output or a
model error counts as covered (logged): a Critic failure never blocks the reply.
"""

import logging

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.graph import CRITIC_NODE, GraphState, Node

log = logging.getLogger(__name__)

PROMPT = """You are the Critic of Getnet's support assistant for merchants.
The Merchant's Message was split into numbered sub-questions, and a reply was drafted.
List the ids of the sub-questions the drafted reply leaves uncovered.

A sub-question is uncovered when the reply does not answer it, OR only says it was not found
or couldn't be answered. A partial but useful answer counts as covered. Judge coverage only;
don't judge style or correctness. Return an empty list when every sub-question is covered.

Sub-questions:
{sub_questions}

Drafted reply:
{reply}"""


class CriticOutput(BaseModel):
    uncovered: list[int] = Field(default_factory=list, description="Ids of the sub-questions left uncovered.")


def format_sub_questions(state: GraphState) -> str:
    return "\n".join(f"{s['id']}: {s['sub_question']}" for s in state.get("plan") or [])


def make_critic(model: BaseChatModel) -> Node:
    # function_calling, as in the Router: unparseable output fills `parsing_error` instead of raising.
    structured = model.with_structured_output(CriticOutput, include_raw=True, method="function_calling")

    def criticize(state: GraphState) -> dict:
        update = {"uncovered": [], "steps": [CRITIC_NODE], "tokens": 0}
        system = PROMPT.format(sub_questions=format_sub_questions(state), reply=state.get("answer", ""))
        try:
            result = structured.invoke([SystemMessage(system), HumanMessage(state["message"])])
        except Exception as exc:
            log.warning("Critic model call failed; treating the reply as covered: %r", exc)
            return update
        usage = getattr(result.get("raw"), "usage_metadata", None) or {}
        update["tokens"] = usage.get("total_tokens", 0)
        parsed = result.get("parsed")
        if result.get("parsing_error") is not None or not isinstance(parsed, CriticOutput):
            log.warning("Critic output unparseable; treating the reply as covered")
            return update
        return {**update, "uncovered": parsed.uncovered}

    return criticize
