# Spec: Multi-intent orchestration

Status: ready-for-agent

Run: improvement run, see `IMPROVEMENT_RUN_DIARY.md` (session 6). Vocabulary: `GLOSSARY.md` (Plan, Step, Executor, Synthesizer, Critic, Replan, Router Agent, Intent, Mixed question). Decisions: `docs/adr/` (0007 planned graph with one bounded Replan; 0005 identity; 0006 takeover).
Builds on: B1 coverage Judge and baseline (`evals/baseline.json`), B4 Escalation. Challenge: L21 Router Agent picks "which specialized agent (or sequence of agents)" and manages "the workflow and data flow between agents"; L5 agents "cooperate".

## Problem Statement

The Router Agent picks exactly one Intent per Message. A Mixed question ("Why is my Caixa 1 offline, and how do I set up Wi-Fi?") reaches one specialist and gets half an answer, even though routing is scored 100% correct. Baseline: 24% of runs are Mixed questions and 92% of those are answered incompletely (session 4 re-run: 18% / 75%). The threshold for building this (≥10% and ≥50%) was fixed before the data.

Even with two specialists running, nothing splits the Message into parts (P2). One specialist can't use the other's results: the right fix for a declined sale depends on why it was declined (P3). Nothing merges two answers into one reply (P4). Nothing checks the reply against the question before it is sent (P5). A "not found" is final, with no retry (P6). The eval can't score any of this (P7).

## Solution

- The **Router Agent** returns a **Plan** instead of one Intent, in the same single structured call. A Plan has up to 3 **Steps** `{id, agent, sub_question, depends_on}`.
- A one-Step Plan takes today's path exactly: same nodes, same cost.
- With 2 or more Steps, the **Executor** (graph code) runs them: in parallel, or Customer Support → Knowledge when a Step depends on another. That dependent Knowledge Step gets Support's answer and searches the Corpus only.
- The **Synthesizer** turns the Step answers into one reply. The **Critic** lists the sub-questions left uncovered. If there is a gap, the Router Agent replans once, for the gaps only, and the Synthesizer writes the final reply, saying plainly what is still missing.
- When any Step escalates, the other parts are still answered: the Synthesizer's reply plus the transfer. The Escalator sees every Step's Evidence.
- The eval scores Plans, adds dependent scenarios, and reports by plan type.

```
START → Router Agent (Plan)
  ├─ unsupported / human / anonymous login → as today
  ├─ 1 Step  → specialist → END (or Escalator)                         ← today's path
  └─ ≥2 Steps → Executor: parallel | Support → Knowledge (Corpus only)
                  → Synthesizer
                      ├─ any Step escalated → Escalator → END            (no Critic)
                      └─ Critic ─ covered → END
                               └─ gaps → Router Agent (Replan, gaps only) → Executor → Synthesizer* → END
                                         (* states what is still missing; no second Critic)
```

## User Stories

