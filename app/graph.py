"""The LangGraph orchestration: Router Agent, then a specialist or END.

The Router Agent returns a Plan of Steps (ADR 0007). A one-Step Plan runs that
Step's specialist on the whole Message (today's path). With 2 or more Steps, the
Executor sends each ready Step to the step node (its specialist on the history plus the
Step's sub-question), each result lands in its `step_results` slot, and the
Synthesizer writes one reply from them. A dependent Step is sent only once its
dependency's result is in; it gets that answer as findings, and a dependent Knowledge
Step runs on the Corpus-only Knowledge Agent (no web search, ADR 0007). The Critic lists
the Steps the reply leaves uncovered; on a gap the Router Agent replans once (new Steps
only), the new Steps run, and the Synthesizer writes the final reply, stating what is
still missing.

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
from datetime import date
from typing import Annotated, Literal, NotRequired, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

log = logging.getLogger(__name__)

Intent = Literal["knowledge", "support", "unsupported", "human"]
Agent = Literal["router", "knowledge", "support", "escalator"]
# Intents an anonymous visitor gets the login reply for (ADR 0005): account data and a person.
LOGIN_INTENTS: tuple[Intent, ...] = ("support", "human")


def agent_for(intent: Intent, anonymous: bool = False, escalated: bool = False, synthesized: bool = False) -> Agent:
    """The Agent that answers an Intent: the Escalator for an escalated Turn (any Intent);
    the Router itself for a synthesized reply (a Plan with 2 or more Steps), refuses
    `unsupported` and answers an anonymous visitor's `support` or `human` Message with the login reply."""
    if escalated:
        return "escalator"
    if synthesized or intent == "unsupported" or (anonymous and intent in LOGIN_INTENTS):
        return "router"
    if intent == "human":
        return "escalator"
    return intent


def agent_for_result(result: dict, user_id: str | None) -> Agent | None:
    """`agent_for` a graph result as `/chat` reports it: escalated when a Merchant's Turn has a
    Handoff Brief, synthesized for a Plan with 2 or more Steps; None without an Intent."""
    intent = result.get("intent")
    if intent is None:
        return None
    return agent_for(
        intent, anonymous=user_id is None, escalated=user_id is not None and result.get("handoff") is not None,
        synthesized=is_multi_step(result.get("plan")),
    )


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


def single_step_plan(agent: Intent, sub_question: str) -> list[PlanStep]:
    """A one-Step Plan: `agent` on `sub_question` (usually the whole Message)."""
    return [{"id": 1, "agent": agent, "sub_question": sub_question, "depends_on": []}]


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
    # Multi-step Plans only: the id of the Step whose specialist saw it (the `answer` Judge groups by it).
    step: NotRequired[int]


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


class StepResult(TypedDict):
    """One Step's outcome, in its slot of `step_results` (keyed by Step id)."""

    agent: Intent
    sub_question: str
    answer: str
    sources: list[Source]
    evidence: list[Evidence]
    escalation_reason: str  # "" when the Step didn't escalate
    trace: list[str]  # the nodes and tools this Step ran (also accumulated in the state's `steps`)
    tokens: int


def merge_step_results(
    left: dict[int, StepResult] | None, right: dict[int, StepResult] | None
) -> dict[int, StepResult]:
    """Reducer for `step_results`: each Step writes its own slot, so parallel Steps never clash."""
    return {**(left or {}), **(right or {})}


