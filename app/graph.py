"""The LangGraph orchestration: Router Agent, then a specialist or END.

The Router Agent returns a Plan of Steps (ADR 0007); the graph runs its first
Step's specialist. Until the Executor (ticket 02), a Plan with 2 or more Steps
runs only its first Step (logged).

An anonymous visitor (`user_id` None, ADR 0005) never reaches the Customer
Support Agent or the Escalator Agent: `support` and `human` go to the
deterministic `login` node instead.

Escalation (ADR 0006): a Merchant's `human` Intent goes to the Escalator Agent;
so does a specialist that returns an `escalation_reason`. The Escalator returns
the transfer message as `answer` and the Handoff Brief as `handoff`; it touches
no store (`/chat` opens the Handoff).

Specialist interface (Knowledge / Customer Support Agents and the Router):
a callable that takes the `GraphState` and returns a partial update dict,
typically `{answer, sources, evidence, steps, tokens}`. `steps` and `tokens` are
accumulated across nodes, so each node returns only its own.
"""

import logging
import operator
from collections.abc import Callable, Iterable
from typing import Annotated, Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph

log = logging.getLogger(__name__)

Intent = Literal["knowledge", "support", "unsupported", "human"]
Agent = Literal["router", "knowledge", "support", "escalator"]
# Intents an anonymous visitor gets the login reply for (ADR 0005): account data and a person.
LOGIN_INTENTS: tuple[Intent, ...] = ("support", "human")


def agent_for(intent: Intent, anonymous: bool = False, escalated: bool = False) -> Agent:
    """The Agent that answers an Intent: the Escalator for an escalated Turn (any Intent);
    the Router itself refuses `unsupported` and answers an anonymous visitor's `support`
    or `human` Message with the login reply."""
    if escalated:
        return "escalator"
    if intent == "unsupported" or (anonymous and intent in LOGIN_INTENTS):
        return "router"
    if intent == "human":
        return "escalator"
    return intent


MAX_STEPS = 3  # a Plan's Steps at most (ADR 0007)
# Intents that are always a Plan's only Step.
ALONE_INTENTS: tuple[Intent, ...] = ("unsupported", "human")
PlanType = Literal["single", "parallel", "dependent"]


class PlanStep(TypedDict):
    """One Step of the Router Agent's Plan, as it sits in the state, the API and the eval records."""

    id: int  # 1-based, in Plan order
    agent: Intent
    sub_question: str  # in the Merchant's language; derived from the Message (logged like it)
    depends_on: list[int]  # at most one id: a Knowledge Step on a Customer Support Step


def plan_type(plan: list[PlanStep]) -> PlanType:
    """`single` (one Step), `dependent` (some Step depends on another), else `parallel`."""
    if len(plan) <= 1:
        return "single"
    return "dependent" if any(s["depends_on"] for s in plan) else "parallel"


def plan_intents(plan: list[PlanStep]) -> list[Intent]:
    """The Plan's agents in Plan order, each once."""
    return list(dict.fromkeys(s["agent"] for s in plan))


class Source(TypedDict):
    url: str
    title: str


def dedup_sources(sources: Iterable[Source]) -> list[Source]:
    """Sources once per URL, first occurrence wins, in order."""
    seen: dict[str, Source] = {}
    for s in sources:
        seen.setdefault(s["url"], {"url": s["url"], "title": s["title"]})
    return list(seen.values())


class Evidence(TypedDict):
    """One tool output an Agent saw: the tool's name and the text it returned."""

    tool: str
    content: str


HISTORY_TURNS = 10  # Turns of history the Agents see before the current Message


class HistoryTurn(TypedDict):
    """A prior Turn as the Agents see it: who said it and the text. Context only, never Evidence."""

    role: Literal["user", "assistant", "operator"]
    content: str


Priority = Literal["low", "normal", "high"]


class HandoffBrief(TypedDict):
    """The Escalator Agent's summary of an Escalation for the Operator. Stored, never logged."""

    reason: str  # why it escalated
    customer_ask: str  # what the Merchant wants
    summary: str
    attempted: str  # what the Agents already tried
    category: str
    priority: Priority
    suggested_reply: str  # only ever sent by an Operator's choice
    language: str  # the Merchant's language


class GraphState(TypedDict):
    message: str
    user_id: str | None  # the Merchant; None for an anonymous visitor
    # The last HISTORY_TURNS Turns of the Conversation before `message`, oldest first;
    # empty for a new Conversation or an anonymous visitor.
    history: NotRequired[list[HistoryTurn]]
    # The Router Agent's Plan (repaired); `intent` is its first Step's agent (the primary Intent).
    plan: NotRequired[list[PlanStep]]
    plan_type: NotRequired[PlanType]
    intent: NotRequired[Intent]
    answer: NotRequired[str]
    sources: NotRequired[list[Source]]
    evidence: NotRequired[list[Evidence]]
    # Set by a specialist that can't resolve the case: the graph goes on to the Escalator.
    escalation_reason: NotRequired[str]
    # Set by the Escalator: the brief for the Handoff that `/chat` opens.
    handoff: NotRequired[HandoffBrief]
    steps: Annotated[list[str], operator.add]
    tokens: Annotated[int, operator.add]


Node = Callable[[GraphState], dict]

EMPTY_ANSWER_FALLBACK = (
    "Não consegui gerar uma resposta. Por favor, reformule sua pergunta. "
    "I couldn't produce an answer. Please rephrase your question."
)


