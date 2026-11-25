# 01: Router Agent returns a Plan; one-Step Plan = today's path

**What to build:** The Router Agent returns a Plan of Steps instead of one Intent, in the same single structured call. One-Step Plans behave exactly as today. `/chat` and the request log expose the Plan. Multi-step execution is ticket 02: until then, a Plan with 2 or more Steps runs only its first Step (temporary, logged).

- `Step {id, agent: Intent, sub_question, depends_on: list[int]}`, `Plan {steps, reply}` in `app/router.py`, via `with_structured_output(Plan, include_raw=True, method="function_calling")`.
- Prompt: the existing Intent policy, identity and history rules, plus splitting rules: one Step per specialist part; `depends_on` only when a Knowledge part needs Customer Support's facts; `unsupported`/`human` only as a Plan's only Step; sub-questions in the Merchant's language; at most 3 Steps.
- Repair (never fail, warnings logged): >3 Steps → first 3; `unsupported`/`human` mixed with others → that Step only; invalid `depends_on` (missing id, cycle, not Knowledge→Support, >1 link) → dropped; unparseable or empty → one `knowledge` Step with the whole Message. Refusal `reply` handling as today.
- State: `plan`; `intent` = first Step's agent (primary). `_next` reads the Plan.
- `ChatResponse` gains `intents` (Plan order, deduplicated) and `plan` (`[{id, agent, sub_question, depends_on}]`); `intent`/`agent` unchanged; both empty when the graph didn't run.
- Request log: `plan` (ids, agents, `depends_on`), `plan_type` (`single | parallel | dependent`); `sub_question` follows the `LOG_MESSAGES` mode like the Message.

**Blocked by:** none

**Status:** done

- [x] Fake model returns a one-Step Plan → same nodes, `steps`, `tokens`, answer as today (existing graph/router tests pass unchanged or adapted 1:1)
- [x] Each repair rule has a test
- [x] `/chat` returns `intents` and `plan`; `intent` is the first Step's
- [x] `sub_question` absent from captured logs under the redacting mode; `plan_type` logged
- [x] No real LLM calls in tests

## Comments

- Interface: `app/graph.py` has `PlanStep` (TypedDict `{id, agent, sub_question, depends_on}`), `PlanType`, `plan_type(plan)`, `plan_intents(plan)`, `MAX_STEPS`, `ALONE_INTENTS`. `GraphState` gains `plan` and `plan_type`; both are always in the graph result (eval can read `result["plan"]` / `result["plan_type"]`).
- `app/router.py`: Pydantic `Step`, `Plan` (structured output), `repair_plan(steps, message)`, `fallback_plan(message)`. `Route` is gone.
- `build_graph` wraps the Router node (`_planned`): the update always carries `plan`, `plan_type` and `intent` = first Step's agent. A Router that sets only `intent` (the many test fakes) gets a one-Step Plan of the whole Message, so existing fakes in other test files run unchanged. `_next` reads `plan[0]`. A Plan with ≥2 Steps logs "running only the first Step" (ticket 02 replaces this).
- Repair order: empty → knowledge fallback; `unsupported`/`human` mixed → that Step alone (before the Step limit, so a refusal part past Step 3 is never cut off); >3 → first 3; ids renumbered 1..n, `depends_on` remapped; blank sub-question → whole Message (not in the ticket; added so a Step never runs on empty text); invalid `depends_on` → dropped. Cycles can't survive the Knowledge→Support rule, so they're covered by it.
- The first Step's specialist still gets the whole Message, not its `sub_question` (today's path; per-Step input is ticket 02).
- Log line: `plan` (ids, agents, `depends_on`, and `sub_question` / `sub_question_length` per `LOG_MESSAGES`), `plan_type`; `[]` / `null` when the graph didn't run. Not done here: `replanned` (ticket 03/04).
- `intents` / `plan` are `[]` (not null) when the graph didn't run.
- Unverified: the new prompt's splitting behaviour on the real model (no live run; ticket's live check comes later).