class GraphState(TypedDict):
    message: str
    user_id: str | None  # the Merchant; None for an anonymous visitor
    # The date the request is answered for (`/chat`: the auth clock; eval: the run's date). The
    # Agents resolve account data and "today" for it, and the Judges get the same date. Absent: each
    # Agent's own clock.
    today: NotRequired[date]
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
    # Multi-step Plans only: each Step's result, by Step id (the Executor writes, the Synthesizer reads).
    step_results: NotRequired[Annotated[dict[int, StepResult], merge_step_results]]
    # Set by the Critic: the Step ids the drafted reply leaves uncovered (unanswered or "not found").
    uncovered: NotRequired[list[int]]
    # Set by the Replan: the Router Agent replanned once; no second Critic or Replan.
    replanned: NotRequired[bool]
    # Set by the Synthesizer: how many Customer Support facts its reply left out (a logged signal).
    synth_dropped_facts: NotRequired[int]
    steps: Annotated[list[str], operator.add]
    tokens: Annotated[int, operator.add]


class StepInput(TypedDict):
    """The input `Send` gives the step node: the Step, plus what its specialist sees of the state."""

    step: PlanStep
    user_id: str | None
    history: list[HistoryTurn]
    today: NotRequired[date]  # the request's date, when the state has one
    # A dependent Step's usable dependency answers (text only, never Evidence); empty otherwise.
    findings: NotRequired[list[str]]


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


def is_login_step(step: PlanStep, user_id: str | None) -> bool:
    """An anonymous visitor's `support` / `human` Step: answered by the login reply, no model."""
    return step["agent"] in LOGIN_INTENTS and user_id is None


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
            plan = single_step_plan(intent, state["message"])
        return {**update, "plan": plan, "plan_type": plan_type(plan), "intent": plan[0]["agent"]}

    return node


STEP_NODE = "step"  # the Executor's node: runs one Step of a multi-step Plan
# After every round of Steps: sends the Steps that became ready, else the Synthesizer.
EXECUTOR_NODE = "executor"
SYNTHESIZER_NODE = "synthesizer"
KNOWLEDGE_CORPUS = "knowledge_corpus"  # the specialists key of the Corpus-only Knowledge Agent


def is_multi_step(plan: list[PlanStep] | None) -> bool:
    """A Plan the Executor runs (2 or more Steps), with a synthesized reply."""
    return len(plan or []) >= 2


def ordered_results(state: GraphState) -> list[tuple[int, StepResult]]:
    """The Step results in Step id order."""
    return sorted((state.get("step_results") or {}).items())


def joined_answers(state: GraphState) -> str:
    """The Step answers, in Step order, separated by a blank line."""
    return "\n\n".join(r["answer"].strip() for _, r in ordered_results(state) if r["answer"].strip())


def fallback_synthesizer(state: GraphState) -> dict:
    """The Synthesizer without a model: the Step answers joined."""
    return {"answer": joined_answers(state), "steps": [SYNTHESIZER_NODE]}


def usable_answer(result: StepResult) -> str:
    """A Step's answer as a finding for a dependent Step: "" when it escalated, is empty,
    or is a fixed fallback / login text (nothing the Step found)."""
    answer = result["answer"].strip()
    if result["escalation_reason"] or answer in ("", EMPTY_ANSWER_FALLBACK, LOGIN_REPLY):
        return ""
    return answer


def ready_steps(plan: list[PlanStep], step_results: dict[int, StepResult] | None) -> list[PlanStep]:
    """The Steps not yet run whose dependencies all have a result, in Plan order."""
    done = step_results or {}
    return [s for s in plan if s["id"] not in done and all(d in done for d in s["depends_on"])]


def send_ready_steps(state: GraphState, plan: list[PlanStep] | None = None) -> list[Send]:
    """The Executor's dispatch: one `Send` to the step node per ready Step (`ready_steps` of
    `plan`, default the state's, against the state's `step_results`). A dependent Step's input
    carries its dependencies' usable answers as `findings`. Empty when nothing is ready."""
    results = state.get("step_results") or {}
    sends = []
    for step in ready_steps(plan if plan is not None else state.get("plan") or [], results):
        findings = [a for a in (usable_answer(results[d]) for d in step["depends_on"]) if a]
        step_input: StepInput = {"step": step, "user_id": state["user_id"], "history": state.get("history", []),
                          "findings": findings}
        if "today" in state:
            step_input["today"] = state["today"]
        sends.append(Send(STEP_NODE, step_input))
    return sends


