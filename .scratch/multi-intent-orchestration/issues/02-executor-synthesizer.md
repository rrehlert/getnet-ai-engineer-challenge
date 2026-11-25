# 02: Executor runs Steps in parallel; Synthesizer writes one reply

**What to build:** A Plan with 2 or more independent Steps runs every Step in parallel and the Merchant gets one reply in their language, with every Step's Sources.

- Conditional edge after the Router: one Step → today's edge; ≥2 → `Send` per Step to a step node that runs the existing specialist with a per-Step input (history + `sub_question` as the current Message).
- Per-Step result slots via a reducer: `step_results[step_id] = {agent, sub_question, answer, sources, evidence, escalation_reason, steps, tokens}`. `steps`/`tokens` keep accumulating.
- Anonymous visitor: a `support` Step's answer is `LOGIN_REPLY`, no model call; the other Steps run.
- Synthesizer node (`app/synthesizer.py`): one model call, only for ≥2 Steps. Input: Message, history, each Step's sub-question and answer. One reply in the Merchant's language (`LANGUAGE_RULE`), no new facts, one plain "not found" statement instead of one per Step. `sources` = `dedup_sources` across Steps; `evidence` = concatenation. Model error or empty → Step answers joined with a blank line (warning). Then END (the Critic arrives in 04).
- `agent` for a synthesized reply = `router`.
- Remove 01's "first Step only" stopgap.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] Two fake specialists both run (order-independent); both results in their slots; the Synthesizer gets both
- [ ] Sources deduplicated across Steps; evidence from both reaches the Judges' input
- [ ] Same agent twice (two Knowledge Steps) works
- [ ] One-Step Plan: the Synthesizer fake is never invoked
- [ ] Synthesizer fallback on error/empty output
- [ ] Anonymous mixed Plan: login text for the support Step, Knowledge answered, nothing stored
- [ ] `/chat` `agent: router` for a synthesized reply

## Comments
