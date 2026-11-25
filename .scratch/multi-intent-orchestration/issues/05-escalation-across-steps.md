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

### Code review fixes (branch `mio-review-fixes`)

- Corpus-only fails closed: `build_graph` without `knowledge_corpus` → a dependent Knowledge Step raises, never the web agent. Corpus-only toolset is an allowlist (`search_corpus`); `main` builds it from `search_corpus` only.
- Replan capped: merged Plan ≤ 3 Steps (`replan_room`); the Replan prompt says how many; extra Steps cut (dependency on a cut Step dropped); full Plan → no Replan.
- Anonymous mixed Plan: login-answered Steps left out of the Critic input (none left → no Critic call), so never a Replan.
- Request log `tools` leaves out `synthesizer`, `critic`, `replan`.
- Events panel `KEY_FIELDS` gains `plan_type`, `replanned`.
- Naming: `StepTask` → `StepInput`; `SYNTHESIZER_STEP`/`CRITIC_STEP`/`REPLAN_STEP` → `*_NODE`; `StepResult.steps` → `trace`.
- Dedup: `single_step_plan` (graph, router fallback, route Judge; sync test with `scripts/scenarios.py`); `plan_type` set once (`_planned`), reused by the log; router `identity()`; unsupported/human Replan Steps dropped in the replanner only; `agent_for_result` (main, log, eval); eval `_fact_rate` / `_plan_types` reused.
- Spec: accepted deviations recorded.
