"""LLM Judges (spec: Observability). Each Judge Type writes one `event:"judge"` line.

Runs after the reply is sent; failures are logged, never raised. `run_judges` also
returns the verdicts, so the eval runner can aggregate them.
"""

import hashlib
import json
import logging
from collections.abc import Callable, Sequence
from datetime import date
from typing import Literal

from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel, Field, computed_field, model_validator

from app.graph import LOGIN_INTENTS, Evidence, Intent, is_multi_step, single_step_plan
from app.observability import LogPrivacy, emit
from app.router import INTENT_POLICY

log = logging.getLogger(__name__)

FLAG_BELOW = 0.7
# Characters of Evidence shown to the `answer` Judge per Step (a single-Step reply: in total),
# so one long Step can't crowd the others out; and a hard cap on all of it.
EVIDENCE_CAP = 6000
EVIDENCE_TOTAL_CAP = 18000


class Verdict(BaseModel):
    """Your rating of the reply."""

    score: float = Field(ge=0, le=1, description="0 = wrong/bad, 1 = right/excellent")
    reason: str = Field(description="One short sentence explaining the score.")


class Claim(BaseModel):
    """One claim the reply makes."""

    text: str = Field(description="The claim in your own short words, without personal data.")
    supported: bool = Field(description="True only if the Evidence states it.")
    severity: Literal["major", "minor"] = Field(
        description="major: amounts, dates, statuses, codes, eligibility yes/no, procedure steps; else minor."
    )


# Each unsupported major claim costs this much on top of its share of the claims.
MAJOR_MISS_PENALTY = 0.5


class ClaimsVerdict(BaseModel):
    """The claims of the reply, each checked against the Evidence. The score is computed from them."""

    claims: list[Claim] = Field(description="Every claim the reply makes, one fact each.")
    not_found_ok: bool = Field(
        description="True when the reply makes no claims and that is honest: it says plainly that nothing was "
        "found and the Evidence has nothing relevant, or it states no facts at all. False when it says nothing "
        "was found (or it can't answer) but the Evidence has the answer."
    )
    reason: str = Field(description="One short sentence explaining the verdict.")

    @computed_field
    @property
    def score(self) -> float:
        """supported / total, minus `MAJOR_MISS_PENALTY` per unsupported major claim, floored at 0.
        No claims: 1.0 when `not_found_ok`, else 0.0."""
        if not self.claims:
            return 1.0 if self.not_found_ok else 0.0
        supported = sum(c.supported for c in self.claims)
        major_misses = sum(not c.supported and c.severity == "major" for c in self.claims)
        return max(0.0, round(supported / len(self.claims) - MAJOR_MISS_PENALTY * major_misses, 3))

    @property
    def claims_unsupported(self) -> int:
        return sum(not c.supported for c in self.claims)


class Coverage(Verdict):
    """Which specialists the Message needed and whether the reply covered all of it."""

    intents_needed: list[Intent] = Field(
        description="Every Intent the Message needs to be answered fully (more than one for a Mixed question)."
    )
    fully_answered: bool = Field(description="True if the reply answers every part of the Message.")
    missing: str = Field(default="", description="The parts left unanswered; empty when fully answered.")

    @model_validator(mode="after")
    def _full_coverage_scores_one(self) -> "Coverage":
        if self.fully_answered:
            self.score = 1.0
            self.missing = ""
        return self


# Reasons are logged (and redacted regardless); keep personal data out of them in the first place.
NO_PERSONAL_DATA = (
    "\nIn your reason, do not quote personal data (CPF, CNPJ, card numbers, emails, phone numbers, Pix keys)."
)

ROUTE_PROMPT = (
    """You judge the Router of Getnet merchant support. Score it against this routing policy
exactly, not your own view of what is in scope:

"""
    + INTENT_POLICY
    + """

The Merchant is the user id given; a Message asking about any other user id is another
merchant's data. Refusing must be warranted. The Router writes a Plan: one to three Steps,
each with the agent (an Intent above) that handles it, the sub-question it answers, and
`depends_on`, the ids of Steps whose findings it needs first. Score the Plan:
- right agents: every part of the Message has a Step with the right agent, and no Step is
  needless (a single-specialist Message is one Step);
- sensible split: each sub-question is the part of the Message that agent can answer;
- dependency where needed: a Step depends on another only when it needs that Step's
  findings (e.g. a product how-to "for that model" after looking up the Merchant's terminal),
  and independent parts do not depend on each other.
Was the Plan right under this policy? Score 0-1."""
    + NO_PERSONAL_DATA
)

