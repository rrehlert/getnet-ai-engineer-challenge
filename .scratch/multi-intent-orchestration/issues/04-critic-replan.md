# 04: Critic checks the reply; one Replan; honest partial answer

**What to build:** After the Synthesizer, a Critic checks each sub-question against the reply. If something is uncovered, the Router Agent replans once for the gaps only. The final reply says plainly what is still missing.

- Critic node (`app/critic.py`): one structured call, only for ≥2-Step Plans with no escalated Step. Input: sub-questions + drafted reply. Output `uncovered: list[step_id]`. Uncovered = unanswered **or** answered only with "not found". Unparseable → covered (warning).
- No gaps → END. Gaps and not `replanned` → Replan.
- Replan: the Router Agent is called with the Plan, the Step results and the uncovered ids; returns new Steps (same `Plan` schema and repair rules) for the gaps only (a reworded sub-question or the other specialist). New ids continue after the existing ones; prior results are kept; `replanned = true`.
- New Steps → Executor → Synthesizer with "state plainly any sub-question the results don't answer" → END. No second Critic. At most 1 Replan.
- `/chat` `plan` = the final Plan, including the Replan Steps. Log `replanned`.

**Blocked by:** 02

**Status:** done

- [x] Critic covered → END, the Router is called once
- [x] Critic gap → the Router is called a second time with the gaps; the new Step runs; the Synthesizer re-runs with the missing-parts rule; the Critic is called once in total
- [x] Replan never happens twice (a forced gap after Replan still ends)
- [x] One-Step Plan: the Critic fake is never invoked
- [x] Critic unparseable → treated as covered
- [x] `plan` in the response includes the Replan Steps; `replanned` logged

## Comments

- Graph (`app/graph.py`): state gains `uncovered: list[int]` (Critic) and `replanned: bool`. `build_graph(..., critic=always_covered, replanner=no_replan)`: defaults are model-free (always covered → no Replan), so existing tests need no fake. Nodes `CRITIC_STEP` ("critic", wrapper `_criticized` keeps only Plan ids, sorted, once) and `REPLAN_STEP` ("replan", wrapper `_replanned`).
- Flow: `SYNTHESIZER → _after_synthesizer`: `replanned` → END; any Step escalated (`escalated_steps(state)`) → END; else Critic. `CRITIC → _after_critic`: gaps and not `replanned` → Replan, else END. `REPLAN → EXECUTOR_NODE` (plain edge; 03's `_after_steps` sends the new, ready Steps, or the Synthesizer when none).
- Replan node: the replanner returns new Steps as `plan` with ids 1..n (as `repair_plan` gives); the node offsets ids and `depends_on` past the existing max id, drops `unsupported`/`human` Steps, appends them to `plan`, recomputes `plan_type`, sets `replanned`. Prior `step_results` kept. A dependent Replan Step (new knowledge on new support) waits via 03's dispatch (tested).
- `app/critic.py` `make_critic(model)`: `CriticOutput{uncovered}`, function_calling, system prompt = sub-questions + drafted reply, human = Message. Unparseable or model error → covered (warning). Steps `["critic"]`.
- `app/router.py` `make_replanner(model)`: same `Plan` schema, `REPLAN_PROMPT` (gaps only; reworded sub-question or the other specialist; identity rules), each Step's sub-question + answer + `Uncovered: ids`, then the conversation. Unparseable / empty / error → no new Steps (warning); the Synthesizer still re-runs with the rule. Steps `["router"]`.
- `app/synthesizer.py`: `MISSING_PARTS_RULE` added to the prompt when `replanned` (`system_prompt(state)`). `fallback_synthesizer` unchanged (joins all answers).
- `/chat`: `plan` is the final Plan (Replan Steps included); added `replanned: bool` (scripts/scenarios.py already read it). Request log line: `replanned`. Production (`app/main.py`) passes `make_critic(model)` / `make_replanner(model)` on `LLM_MODEL`.
- Extension point for 05: add the escalation branch in `_after_synthesizer` (replace the `escalated_steps(state)` → END line with `ESCALATOR_STEP`, add it to the path map). Critic is already skipped when a Step escalated.
- Left out / unverified: no live run (Critic and Replan prompt quality on the real model unchecked). "critic" appears in the log line's `tools` (like "synthesizer" already did). A provider rate limit inside the Critic/Replan is swallowed (covered / no new Steps), not a 503. New Steps cap at `MAX_STEPS` per Replan (Plan can reach 6 Steps).
- Tests: `tests/test_critic.py` (graph + /chat + log), `tests/test_critic_model.py`, `tests/test_replan.py`, one in `tests/test_synthesizer.py`.
