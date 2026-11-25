# 02: Executor runs Steps in parallel; Synthesizer writes one reply

**What to build:** A Plan with 2 or more independent Steps runs every Step in parallel and the Merchant gets one reply in their language, with every Step's Sources.

- Conditional edge after the Router: one Step → today's edge; ≥2 → `Send` per Step to a step node that runs the existing specialist with a per-Step input (history + `sub_question` as the current Message).
- Per-Step result slots via a reducer: `step_results[step_id] = {agent, sub_question, answer, sources, evidence, escalation_reason, steps, tokens}`. `steps`/`tokens` keep accumulating.
- Anonymous visitor: a `support` Step's answer is `LOGIN_REPLY`, no model call; the other Steps run.
- Synthesizer node (`app/synthesizer.py`): one model call, only for ≥2 Steps. Input: Message, history, each Step's sub-question and answer. One reply in the Merchant's language (`LANGUAGE_RULE`), no new facts, one plain "not found" statement instead of one per Step. `sources` = `dedup_sources` across Steps; `evidence` = concatenation. Model error or empty → Step answers joined with a blank line (warning). Then END (the Critic arrives in 04).
- `agent` for a synthesized reply = `router`.
- Remove 01's "first Step only" stopgap.

**Blocked by:** 01

**Status:** done

- [x] Two fake specialists both run (order-independent); both results in their slots; the Synthesizer gets both
- [x] Sources deduplicated across Steps; evidence from both reaches the Judges' input
- [x] Same agent twice (two Knowledge Steps) works
- [x] One-Step Plan: the Synthesizer fake is never invoked
- [x] Synthesizer fallback on error/empty output
- [x] Anonymous mixed Plan: login text for the support Step, Knowledge answered, nothing stored
- [x] `/chat` `agent: router` for a synthesized reply

## Comments

- Graph (`app/graph.py`): `_next` returns `_send_steps(state, plan)` (one `Send(STEP_NODE, StepTask)` per Step) when `is_multi_step(plan)`; one Step is unchanged (whole Message, no Synthesizer). Step node = `_step_node(specialists)` → `run_step(task, specialists)`; `StepTask = {step, user_id, history}` (node added with `input_schema=StepTask`). `step_state(task)` builds the specialist input (history + `sub_question` as `message`, `intent` = Step agent). Slots: `step_results` with reducer `merge_step_results`; `StepResult` TypedDict. `steps`/`tokens` go both into the slot and the state totals.
- Specialists in the step node are the same `_never_empty`-wrapped nodes as the single path: an empty answer becomes `EMPTY_ANSWER_FALLBACK`; an anonymous escalation is dropped. Anonymous `support`/`human` Step → `login_reply` (steps `["login"]`, no tokens).
- Synthesizer node `_synthesized(synthesizer)`: the injected synthesizer writes `answer`/`steps`/`tokens`; the node sets `sources` = `dedup_sources` over Steps and `evidence` = concatenation (Step id order, `ordered_results`); empty answer → `joined_answers` (warning "Synthesizer gave no reply"). `app/synthesizer.py` `make_synthesizer(model)`: one `model.invoke`, system prompt with each Step's sub-question + answer (`format_parts`), then `conversation_messages(state)`; any exception → warning + `answer ""` (node falls back). `build_graph(..., synthesizer=fallback_synthesizer)` default is model-free (joins answers), so existing tests need no fake; production passes `make_synthesizer(model)` (`LLM_MODEL`).
- `agent_for(..., synthesized=is_multi_step(plan))` → `router`; used in `/chat`, the log line and `scripts/eval.py` (escalated still wins → `escalator`).
- Extension points:
  - 03 (dependent): `_send_steps` currently sends every Step, `depends_on` ignored (dependent Plans run in parallel). Send only independent Steps there; then replace the plain edge `STEP_NODE → SYNTHESIZER_STEP` (in `build_graph`) with a conditional edge that sends the dependent Step once its dependency's slot is in `step_results`, else the Synthesizer. Findings block + Corpus-only Knowledge: add a `"knowledge_corpus"` (or similar) entry to the `specialists` dict passed to `_step_node`, and pick it / extend `step_state` in `run_step` when the Step has `depends_on` (`StepTask` can carry the findings).
  - 04 (Critic/Replan) and 05 (escalation): `_after_synthesizer(state)` (always `END` now; its path map in `build_graph` is `{END: END}` — add the new targets). A Step's escalation is only recorded in its slot (`escalation_reason`, answer ""), the Synthesizer sees "(no answer)" for it; no Escalator runs for multi-step yet (05).
- Left out: Critic, Replan, dependent ordering, multi-step escalation (tickets 03–05). `replanned` not added.
- Unverified: Synthesizer prompt quality on the real model (no live run); a provider rate limit inside the Synthesizer is swallowed into the fallback (by spec), not a 503.
- Test changes: `tests/test_graph.py` stopgap test replaced by "runs every Step then the Synthesizer"; `tests/test_chat_api.py` 3-Step Plan now expects `agent: router`. New: `tests/test_executor.py`, `tests/test_synthesizer.py`, one anonymous test in `tests/test_anonymous.py`.