FINDINGS_HEADER = "Findings from earlier Steps:"


def step_message(step_input: StepInput) -> str:
    """The Step's sub-question, followed by the findings block when it has findings."""
    question, findings = step_input["step"]["sub_question"], step_input.get("findings") or []
    if not findings:
        return question
    return "\n\n".join([question, FINDINGS_HEADER, *findings])


def step_state(step_input: StepInput) -> GraphState:
    """What a Step's specialist sees: the history, and the Step's sub-question (plus any
    findings from the Steps it depends on) as the current Message."""
    step = step_input["step"]
    state: GraphState = {
        "message": step_message(step_input),
        "user_id": step_input["user_id"],
        "history": step_input["history"],
        "intent": step["agent"],
        "steps": [],
        "tokens": 0,
    }
    if "today" in step_input:
        state["today"] = step_input["today"]
    return state


def run_step(step_input: StepInput, specialists: dict[str, Node]) -> dict:
    """Run one Step: its specialist (by Step agent) on `step_state(step_input)`; an anonymous
    visitor's `support` / `human` Step gets the login reply, no model. Returns the Step's
    slot in `step_results`, plus its `steps` and `tokens` for the state's totals."""
    step = step_input["step"]
    if is_login_step(step, step_input["user_id"]):
        node = login_reply
    elif step["agent"] == "knowledge" and step["depends_on"]:
        # Corpus only (ADR 0007): a Step that may carry account data never reaches the web.
        # Fail closed: without a Corpus-only agent, never fall back to the web-capable one.
        if KNOWLEDGE_CORPUS not in specialists:
            raise ValueError("a dependent Knowledge Step needs the Corpus-only Knowledge Agent (knowledge_corpus)")
        node = specialists[KNOWLEDGE_CORPUS]
    elif step["agent"] in specialists:
        node = specialists[step["agent"]]
    else:
        raise ValueError(f"no specialist runs a {step['agent']!r} Step")
    update = node(step_state(step_input))
    steps, tokens = update.get("steps", []), update.get("tokens", 0)
    result: StepResult = {
        "agent": step["agent"],
        "sub_question": step["sub_question"],
        "answer": update.get("answer", ""),
        "sources": update.get("sources", []),
        "evidence": [{**e, "step": step["id"]} for e in update.get("evidence", [])],
        "escalation_reason": specialist_reason(update),
        "trace": steps,
        "tokens": tokens,
    }
    return {"step_results": {step["id"]: result}, "steps": steps, "tokens": tokens}


def _step_node(specialists: dict[str, Node]) -> Callable[[StepInput], dict]:
    """The Executor's step node over these specialists."""

    def node(step_input: StepInput) -> dict:
        return run_step(step_input, specialists)

    return node


def _synthesized(synthesizer: Node) -> Node:
    """The Synthesizer node: the reply from `synthesizer`; `sources` (deduplicated) and
    `evidence` (concatenated) from every Step, in Step order."""

    def node(state: GraphState) -> dict:
        results = [r for _, r in ordered_results(state)]
        update = synthesizer(state)
        if not (update.get("answer") or "").strip():
            log.warning("Synthesizer gave no reply; joining the Step answers")
            update = {**update, "answer": joined_answers(state)}
        return {
            **update,
            "sources": dedup_sources(s for r in results for s in r["sources"]),
            "evidence": [e for r in results for e in r["evidence"]],
        }

    return node


def _after_steps(state: GraphState) -> str | list[Send]:
    """After a round of Steps (the executor node runs once, all results merged): the Steps
    that became ready, else the Synthesizer."""
    sends = send_ready_steps(state)
    if sends:
        return sends
    unrun = [s["id"] for s in state.get("plan") or [] if s["id"] not in (state.get("step_results") or {})]
    if unrun:
        log.warning("Steps %s can never run (unmet dependencies); synthesizing without them", unrun)
    return SYNTHESIZER_NODE