LOGIN_REPLY = (
    "Para ver os dados da sua conta (vendas, recebimentos e maquininhas) ou falar com um atendente, faça login. "
    "Sem login, posso ajudar com produtos e serviços da Getnet. "
    "To see your account data (sales, deposits and card machines) or talk to an agent, please log in. "
    "Without logging in, I can help with Getnet products and services."
)


LOGIN_STEP = "login"  # a graph step that is neither an Agent nor a tool


def login_reply(state: GraphState) -> dict:
    """An anonymous visitor's account question: a fixed reply, no model, no tools."""
    return {"answer": LOGIN_REPLY, "sources": [], "steps": [LOGIN_STEP]}


# The Merchant is told this when the Escalator's model gives no usable transfer message.
TRANSFER_FALLBACK = (
    "Vou transferir você para um atendente. Você pode continuar escrevendo enquanto aguarda. "
    "I'm transferring you to a human agent. You can keep writing while you wait."
)
# The escalation reason when the Merchant asked for a person (no specialist reason).
MERCHANT_ASKED = "The Merchant asked to talk to a person."
ESCALATOR_STEP = "escalator"


def specialist_reason(state: GraphState | dict) -> str:
    """The `escalation_reason` a specialist set (in the state or its update), stripped; "" when none."""
    return (state.get("escalation_reason") or "").strip()


def escalation_reason(state: GraphState) -> str:
    """The specialist's reason, or the Merchant's own request for a person."""
    return specialist_reason(state) or MERCHANT_ASKED


def fallback_brief(state: GraphState) -> HandoffBrief:
    """A brief built without a model: the reason and the Merchant's Message, nothing invented."""
    return {
        "reason": escalation_reason(state),
        "customer_ask": state["message"],
        "summary": "",
        "attempted": "",
        "category": "other",
        "priority": "normal",
        "suggested_reply": "",
        "language": "",
    }


def fallback_escalator(state: GraphState) -> dict:
    """The Escalator without a model: the fixed bilingual transfer message and `fallback_brief`."""
    return {"answer": TRANSFER_FALLBACK, "handoff": fallback_brief(state), "steps": [ESCALATOR_STEP]}


def _planned(route_fn: Node) -> Node:
    """The Router node, with its update always carrying `plan`, `plan_type` and `intent`
    (the first Step's agent). A Router that sets only an `intent` (test fakes) gets a
    one-Step Plan of the whole Message."""

    def node(state: GraphState) -> dict:
        update = route_fn(state)
        plan = update.get("plan")
        if not plan:
            intent = update.get("intent")
            if intent is None:
                raise ValueError("the Router set no Plan or Intent")
            plan = [{"id": 1, "agent": intent, "sub_question": state["message"], "depends_on": []}]
        if len(plan) > 1:
            # Multi-step execution is ticket 02 (Executor).
            log.warning("Plan has %d Steps; running only the first Step for now", len(plan))
        return {**update, "plan": plan, "plan_type": plan_type(plan), "intent": plan[0]["agent"]}

    return node


def _next(state: GraphState) -> str:
    """After the Router: the first Step's node, except `support` / `human` without a Merchant → `login`."""
    plan = state.get("plan")
    if not plan:
        raise ValueError("the Router set no Plan")
    intent = plan[0]["agent"]
    if intent in LOGIN_INTENTS and state["user_id"] is None:
        return LOGIN_STEP
    if intent == "human":
        return ESCALATOR_STEP
    return intent


def _after_specialist(state: GraphState) -> str:
    """A specialist that set an `escalation_reason` hands over to the Escalator; otherwise done.
    Anonymous visitors are never escalated (they have no Conversation to hand over)."""
    if specialist_reason(state) and state["user_id"] is not None:
        return ESCALATOR_STEP
    return END


def _never_empty(specialist: Node) -> Node:
    """A specialist that returned no answer text gets the fixed fallback instead
    (unless it escalated a Merchant's case: the Escalator writes the answer then).
    An escalation without a Merchant is dropped: anonymous visitors are never escalated."""

    def node(state: GraphState) -> dict:
        update = specialist(state)
        escalates = bool(specialist_reason(update)) and state["user_id"] is not None
        if not escalates:
            update = {k: v for k, v in update.items() if k != "escalation_reason"}
            if not (update.get("answer") or "").strip():
                update["answer"] = EMPTY_ANSWER_FALLBACK
        return update

    return node


def build_graph(route_fn: Node, knowledge: Node, support: Node, escalator: Node = fallback_escalator):
    """Compile the graph. Inject fakes for any node in tests; `escalator` defaults to the model-free fallback."""
    builder = StateGraph(GraphState)
    builder.add_node("router", _planned(route_fn))
    builder.add_node("knowledge", _never_empty(knowledge))
    builder.add_node("support", _never_empty(support))
    builder.add_node(LOGIN_STEP, login_reply)
    builder.add_node(ESCALATOR_STEP, escalator)

    builder.add_edge(START, "router")
    builder.add_conditional_edges(
        "router",
        _next,
        {
            "knowledge": "knowledge",
            "support": "support",
            LOGIN_STEP: LOGIN_STEP,
            ESCALATOR_STEP: ESCALATOR_STEP,
            "unsupported": END,
        },
    )
    builder.add_edge(LOGIN_STEP, END)
    for specialist in ("knowledge", "support"):
        builder.add_conditional_edges(specialist, _after_specialist, {ESCALATOR_STEP: ESCALATOR_STEP, END: END})
    builder.add_edge(ESCALATOR_STEP, END)
    return builder.compile()
