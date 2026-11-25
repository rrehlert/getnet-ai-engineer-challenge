# 05: Escalation across Steps: answer the rest, then transfer

**What to build:** When one Step of a multi-step Plan escalates, the other parts are still answered. The Merchant gets that reply plus the transfer message, and the Escalator's Handoff Brief covers every Step.

- Multi-step: Steps that set `escalation_reason` don't stop the others. Synthesizer over the answered Steps → Escalator (no Critic, no Replan).
- Escalator input: every Step's Evidence and Sources and the escalation reason(s).
- `answer` = synthesized reply + blank line + transfer message; one `assistant` Turn; Mode `waiting_human`; `agent: escalator`.
- Single-Step escalation unchanged. Anonymous visitors never escalate (as today).

**Blocked by:** 02 (conflicts with 04 on the post-Synthesizer edge: run after 04 or merge carefully)

**Status:** done

- [x] 2-Step Plan, Support escalates → Knowledge still answered; Escalator gets both Steps' Evidence; answer = reply + transfer; Mode `waiting_human`; Handoff opened
- [x] No Critic call when a Step escalated
- [x] Single-Step escalation tests unchanged
- [x] Anonymous mixed Plan never escalates

## Comments

- Graph (`app/graph.py`): `_after_synthesizer` → `ESCALATOR_STEP` when `escalated_steps(state)` (checked before `replanned`, so a Replan Step that escalates also hands over); path map gains it. No Critic, no Replan after an escalation.
- Escalator node is now `_escalating(escalator)`: one Step / `human` Intent → the injected escalator unchanged. Multi-step with escalated Steps → escalator gets `escalation_reason` = `step_reasons(state)` (escalated Steps' reasons, Step order, "; "-joined); `evidence`/`sources` are already every Step's (set by the Synthesizer). `answer` = synthesized reply + blank line + transfer message (reply empty → transfer only).
- `app/escalator.py`: `format_steps(state)` adds to the prompt, for multi-step only, each Step (agent, sub-question, answered/escalated + reason) and the reply already given; `attempted` rule mentions that reply. Single-Step prompt unchanged (the discarded draft never shown; tested).
- `app/main.py` / `app/observability.py`: no change needed (brief present → `escalate` transaction, Mode `waiting_human`, `agent: escalator`; one `assistant` Turn with the combined answer).
- Anonymous: escalation already dropped per Step by `_never_empty` (ticket 02), so a mixed anonymous Plan never reaches the Escalator (tested).
- Tests: `tests/test_multi_step_escalation.py` (graph, /chat store + Handoff, anonymous, Escalator prompt). Existing single-Step escalation tests unchanged.
- Unverified: real-model Handoff Brief quality for multi-step (no live run).