CRITIC_NODE = "critic"
REPLAN_NODE = "replan"


def always_covered(state: GraphState) -> dict:
    """The Critic without a model: every Step covered, so no Replan."""
    return {"uncovered": []}


def _criticized(critic: Node) -> Node:
    """The Critic node: `critic` checks the Plan's Steps except login-answered ones (covered by
    the login reply; no checked Steps → no call); `uncovered` keeps only ids of the checked
    Steps, each once, in order."""

    def node(state: GraphState) -> dict:
        checked = [s for s in state.get("plan") or [] if not is_login_step(s, state["user_id"])]
        if not checked:
            return {"uncovered": []}
        update = critic({**state, "plan": checked})
        ids = {s["id"] for s in checked}
        uncovered = sorted({i for i in update.get("uncovered") or [] if i in ids})
        return {**update, "uncovered": uncovered}

    return node


def escalated_steps(state: GraphState) -> list[int]:
    """Ids of the Steps that set an `escalation_reason`."""
    return [i for i, r in ordered_results(state) if r["escalation_reason"]]


def _after_synthesizer(state: GraphState) -> str:
    """After the Synthesizer: the Escalator when a Step escalated (no Critic, no Replan);
    done after a Replan (no second Critic); otherwise the Critic."""
    if escalated_steps(state):
        return ESCALATOR_STEP
    if state.get("replanned"):
        return END
    return CRITIC_NODE


def step_reasons(state: GraphState) -> str:
    """The escalated Steps' reasons, in Step order, separated by "; "."""
    return "; ".join(r["escalation_reason"] for _, r in ordered_results(state) if r["escalation_reason"])


def _escalating(escalator: Node) -> Node:
    """The Escalator node. One Step (or the Merchant asking for a person): `escalator` as is.
    A multi-step Plan with escalated Steps: `escalator` sees the escalated Steps' reasons
    (the state already holds every Step's Evidence and Sources from the Synthesizer), and the
    Merchant gets the synthesized reply, a blank line, then the transfer message."""

    def node(state: GraphState) -> dict:
        if not (is_multi_step(state.get("plan")) and escalated_steps(state)):
            return escalator(state)
        update = escalator({**state, "escalation_reason": step_reasons(state)})
        parts = [(state.get("answer") or "").strip(), (update.get("answer") or "").strip()]
        return {**update, "answer": "\n\n".join(p for p in parts if p)}

    return node


def replan_room(plan: list[PlanStep] | None) -> int:
    """How many new Steps a Replan may add: the merged Plan keeps at most `MAX_STEPS` Steps."""
    return max(0, MAX_STEPS - len(plan or []))


def _after_critic(state: GraphState) -> str:
    """Gaps on the first pass, with room left in the Plan → Replan; otherwise done."""
    if state.get("uncovered") and not state.get("replanned") and replan_room(state.get("plan")):
        return REPLAN_NODE
    return END


def no_replan(state: GraphState) -> dict:
    """The Replan without a model: no new Steps."""
    return {"plan": []}


def _replanned(replanner: Node) -> Node:
    """The Replan node: the Router Agent's new Steps for the gaps (ids 1..n, as `repair_plan`
    gives them) join the Plan with ids continuing after the existing ones, the first
    `replan_room` of them only (a kept Step's dependency on a cut one is dropped); prior Step
    results are kept; `replanned` is set, so this runs at most once."""

    def node(state: GraphState) -> dict:
        update = replanner(state)
        plan = list(state.get("plan") or [])
        offset = max((s["id"] for s in plan), default=0)
        new_steps = list(update.get("plan") or [])  # the replanner drops unsupported / human Steps
        room = replan_room(plan)
        if len(new_steps) > room:
            log.warning("Replan returned %d Steps; keeping the first %d (Plan limit)", len(new_steps), room)
            new_steps = new_steps[:room]
        kept = {s["id"] for s in new_steps}
        plan += [
            {**s, "id": s["id"] + offset, "depends_on": [d + offset for d in s["depends_on"] if d in kept]}
            for s in new_steps
        ]
        return {**update, "plan": plan, "plan_type": plan_type(plan), "replanned": True}

    return node


