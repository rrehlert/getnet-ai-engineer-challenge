"""Synthesizer: one model call that turns the answers of a Plan with 2 or more Steps
into one reply in the Merchant's language (ADR 0007).

It adds no facts: only what the Steps returned. Sources and Evidence are not its
job: the graph's Synthesizer node takes them from every Step. A model error or an
empty reply gives `answer` "", and the node joins the Step answers instead.
"""

import json
import logging
import re

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import SystemMessage

from app.agents import LANGUAGE_RULE, conversation_messages
from app.graph import SYNTHESIZER_NODE, GraphState, Node, StepResult, ordered_results

log = logging.getLogger(__name__)

PROMPT = """You are the Synthesizer of Getnet's support assistant for merchants.
The Merchant's latest Message was split into parts, and each part was answered separately
by a specialist. Write ONE reply to the Merchant from those answers.

Rules:
- Use only what the answers below say (and their account hints). Add no facts of your own: no amounts,
  dates, codes, steps, product details or links that aren't there.
- Keep every useful detail of each answer, in a natural order; don't repeat greetings or sign-offs.
- Keep every concrete fact from the Customer Support part (amounts, dates, statuses, signal,
  battery, codes, hints). Shorten wording, never drop facts. Put the Merchant-specific
  diagnosis before the general procedure, and adapt the procedure to it
  (e.g. "your machine only supports 2.4 GHz").
- A Customer Support part may list "Account hints" from the Merchant's records. Keep every hint
  that applies to the Message, in the Merchant's language, even if the specialist's answer left it
  out or another part says no procedure was found (e.g. "ask the customer for another card or Pix").
  Each hint starts with the record it belongs to (a terminal, or a sale's method, amount, date and time):
  it applies only to the record named; never attach it to another sale or terminal.
- If an answer gives values that differ (e.g. two exchange rates), keep them all with their sources
  and say they differ; don't pick one.
- Add no procedure steps or menu paths: keep each menu path as the part that gave it.
- If an answer says what something needs instead of a yes or no, don't turn it into a yes or no.
  If an answer says a comparison is missing one side, say so too; don't rank the two.
- If one or more parts couldn't be found or answered, say so once, in one plain statement
  naming those parts, instead of one "not found" per part.
- A part marked "handed over to a person" is not unanswered: don't say you couldn't find or
  answer it, and leave it out; a transfer message to a person is added after your reply.{missing}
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
    """Each Step's sub-question and answer, in Step order; a Support Step adds its account hints."""
    return "\n\n".join(
        f"Part {step_id} ({r['agent']}): {r['sub_question']}\nAnswer: {part_answer(r)}{format_hints(r)}"
        for step_id, r in ordered_results(state)
    )


def format_hints(result: StepResult) -> str:
    """The account hints of a (not escalated) Support Step, one per line; "" when there are none."""
    if result["agent"] != "support" or result["escalation_reason"]:
        return ""
    hints = account_hints(result)
    return "\nAccount hints:\n" + "\n".join(f"- {h}" for h in hints) if hints else ""


def account_hints(result: StepResult) -> list[str]:
    """The `hint` / `troubleshooting_hints` texts in a Step's tool output, each prefixed with the
    record it belongs to, once each, in order. The Support Agent's answer may shorten or drop them;
    the Synthesizer gets them as written."""
    hints: list[str] = []
    for evidence in result["evidence"]:
        try:
            records = json.loads(evidence["content"]).get("records") or []
        except (ValueError, AttributeError):
            continue
        for record in records:
            if not isinstance(record, dict):
                continue
            found = record.get("troubleshooting_hints") or []
            found = [*found, record["hint"]] if record.get("hint") else found
            label = record_label(record)
            hints += [h for h in (f"{label}: {t}" for t in found if isinstance(t, str)) if h not in hints]
    return hints


def record_label(record: dict) -> str:
    """Which record a hint belongs to: a terminal by nickname and status, a sale by method, amount,
    status, date, time and decline code."""
    if record.get("nickname"):
        return f"{record['nickname']} ({record.get('status', '')})"
    sale = " ".join(str(record[k]) for k in ("payment_method", "amount") if record.get(k) is not None)
    sale = sale.replace(f" {record.get('amount')}", f" R$ {record.get('amount')}") if record.get("amount") is not None else sale
    when = " ".join(str(record[k]) for k in ("status", "date", "time") if record.get(k))
    code = f" (code {record['decline_code']})" if record.get("decline_code") else ""
    return f"{sale} {when}{code}".strip()


HANDED_OVER = "(handed over to a person: a transfer message follows your reply)"


def part_answer(result: StepResult) -> str:
    """A Step's answer as the prompt shows it: an escalated Step is handed over, not unanswered."""
    if result["escalation_reason"]:
        return HANDED_OVER
    return result["answer"].strip() or "(no answer)"


# A cheap signal, not a judge: numbers (amounts, dates, codes, signal bars, 2.4 GHz) and
# known Terminal/decline hints, each with its words in the reply languages.
NUMBER = re.compile(r"\d+(?:[.,/:]\d+)*")
HINTS = {
    "offline": ("offline",),
    "weak": ("weak", "fraco", "débil", "debil"),
    "GHz": ("ghz",),
    "another card": ("another card", "outro cartão", "outro cartao", "otra tarjeta"),
    "Pix": ("pix",),
}


def _number_keys(text: str) -> dict[str, str]:
    """Each number by its digits only (so 2.4 = 2,4 and R$ 1.817,26 = 1,817.26), first spelling kept."""
    keys: dict[str, str] = {}
    for match in NUMBER.finditer(text):
        keys.setdefault(re.sub(r"\D", "", match.group()), match.group())
    return keys


def dropped_facts(support_answer: str, reply: str) -> list[str]:
    """The numbers and known hints in a Support answer that the reply leaves out:
    numbers first, in order of appearance, then hints."""
    in_reply = _number_keys(reply)
    numbers = [n for key, n in _number_keys(support_answer).items() if key not in in_reply]
    support, said = support_answer.lower(), reply.lower()
    hints = [name for name, words in HINTS.items()
             if any(w in support for w in words) and not any(w in said for w in words)]
    return numbers + hints


def make_synthesizer(model: BaseChatModel) -> Node:
    def synthesize(state: GraphState) -> dict:
        update = {"answer": "", "steps": [SYNTHESIZER_NODE], "tokens": 0}
        try:
            reply = model.invoke([SystemMessage(system_prompt(state)), *conversation_messages(state)])
        except Exception as exc:
            log.warning("Synthesizer model call failed: %r", exc)
            return update
        usage = getattr(reply, "usage_metadata", None) or {}
        update = {**update, "answer": reply.text.strip(), "tokens": usage.get("total_tokens", 0)}
        if update["answer"]:
            update["synth_dropped_facts"] = count_dropped_facts(state, update["answer"])
        return update

    return synthesize


def count_dropped_facts(state: GraphState, reply: str) -> int:
    """How many facts of the (not escalated) Customer Support Steps the reply leaves out; a
    warning with the count only (the facts are account data). No retry: only a signal."""
    count = sum(
        len(dropped_facts(r["answer"], reply))
        for _, r in ordered_results(state)
        if r["agent"] == "support" and not r["escalation_reason"]
    )
    if count:
        log.warning("Synthesizer dropped %d Customer Support fact(s)", count)
    return count