1. As a Merchant, I want a Mixed question answered in full, so that I don't have to ask twice.
2. As a Merchant, I want one reply in my language, so that I don't read two bots taking turns.
3. As a Merchant, I want the product answer to fit my case (my Terminal's model, my decline reason), so that the advice applies to me.
4. As a Merchant, I want the system to try again when part of my question wasn't found, so that I get the answer when it exists.
5. As a Merchant, I want to be told plainly which part couldn't be answered, so that I know what's missing.
6. As a Merchant, I want the answerable parts answered even when another part is escalated, so that I don't wait for a person for everything.
7. As a Merchant, I want a single-topic question to be as fast and cheap as before, so that the new path costs nothing when it isn't needed.
8. As an anonymous visitor, I want the product part of a mixed question answered, plus a login hint for the account part, so that I am not refused outright.
9. As a security reviewer, I want account data from Customer Support never to reach the web search, so that personal data stays in the system.
10. As an Operator, I want the Handoff Brief to include every Step's Evidence, so that I see the whole case.
11. As a client developer, I want `/chat` to keep `intent` and `agent`, with the Plan added, so that existing clients keep working.
12. As an evaluator, I want the Plan in events and in the eval records, so that the orchestration decision can be checked.
13. As an evaluator, I want plan accuracy against labelled scenarios, so that I can measure decomposition, not only routing.
14. As an evaluator, I want coverage, facts, tokens and latency by plan type (single / parallel / dependent), so that the cost of each path is known.
15. As an evaluator, I want success thresholds fixed before the re-run, so that the result isn't judged after seeing it.

## Implementation Decisions

**Plan (Router Agent)**
- `Step`: `id` (int, 1-based), `agent` (an Intent: `knowledge | support | unsupported | human`), `sub_question` (str, in the Merchant's language), `depends_on` (list of ids, optional). `Plan`: `steps: list[Step]`, `reply` (refusal, only for `unsupported`).
- Same mechanism as `Route` today: `with_structured_output(Plan, include_raw=True, method="function_calling")`. Intent policy, identity rules and history handling carry over. The prompt adds splitting rules: one Step per specialist part; a dependent Step only when the Knowledge part needs Support's facts; `unsupported`/`human` only as a Plan's only Step.
- Limits and repair (never fail): at most 3 Steps (keep the first 3 and log a warning). The same agent may appear twice (e.g. "Get Clássica vs Get Smart"). A Plan containing `unsupported` or `human` becomes that single Step. Invalid `depends_on` (missing id, cycle, anything other than Knowledge depending on Support, more than one link) → dropped, the Step runs in parallel, warning logged. Unparseable output → one `knowledge` Step with the whole Message (as today). Empty Plan → same fallback.
- State: `plan` (list of Steps). `intent` stays and is set to the first Step's agent (primary Intent).

**Executor (graph code)**
- One Step → the existing conditional edge to that specialist, unchanged (`_next` reads the single Step). No Synthesizer, no Critic.
- 2 or more Steps → a conditional edge returning `Send` per independent Step. A dependent Step is sent after its dependency's result is in the state. Each Step writes to its own slot through a reducer: `step_results: {step_id: {agent, sub_question, answer, sources, evidence, escalation_reason, steps, tokens}}`.
- A Step runs the existing specialist node with a per-Step input: the history (last 10 Turns), plus the `sub_question` as the current Message. For a dependent Step, a "Findings from earlier Steps" block carries the dependency's **answer text** (not its raw Evidence).
- A dependent Knowledge Step gets **no web tool** (Corpus only), enforced in code by a separate agent built without `web_search`, not by prompt (ADR 0007).
- Dependency failed (Support escalated, or its answer is empty/fallback): the dependent Step still runs on its `sub_question`, with no findings.
- Anonymous visitor: a `support` (or `human`) Step becomes the fixed `LOGIN_REPLY` as its answer, with no model call. The other Steps run. `human` can't be mixed (above), so in practice this covers `support`.
- `steps` and `tokens` keep accumulating across all nodes, Steps included.

**Synthesizer**
- One model call, only for Plans with 2 or more Steps. Input: the Message, history, and each Step's sub-question and answer. Output: one reply in the Merchant's language (`LANGUAGE_RULE`). No greetings repeated, no new facts: only what the Steps returned. Each Step's "couldn't find" disclaimer is merged into one plain statement.
- `sources` = deduplicated union across Steps (`dedup_sources`). `evidence` = concatenation across Steps.
- After a Replan it gets the original and the new Step results, plus the rule "state plainly any sub-question the results don't answer".
- Fallback: model error or empty output → concatenate the Step answers, separated by a blank line (logged warning).

**Critic + Replan**
- Critic: one structured call, only for Plans with 2 or more Steps, only when no Step escalated. Input: the Steps' sub-questions + the drafted reply. Output: `uncovered: list[step_id]`. A sub-question counts as uncovered if the reply doesn't answer it **or** only says it wasn't found. Unparseable → treated as covered (logged).
- No gaps → END. Gaps on the first pass → Replan.
- Replan: the Router Agent is called again with the Plan, the Step results and the uncovered ids. It returns new Steps (same `Plan` schema, same repair rules) for the gaps only: a reworded sub-question, or the other specialist. New Step ids continue after the existing ones. Prior Step results are kept. The new Steps run through the Executor, then the Synthesizer (above) → END. **At most 1 Replan**, and no second Critic.
- A `replanned` flag in state prevents a second round.

**Escalation across Steps**
- Any Step may set `escalation_reason` (existing `escalate_to_human` tool).
- Multi-step: the other Steps still run and the Synthesizer still writes the reply for the answered parts. Then Escalator, with no Critic. The Escalator gets every Step's Evidence and Sources and the escalation reason(s).
- The Merchant sees the Synthesizer's reply followed by the transfer message, as one `assistant` Turn (`answer` = synthesized reply + blank line + transfer message). Mode `waiting_human` as today.
- Single-Step escalation is unchanged (the specialist's draft is discarded, as today).
- Anonymous visitors never escalate (as today).

**API, store, events**
- `ChatResponse` keeps `intent` (primary) and `agent`. It gains `intents: list[Intent]` (Plan order, deduplicated) and `plan: list[{id, agent, sub_question, depends_on}]` (final, including Replan Steps). Both are null/empty when the graph didn't run (Mode not `bot`).
- `agent`: one-Step Plans as today (`agent_for`). Synthesized replies → `router`. Escalated multi-step → `escalator`.
- Turns store the primary Intent, unchanged. No schema migration.
- Request log line: `plan` = Step ids, agents and `depends_on`. `sub_question` is derived from the Message, so it follows the `LOG_MESSAGES` mode exactly like the Message (redacted/omitted). Also logged: `replanned` (bool) and `plan_type` (`single | parallel | dependent`). The Operator events panel shows what the log line has.

**Quality (Judges)**
- `route` Judge: scores the Plan (right agents, sensible split, dependency where needed) instead of one Intent. Input gains the Plan.
- Answer and coverage Judges are unchanged. They see the final reply and all Evidence.

**Eval**
- Records gain `plan`, `plan_type`, `replanned`.
- `routing_ok`: pass when the set of Plan agents ⊇ the scenario's needed Intents (single-intent scenarios: the set equals `{expected intent}`).
- **Plan accuracy**: the set of Plan agents == the labelled `intents_needed`. Reported overall and per scenario.
- New scenarios (dependent, Merchant `cliente1988`, which has declines and Caixa 1): "Why was my last sale declined and how do I fix it?" and "Caixa 1 is offline: how do I set up Wi-Fi on that model?". `intents_needed: [support, knowledge]`, facts from the fixture + Corpus. The dataset hash changes; deltas vs the baseline are not like-for-like.
- Report by `plan_type`: runs, coverage mean, fact pass rate, tokens mean, latency p50/p90.
- **Success thresholds (fixed before the re-run)**:
  - Mixed incomplete rate ≤ 40% (baseline 92%, session-4 run 75%).
  - Single-Step scenarios: facts within −5pp of the baseline, routing 100%.
  - Plan accuracy ≥ 90% on labelled scenarios.
  - Tokens and latency per plan type are reported, with no threshold.

**Unchanged**
- Model: `LLM_MODEL` for every node (no `ROUTER_MODEL`).
- Agents: Router, Knowledge, Customer Support, Escalator. Synthesizer and Critic are model nodes of the Router Agent's workflow, not Agents (Glossary).

## Testing Decisions

- Fake models and fake specialist nodes only; no real LLM calls. Prior art: `tests/test_graph*.py`, `tests/test_router*.py`, `tests/test_knowledge.py`, `tests/test_support.py`.
- **Plan parsing and repair**: >3 Steps truncated; `unsupported`/`human` mixed with others → that Step only; invalid `depends_on` (cycle, missing id, Knowledge → Knowledge, Support depending on Knowledge) dropped; unparseable → one `knowledge` Step.
- **Single-Step regression**: for every existing graph test, a one-Step Plan produces the same nodes, `steps`, `tokens` and answer as before; no Synthesizer or Critic call (the fake asserts it is never invoked).
- **Parallel**: two fake specialists both run (order-independent); each result in its own slot; the Synthesizer receives both; Sources are deduplicated across Steps.
- **Dependent**: the Support fake's answer appears in the Knowledge Step's input; the dependent Knowledge agent has no `web_search` tool (asserted on its tool list); a failed/escalated dependency → the Knowledge Step runs without findings.
- **Critic/Replan**: Critic says covered → END, no Replan. Critic lists a gap → the Router is called a second time with the gaps, the new Step runs, the Synthesizer re-runs with the "state what's missing" rule, no second Critic. A Replan never happens twice.
- **Escalation**: one Step escalates in a 2-Step Plan → the other Step still answered, Escalator gets both Steps' Evidence, `answer` = reply + transfer, Mode `waiting_human`, no Critic call.
- **Anonymous**: a mixed Plan with `support` → login text as that Step's answer, Knowledge Step answered, Synthesizer merges, nothing stored.
- **API/logs**: `intents`, `plan`, primary `intent`, `agent: router` for a synthesized reply; `sub_question` absent from captured logs under the redacting `LOG_MESSAGES` mode.
- **Eval**: `routing_ok` superset rule, plan accuracy, `plan_type` breakdown, on hand-built records.
- Live check: the 4 labelled Mixed scenarios + the 2 dependent ones through `scripts/scenarios.py` on a throwaway stack, then the full eval re-run vs the baseline.

## Out of Scope

- A supervisor loop, more than one Replan, chains longer than one link, Knowledge → Support dependencies.
- A separate `ROUTER_MODEL`; per-node latency (`node_latency_ms`); streaming.
- Answer Judge calibration (Next improvements in `private/HANDOFF_ORCHESTRATION_SESSION.md`).
- Keeping the specialist's explanation on a single-Step escalation (open from session 5).
- Storing the Plan on the Turn.

## Further Notes

- Decisions from the session 6 grilling (2026-11-25): Q1–Q23 in the diary.
- The Critic is in the graph, before the reply is sent. The coverage Judge stays offline/post-hoc and still measures the result independently.

## Accepted deviations (code review)

- Replan: an `unsupported` or `human` Step the Router Agent returns on a Replan is dropped (logged), not made a single-Step Plan: a refusal or a transfer in the middle of an answer makes no sense.
- `/chat` also returns `replanned` (bool), as the request log does.
- Repair details: a blank `sub_question` becomes the whole Message; Step ids are renumbered 1..n in Plan order (dependencies follow).
- The 3-Step limit holds for the merged Plan: a Replan only gets room for `3 - len(plan)` new Steps (extra ones cut, a dependency on a cut Step dropped); a full Plan is never replanned.
- A dependent Knowledge Step with no Corpus-only Knowledge Agent fails closed (the run raises), never falling back to the web-capable one.
- An anonymous visitor's login-answered Steps are covered by the login reply: the Critic never checks them, so they never trigger a Replan.