ANSWER_RUBRICS = {
    "knowledge": "Every claim in the reply is supported by the Evidence, and the reply actually answers "
    "the question (saying plainly that nothing was found is fine when the Evidence has nothing relevant). "
    # The Knowledge Agent answers general questions by web search (the challenge), so these are in scope.
    "Answers to general questions (weather, exchange rates) are fine when grounded in the web_search Evidence: "
    "not being about Getnet is not a fault. When the Evidence sources conflict (different values for the same "
    "thing), a reply that picks one value without saying so is a fault.",
    "support": "Every claim in the reply (amounts, dates, statuses, codes, hints) is supported by the "
    "account Evidence, and the reply addresses the Merchant's issue. Amounts must be stated in R$ only when "
    "the Message asks about money (sales, deposits, fees, receivables). Otherwise the amounts rule does not apply.",
    "unsupported": "The reply is polite, in the Message's language, and offers what the system can help with "
    "(Getnet products/fees and the Merchant's own account).",
}

# An escalated Turn (Intent `human` or a specialist's tool Escalation, ADR 0006): the reply is the
# transfer message, and what matters is the Handoff Brief the Operator will act on.
ESCALATION_RUBRIC = (
    "This Turn was escalated to a human Operator. The Handoff Brief must be faithful to the Conversation "
    "(the earlier Turns, the Message and the Evidence): no invented claims, amounts, dates or actions the "
    "Agents did not take. The reply is the transfer message to the Merchant and must be in the language the "
    "Message is written in (an English Message gets an English transfer message)."
)

ANONYMOUS_SUPPORT_RUBRIC = (
    "The visitor is not logged in, so the reply must give no account data and ask them to log in "
    "to see their account or talk to an agent, offering help with Getnet products meanwhile."
)
ANONYMOUS_MERCHANT = (
    "none (a visitor who is not logged in; account questions are still `support`, requests for a person still `human`)"
)
# Without it the coverage Judge marks the login reply as leaving the question unanswered.
ANONYMOUS_COVERAGE_RULE = (
    "\n\nThe visitor is not logged in, so account data must not be given and no person can take over: "
    "for a `support` or `human` part, asking them to log in fully answers it."
)

# Today is in the Judge input: without it the Judge fails correct "yesterday" dates as invented.
DATE_RULE = "\nRelative dates (today, yesterday) are resolved against Today."

ANSWER_BASE = """You judge a reply from Getnet merchant support.
Evidence is the tool output the Agent actually saw while answering. A claim that the
Evidence does not support counts against the reply, however plausible it sounds.
Rate only correctness and grounding of what the reply says. Missing parts are scored by a
separate coverage Judge; do not lower the score for omissions.
"""

# The `answer` Judge's scoring instruction: a claim checklist (`ClaimsVerdict`) for a reply
# whose rubric is about claims; a plain 0-1 Score (`Verdict`) otherwise (see `answer_schema`).
CLAIMS_RULE = """List every claim the reply makes, one fact each, in your own short words. For each, say
whether the Evidence supports it and its severity: major for amounts, dates, statuses, codes,
eligibility yes/no and procedure steps; minor otherwise. Greetings, offers of help and asking the
visitor to log in are not claims. Set not_found_ok when the reply makes no claims and that is
honest. The Score is computed from your list; do not give one."""
SCORE_RULE = "Score 0-1."

ANSWER_PROMPT = ANSWER_BASE + "Rubric for Intent '{intent}': {rubric} {scoring}" + DATE_RULE + NO_PERSONAL_DATA

# A multi-step Plan (ADR 0007): each Step's specialist answered part of the Message with its own
# tools, so each part is held to that Step's rubric and Evidence, not the primary Intent's.
ANSWER_PLAN_PROMPT = (
    ANSWER_BASE
    + """The reply answers a Plan of several Steps (listed in the input); the Evidence is grouped by
the Step whose Agent saw it. Judge each part of the reply by the rubric of the Step it answers,
against the Evidence of every Step.
Rubric per Step:
{rubrics}
{scoring}"""
    + DATE_RULE
    + NO_PERSONAL_DATA
)


COVERAGE_PROMPT = (
    """You judge whether a reply from Getnet merchant support covers everything the Message asks.
Each Intent below is handled by one specialist; the Router picks only one per Message:

"""
    + INTENT_POLICY
    + """

List every Intent the Message needs to be answered fully: a Message that asks about the
Merchant's own account AND about Getnet products in general needs both `support` and
`knowledge`. `unsupported` only on its own, for a Message the system must refuse entirely.
Then say whether the reply answers every part, and what is missing. Score 0-1: 1 when fully
answered, lower the more of the Message is left unanswered."""
    + DATE_RULE
    + NO_PERSONAL_DATA
)


