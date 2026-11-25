# 03: Dependent Step Customer Support → Knowledge, Corpus only

**What to build:** A Knowledge Step with `depends_on: [support step]` runs after that Step and uses its answer to ask a better question ("Wi-Fi setup for the model of Caixa 1"). Account data never reaches the web search.

- The Executor sends a dependent Step only after its dependency's result is in `step_results`.
- The dependent Step's input gets a "Findings from earlier Steps" block holding the dependency's **answer text** (not raw Evidence).
- The Knowledge Agent for a dependent Step is built **without `web_search`** (only `search_corpus` + `escalate_to_human` for a Merchant), enforced in code, not by prompt. Prompt variant has no web_search line.
- Dependency escalated, or its answer is empty/fallback → the dependent Step runs on its `sub_question` without findings.
- `plan_type` = `dependent` when any Step has `depends_on`.

**Blocked by:** 02

**Status:** done

- [x] Support fake's answer text appears in the dependent Knowledge Step's input; its Evidence does not
- [x] Dependent Knowledge agent's tool list has no `web_search` (asserted); a non-dependent Knowledge Step still has it
- [x] Ordering: the Knowledge Step never starts before the Support result exists
- [x] Failed/escalated dependency → Knowledge Step runs without findings
- [x] Mixed Plan with one dependent and one independent Step works

## Comments

- Dispatch (`app/graph.py`): `ready_steps(plan, step_results) -> list[PlanStep]` (not yet in `step_results`, every `depends_on` id in it, Plan order) and `send_ready_steps(state, plan=None) -> list[Send]` (plan defaults to `state["plan"]`; results from `state["step_results"]`; each task carries `findings`). `_send_steps` is gone; `_next` calls `send_ready_steps(state, plan)`. Reusable for Replan (04): append the new Steps to `plan` and call it.
- Graph: `STEP_NODE → EXECUTOR_NODE` ("executor", a no-op join that runs once per round with all parallel results merged) → conditional `_after_steps`: `send_ready_steps(state)` or `SYNTHESIZER_STEP`. A join node is needed because a conditional edge on the step node itself fires per parallel task and sees only that task's writes (would send the Synthesizer early). Unrunnable Steps (can't happen after repair) → warning, Synthesizer. The executor node adds no `steps` entry.
- Findings: `StepTask.findings: list[str]` = dependency answers via `usable_answer(result)` ("" when escalated, empty, `EMPTY_ANSWER_FALLBACK` or `LOGIN_REPLY`). `step_message(task)` = sub-question, then "Findings from earlier Steps:" and each answer, blank-line separated, as the specialist's `message` (Evidence never passed). No findings → the plain sub-question.
- Corpus only: `run_step` picks `specialists["knowledge_corpus"]` (`KNOWLEDGE_CORPUS`) for any Knowledge Step with `depends_on`, even when its findings are empty. `build_graph(..., knowledge_corpus=None)`: defaults to the `knowledge` node only so test fakes need not pass it; `build_default_graph` passes `make_knowledge(model, tools, corpus_only=True)` (filters the `web_search` tool by name; prompt `{web_tool}` slot empty). Merchant gets `search_corpus` + `escalate_to_human`, anonymous `search_corpus` only.
- `plan_type` = `dependent` was already done in 01 (`plan_type(plan)`); asserted again in the mixed-Plan test.
- Not done: `replanned` (04); escalation of a dependent Plan still only recorded in the slot (05).
- Unverified: real-model quality of findings-in-Message (no live run).
