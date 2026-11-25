# 05: Escalation across Steps: answer the rest, then transfer

**What to build:** When one Step of a multi-step Plan escalates, the other parts are still answered. The Merchant gets that reply plus the transfer message, and the Escalator's Handoff Brief covers every Step.

- Multi-step: Steps that set `escalation_reason` don't stop the others. Synthesizer over the answered Steps → Escalator (no Critic, no Replan).
- Escalator input: every Step's Evidence and Sources and the escalation reason(s).
- `answer` = synthesized reply + blank line + transfer message; one `assistant` Turn; Mode `waiting_human`; `agent: escalator`.
- Single-Step escalation unchanged. Anonymous visitors never escalate (as today).

**Blocked by:** 02 (conflicts with 04 on the post-Synthesizer edge: run after 04 or merge carefully)

**Status:** ready-for-agent

- [ ] 2-Step Plan, Support escalates → Knowledge still answered; Escalator gets both Steps' Evidence; answer = reply + transfer; Mode `waiting_human`; Handoff opened
- [ ] No Critic call when a Step escalated
- [ ] Single-Step escalation tests unchanged
- [ ] Anonymous mixed Plan never escalates

## Comments
