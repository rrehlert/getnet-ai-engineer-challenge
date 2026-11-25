# 01: Router Agent returns a Plan; one-Step Plan = today's path

**What to build:** The Router Agent returns a Plan of Steps instead of one Intent, in the same single structured call. One-Step Plans behave exactly as today. `/chat` and the request log expose the Plan. Multi-step execution is ticket 02: until then, a Plan with 2 or more Steps runs only its first Step (temporary, logged).

- `Step {id, agent: Intent, sub_question, depends_on: list[int]}`, `Plan {steps, reply}` in `app/router.py`, via `with_structured_output(Plan, include_raw=True, method="function_calling")`.
- Prompt: the existing Intent policy, identity and history rules, plus splitting rules: one Step per specialist part; `depends_on` only when a Knowledge part needs Customer Support's facts; `unsupported`/`human` only as a Plan's only Step; sub-questions in the Merchant's language; at most 3 Steps.
- Repair (never fail, warnings logged): >3 Steps → first 3; `unsupported`/`human` mixed with others → that Step only; invalid `depends_on` (missing id, cycle, not Knowledge→Support, >1 link) → dropped; unparseable or empty → one `knowledge` Step with the whole Message. Refusal `reply` handling as today.
- State: `plan`; `intent` = first Step's agent (primary). `_next` reads the Plan.
- `ChatResponse` gains `intents` (Plan order, deduplicated) and `plan` (`[{id, agent, sub_question, depends_on}]`); `intent`/`agent` unchanged; both empty when the graph didn't run.
- Request log: `plan` (ids, agents, `depends_on`), `plan_type` (`single | parallel | dependent`); `sub_question` follows the `LOG_MESSAGES` mode like the Message.

**Blocked by:** none

**Status:** ready-for-agent

- [ ] Fake model returns a one-Step Plan → same nodes, `steps`, `tokens`, answer as today (existing graph/router tests pass unchanged or adapted 1:1)
- [ ] Each repair rule has a test
- [ ] `/chat` returns `intents` and `plan`; `intent` is the first Step's
- [ ] `sub_question` absent from captured logs under the redacting mode; `plan_type` logged
- [ ] No real LLM calls in tests

## Comments