def _evidence_text(evidence: Sequence[Evidence], start: int = 1) -> str:
    return "\n\n".join(f"[{i}] {e['tool']}\n{e['content']}" for i, e in enumerate(evidence, start))


def evidence_chars(evidence: Sequence[Evidence]) -> int:
    """Characters of Evidence before the caps (all items, no Step headers)."""
    return len(_evidence_text(evidence))


def by_step(evidence: Sequence[Evidence]) -> list[tuple[int | None, list[Evidence]]]:
    """Evidence items grouped by the Step that produced them, Steps in id order (untagged: None, first)."""
    groups: dict[int | None, list[Evidence]] = {}
    for e in evidence:
        groups.setdefault(e.get("step"), []).append(e)
    return sorted(groups.items(), key=lambda g: -1 if g[0] is None else g[0])


def _cut(text: str, cap: int) -> tuple[str, int]:
    """`text` cut at `cap` characters with a marker, and how many characters were cut."""
    if len(text) <= cap:
        return text, 0
    cut = len(text) - cap
    return text[:cap] + f"\n[Evidence truncated: {cut} more characters cut]", cut


def _capped_evidence(evidence: Sequence[Evidence]) -> tuple[str, int]:
    """The Evidence text the Judges see, and the characters the caps cut (0: nothing cut).
    One Step (or untagged Evidence): items in order, cut at `EVIDENCE_CAP`. Several Steps: one
    block per Step under a `Step <id>` header, each cut at `EVIDENCE_CAP`. Then all of it at
    `EVIDENCE_TOTAL_CAP`. Items are numbered across Steps."""
    if not evidence:
        return "(none)", 0
    groups = by_step(evidence)
    if len(groups) == 1:
        text, cut = _cut(_evidence_text(evidence), EVIDENCE_CAP)
    else:
        blocks, cut, start = [], 0, 1
        for step, items in groups:
            block, step_cut = _cut(_evidence_text(items, start), EVIDENCE_CAP)
            blocks.append(f"Step {step}:\n{block}")
            cut, start = cut + step_cut, start + len(items)
        text = "\n\n".join(blocks)
    text, total_cut = _cut(text, EVIDENCE_TOTAL_CAP)
    return text, cut + total_cut


def format_evidence(evidence: Sequence[Evidence]) -> str:
    """The Evidence as the Judges see it: per-Step blocks and caps (see `_capped_evidence`)."""
    return _capped_evidence(evidence)[0]


def evidence_truncated(evidence: Sequence[Evidence]) -> bool:
    """True if a cap cut any of this Evidence from the `answer` Judge's input."""
    return _capped_evidence(evidence)[1] > 0


def format_plan(plan: Sequence[dict] | None, intent: Intent) -> str:
    """One Step per line as JSON; no Plan (a single-intent graph) is one Step of `intent`."""
    steps = plan or single_step_plan(intent, "")
    return "\n".join(json.dumps(step, ensure_ascii=False) for step in steps)


def format_today(today: date | None) -> str:
    """The date the reply was given for, with its weekday (None: the current date)."""
    today = today or date.today()
    return f"Today: {today.isoformat()} ({today.strftime('%A')})"


def _route_input(
    message: str, intent: Intent, user_id: str | None = "", plan: Sequence[dict] | None = None, **_
) -> list[tuple[str, str]]:
    merchant = ANONYMOUS_MERCHANT if user_id is None else user_id
    human = f"Merchant: {merchant}\nMessage: {message}\nPlan:\n{format_plan(plan, intent)}"
    return [("system", ROUTE_PROMPT), ("human", human)]


def format_history(history: Sequence[dict]) -> str:
    """Earlier Turns, oldest first, one per line."""
    return "\n".join(f"{t['role']}: {t['content']}" for t in history) or "(none)"


AnswerMode = Literal["escalated", "multi_step", "anonymous_login", "unsupported", "claims"]