def _next(state: GraphState) -> str | list[Send]:
    """After the Router. One Step: that Step's node, except `support` / `human` without a
    Merchant → `login` (today's path). Two or more: the Executor, one `Send` per Step."""
    plan = state.get("plan")
    if not plan:
        raise ValueError("the Router set no Plan")
    if is_multi_step(plan):
        return send_ready_steps(state, plan)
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


def build_graph(
    route_fn: Node,
    knowledge: Node,
    support: Node,
    escalator: Node = fallback_escalator,
    synthesizer: Node = fallback_synthesizer,
    knowledge_corpus: Node | None = None,
    critic: Node = always_covered,
    replanner: Node = no_replan,
):
    """Compile the graph. Inject fakes for any node in tests; `escalator`, `synthesizer`,
    `critic` (always covered) and `replanner` (no new Steps) default to model-free fallbacks.
    `knowledge_corpus` (the Knowledge Agent built without web search, ADR 0007) runs
    dependent Knowledge Steps; without it such a Step fails closed (raises), never falling
    back to the web-capable `knowledge`."""
    knowledge, support = _never_empty(knowledge), _never_empty(support)
    specialists = {"knowledge": knowledge, "support": support}
    if knowledge_corpus is not None:
        specialists[KNOWLEDGE_CORPUS] = _never_empty(knowledge_corpus)
    builder = StateGraph(GraphState)
    builder.add_node("router", _planned(route_fn))
    builder.add_node("knowledge", knowledge)
    builder.add_node("support", support)
    builder.add_node(LOGIN_STEP, login_reply)
    builder.add_node(ESCALATOR_STEP, _escalating(escalator))
    builder.add_node(STEP_NODE, _step_node(specialists), input_schema=StepInput)
    builder.add_node(EXECUTOR_NODE, lambda state: {})
    builder.add_node(SYNTHESIZER_NODE, _synthesized(synthesizer))
    builder.add_node(CRITIC_NODE, _criticized(critic))
    builder.add_node(REPLAN_NODE, _replanned(replanner))

    builder.add_edge(START, "router")
    builder.add_conditional_edges(
        "router",
        _next,
        {
            "knowledge": "knowledge",
            "support": "support",
            LOGIN_STEP: LOGIN_STEP,
            ESCALATOR_STEP: ESCALATOR_STEP,
            STEP_NODE: STEP_NODE,
            "unsupported": END,
        },
    )
    builder.add_edge(LOGIN_STEP, END)
    for specialist in ("knowledge", "support"):
        builder.add_conditional_edges(specialist, _after_specialist, {ESCALATOR_STEP: ESCALATOR_STEP, END: END})
    builder.add_edge(ESCALATOR_STEP, END)
    builder.add_edge(STEP_NODE, EXECUTOR_NODE)
    builder.add_conditional_edges(
        EXECUTOR_NODE, _after_steps, {STEP_NODE: STEP_NODE, SYNTHESIZER_NODE: SYNTHESIZER_NODE}
    )
    builder.add_conditional_edges(
        SYNTHESIZER_NODE, _after_synthesizer, {ESCALATOR_STEP: ESCALATOR_STEP, CRITIC_NODE: CRITIC_NODE, END: END}
    )
    builder.add_conditional_edges(CRITIC_NODE, _after_critic, {REPLAN_NODE: REPLAN_NODE, END: END})
    builder.add_edge(REPLAN_NODE, EXECUTOR_NODE)  # the new Steps are the ready ones; none → Synthesizer
    return builder.compile()