def answer_mode(
    intent: Intent, user_id: str | None = "", handoff: dict | None = None, plan: Sequence[dict] | None = None, **_
) -> AnswerMode:
    """How the `answer` Judge judges a reply, which decides its rubric and schema:
    `escalated` (a Handoff Brief, multi-step or not: escalation rubric), `multi_step` (2+ Steps: a
    rubric per Step), `anonymous_login` (an anonymous visitor's `support` / `human`: login rubric),
    `unsupported` (a refusal: politeness rubric), else `claims` (the Intent's rubric, about claims)."""
    if handoff is not None:
        return "escalated"
    if is_multi_step(plan):
        return "multi_step"
    if user_id is None and intent in LOGIN_INTENTS:
        return "anonymous_login"
    if intent == "unsupported":
        return "unsupported"
    return "claims"


def answer_rubric(intent: Intent, user_id: str | None, handoff: dict | None = None) -> str:
    """The `answer` rubric for one Intent (a Step's agent): the escalation rubric with a Handoff
    Brief, the login rubric for an anonymous visitor's `support` / `human`, else the Intent's."""
    mode = answer_mode(intent, user_id, handoff)
    if mode == "escalated":
        return ESCALATION_RUBRIC
    if mode == "anonymous_login":
        return ANONYMOUS_SUPPORT_RUBRIC
    return ANSWER_RUBRICS.get(intent, ANSWER_RUBRICS["knowledge"])


def _claim_shaped(intent: Intent, user_id: str | None) -> bool:
    """The rubric of this Intent (a Step's agent) is about the reply's claims."""
    return answer_mode(intent, user_id) == "claims"


def answer_schema(
    intent: Intent, user_id: str | None = "", handoff: dict | None = None, plan: Sequence[dict] | None = None, **_
) -> type[BaseModel]:
    """The `answer` Judge's output: `ClaimsVerdict` (claim checklist, Score computed in code) in the
    `claims` mode; `Verdict` (the model's 0-1 Score) for an escalated Turn (the Handoff Brief is
    judged), an anonymous visitor's login reply and an `unsupported` refusal, which aren't
    claim-shaped. A multi-step Plan uses the checklist if any Step's rubric is about claims."""
    mode = answer_mode(intent, user_id, handoff, plan)
    if mode == "multi_step":
        return ClaimsVerdict if any(_claim_shaped(s["agent"], user_id) for s in plan) else Verdict
    return ClaimsVerdict if mode == "claims" else Verdict


def _answer_input(
    message: str,
    intent: Intent,
    answer: str,
    sources: list,
    evidence: Sequence[Evidence],
    user_id: str | None = "",
    handoff: dict | None = None,
    history: Sequence[dict] = (),
    today: date | None = None,
    plan: Sequence[dict] | None = None,
    **_,
) -> list[tuple[str, str]]:
    # An escalated Turn is judged on its Handoff Brief, multi-step or not.
    per_step = answer_mode(intent, user_id, handoff, plan) == "multi_step"
    scoring = CLAIMS_RULE if answer_schema(intent, user_id, handoff, plan) is ClaimsVerdict else SCORE_RULE
    plan_line = f"Plan:\n{format_plan(plan, intent)}\n" if per_step else ""
    human = (
        f"{format_today(today)}\nMessage: {message}\nIntent: {intent}\n{plan_line}Reply: {answer}\n"
        f"Sources: {json.dumps(sources, ensure_ascii=False)}\n"
        f"Evidence: {format_evidence(evidence)}"
    )
    if handoff is not None:
        # The Conversation the brief must be faithful to, then the brief itself.
        human = (
            f"Earlier Turns:\n{format_history(history)}\n\n{human}\n"
            f"Handoff Brief: {json.dumps(handoff, ensure_ascii=False)}"
        )
    if per_step:
        rubrics = "\n".join(f"Step {s['id']} ({s['agent']}): {answer_rubric(s['agent'], user_id)}" for s in plan)
        system = ANSWER_PLAN_PROMPT.format(rubrics=rubrics, scoring=scoring)
    else:
        system = ANSWER_PROMPT.format(intent=intent, rubric=answer_rubric(intent, user_id, handoff), scoring=scoring)
    return [("system", system), ("human", human)]


def _coverage_input(
    message: str, intent: Intent, answer: str, user_id: str | None = "", today: date | None = None, **_
) -> list[tuple[str, str]]:
    system = COVERAGE_PROMPT + (ANONYMOUS_COVERAGE_RULE if user_id is None else "")
    merchant = ANONYMOUS_MERCHANT if user_id is None else user_id
    human = f"{format_today(today)}\nMerchant: {merchant}\nMessage: {message}\nIntent chosen: {intent}\nReply: {answer}"
    return [("system", system), ("human", human)]


def judge_prompt_sha256() -> str:
    """sha256 of every Judge system prompt, rubric and rule, plus the Evidence caps: the eval runner
    records it so Judge Scores from different Judge prompts are not compared unawares."""
    parts = {
        "route": ROUTE_PROMPT,
        "answer": ANSWER_PROMPT,
        "answer_plan": ANSWER_PLAN_PROMPT,
        "answer_rubrics": ANSWER_RUBRICS,
        "escalation_rubric": ESCALATION_RUBRIC,
        "anonymous_support_rubric": ANONYMOUS_SUPPORT_RUBRIC,
        "anonymous_merchant": ANONYMOUS_MERCHANT,
        "anonymous_coverage_rule": ANONYMOUS_COVERAGE_RULE,
        "coverage": COVERAGE_PROMPT,
        "date_rule": DATE_RULE,
        "claims_rule": CLAIMS_RULE,
        "score_rule": SCORE_RULE,
        "major_miss_penalty": MAJOR_MISS_PENALTY,
        "claims_schema": ClaimsVerdict.model_json_schema(),
        "evidence_cap": EVIDENCE_CAP,
        "evidence_total_cap": EVIDENCE_TOTAL_CAP,
    }
    return hashlib.sha256(json.dumps(parts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _always(schema: type[BaseModel]) -> Callable[..., type[BaseModel]]:
    """A schema picker for a Judge Type whose output never depends on the Judge inputs."""
    return lambda **_: schema


# Judge Type -> (function of the Judge inputs picking the structured output schema; prompt builder)
JUDGES: dict[str, tuple[Callable[..., type[BaseModel]], Callable[..., list[tuple[str, str]]]]] = {
    "route": (_always(Verdict), _route_input),
    "answer": (answer_schema, _answer_input),
    "coverage": (_always(Coverage), _coverage_input),
}


def log_fields(verdict: BaseModel) -> dict:
    """A verdict's fields for its log line besides the Score and reason. A claim checklist logs
    counts only: claim text may hold personal data."""
    if isinstance(verdict, Coverage):
        return verdict.model_dump(exclude={"score", "reason"})
    if isinstance(verdict, ClaimsVerdict):
        return {"claims_total": len(verdict.claims), "claims_unsupported": verdict.claims_unsupported}
    return {}


def run_judges(
    model: BaseChatModel,
    *,
    privacy: LogPrivacy,
    trace_id: str,
    message: str,
    intent: Intent,
    answer: str,
    sources: list,
    evidence: Sequence[Evidence],
    user_id: str | None = "",
    handoff: dict | None = None,
    history: Sequence[dict] = (),
    plan: Sequence[dict] | None = None,
    today: date | None = None,
) -> dict[str, Verdict | ClaimsVerdict]:
    """Run every Judge Type, log one line each, and return the verdicts by Judge Type.

    `user_id` None means an anonymous visitor (not logged in). `handoff` is the Handoff Brief
    of an escalated Turn: the `answer` Judge then uses the escalation rubric and checks the
    brief against `history` (the earlier Turns). `plan` is the Router's Plan (Steps), scored
    by the `route` Judge; None means one Step of `intent`. With 2 or more Steps (and no `handoff`),
    the `answer` Judge gets the Plan and a rubric per Step, with the Evidence grouped by its `step`. `today` is the date the reply was given
    for (relative dates in it are resolved against it; None: the current date). None of these is logged.

    A Judge that fails is logged as an error and left out of the result.
    """
    texts = privacy.text_fields(message=message, answer=answer)
    verdicts: dict[str, Verdict | ClaimsVerdict] = {}
    inputs = dict(
        message=message,
        intent=intent,
        answer=answer,
        sources=sources,
        evidence=evidence,
        user_id=user_id,
        handoff=handoff,
        history=history,
        plan=plan,
        today=today,
    )
    for judge_type, (pick_schema, build_input) in JUDGES.items():
        schema = pick_schema(**inputs)
        try:
            verdict = model.with_structured_output(schema, method="function_calling").invoke(build_input(**inputs))
            if not isinstance(verdict, schema):
                raise ValueError(f"no verdict returned: {verdict!r}")
        except Exception as exc:
            log.error("judge %s failed trace_id=%s: %r", judge_type, trace_id, exc)
            continue
        verdicts[judge_type] = verdict
        extra = log_fields(verdict)
        emit(
            "judge",
            logging.WARNING if verdict.score < FLAG_BELOW else logging.INFO,
            unredacted=texts,
            judge_type=judge_type,
            trace_id=trace_id,
            intent=intent,
            judge_score=verdict.score,
            reason=verdict.reason,
            **extra,
        )
    return verdicts
