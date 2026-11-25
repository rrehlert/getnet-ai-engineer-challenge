# Orchestration run diary

Feature log for `multi-intent-orchestration` (B5, expanded), the response to the 8.4 feedback's weakest item: **Agentic Reasoning & Orchestration 6.8** ("Router → um specialist"; no planner, decomposition, Support → Knowledge, critic, synthesis or observe → replan).

- **Clock, tags, checkpoints:** [`IMPROVEMENT_RUN_DIARY.md`](IMPROVEMENT_RUN_DIARY.md), session 6 onwards. This file has no clock of its own, and its edits are off the clock.
- **Spec and tickets:** `.scratch/multi-intent-orchestration/`. **Decision:** `docs/adr/0007-planned-graph-with-bounded-replan.md`. **Terms:** `GLOSSARY.md` (Orchestration).

## Problem and evidence

- Challenge L21: the Router Agent picks "which specialized agent (or sequence of agents)" and manages "the workflow and data flow between agents". Before: one Intent per Message.
- Baseline (`evals/baseline.json`): 24% of runs are Mixed questions, 92% of those answered incompletely (session 4 re-run: 18% / 75%). The threshold (≥10% and ≥50%) was fixed before the data. The coverage Judge agreed 12/12 with the labelled Mixed scenarios.
- Examples: ef54618a Caixa 1 offline + Wi-Fi → Support only, coverage 0.42. fa42d2a0 Get Clássica vs Smart → "not found" returned as final, coverage 0.6.

## Design

Router Agent returns a Plan (≤3 Steps) → Executor (parallel `Send`, or Customer Support → Knowledge) → Synthesizer → Critic → at most 1 Replan → honest partial answer. A one-Step Plan takes today's path. Why not a supervisor loop: ADR 0007.

## Success thresholds (fixed 2026-11-25, before any run)

- Mixed incomplete rate ≤ 40%.
- Single-Step scenarios: facts ≥ baseline −5pp, routing 100%.
- Plan accuracy ≥ 90% on labelled scenarios.
- Tokens and latency per plan type: reported, no threshold.

## Session 6 — 2026-11-25

Grilling 16:08–16:37 (Q1–Q23), ADR 0007 + Glossary `6612fc1`, spec + tickets `1ed23cd`.

Decisions (grilling):

- Dependent Step in scope: Customer Support → Knowledge only, one link. The dependent Knowledge Step searches the Corpus only (no web tool, enforced in code). It gets Support's answer text, not raw Evidence, and still runs if its dependency failed.
- Plan: at most 3 Steps, the same agent allowed twice. `unsupported`/`human` only as a Plan's only Step. Invalid Plans are repaired, never fail. Each Step sees the history + its sub-question.
- Critic: its own structured call (not self-graded by the Synthesizer), only for Plans with 2 or more Steps and no escalation. "Not found" counts as uncovered. Replan = the Router Agent again, for the gaps only, at most once. The Synthesizer then states what is missing; no second Critic.
- One Step escalates: answer the other parts, then transfer. The Escalator sees all Steps.
- `/chat` keeps `intent` (primary = first Step's) and `agent` (`router` for a synthesized reply), and adds `intents` and `plan`. The Turn stores the primary Intent. `sub_question` follows `LOG_MESSAGES`.
- Anonymous mixed question: the login text for the account part, the Knowledge part answered.
- `LLM_MODEL` for every node, no `ROUTER_MODEL`. Synthesizer and Critic are model nodes of the Router Agent's workflow, not Agents (rule: an Agent's model chooses actions or control flow).
- The route Judge scores the Plan. `routing_ok` = Plan agents ⊇ needed Intents. Plan accuracy = equality.
- Success thresholds, fixed before the re-run: Mixed incomplete ≤ 40%; single-Step facts ≥ baseline −5pp and routing 100%; plan accuracy ≥ 90%.
- Execution: implementer subagents in worktrees, `--no-ff` into `multi-intent-orchestration`; 07 (live check, eval) with the human at the keyboard.

Implementation plan (task graph): wave 1 = 01 and 06 in parallel; wave 2 = 02; wave 3 = 03 and 04 in parallel; wave 4 = 05; then 07 with the human.

### Implementation (`/implement-spec`, integration branch `multi-intent-orchestration`)

One implementer subagent per ticket, each in its own worktree, driving TDD; merged `--no-ff`. All fakes, no real LLM calls.

| Wave | Ticket | Merge | Tests |
|---|---|---|---|
| 1 | 01 Router Agent returns a Plan | `9cf946d` | 431 → 468 |
| 1 | 06 Eval and Judges score Plans | `c7bd1c2` | 489 |
| 2 | 02 Executor + Synthesizer | `c9a7914` | 499 |
| 3 | 03 Dependent Step, Corpus only | `9c31368` | 508 |
| 3 | 04 Critic + one Replan | `d8f03f1` | 525 |
| 4 | 05 Escalation across Steps | `adf282a` | 532 |
| — | Code review fixes | `37930ee` | 541 |

Code review (Standards + Spec, two parallel reviewers), fixed:
- Corpus-only failed open: without the Corpus-only agent, a dependent Step fell back to the Knowledge agent with web search. Now it refuses, and the Corpus-only toolset is an allowlist (`search_corpus`).
- A Replan could grow the Plan to 6 Steps; it is now capped at 3 in total.
- For an anonymous mixed question the Critic could flag the login answer and trigger a pointless Replan. Login Steps are now left out of the Critic.
- `synthesizer`/`critic` were listed under `tools` in the log line; the events panel now shows `plan_type`/`replanned`.
- Naming (Step avoids "Task"; graph node constants no longer say STEP) and duplication (one-Step Plan helper, `plan_type` once, `agent_for_result`).
- Accepted deviations, recorded in the spec: a Replan drops `unsupported`/`human` Steps; `/chat` also returns `replanned`; a blank `sub_question` becomes the whole Message.

Left as the spec says: the Synthesizer, Critic and Replan fall back on model errors (joined answers / covered / no new Steps) instead of returning a 503.

Before ticket 07, none of the new prompts (Plan splitting, Synthesizer, Critic, Replan, multi-step Handoff Brief) had run on a real model.

### Ticket 07: live check (throwaway stack `aigt-smoke` on port 8001, 18:27–18:48)

`scripts/scenarios.py` on all 24 scenarios (18:29–18:32): routing 23/24, facts 11/15.
- Mixed [14]–[17]: parallel Plans with both Steps, all facts pass. [14] (Caixa 1 offline + Wi-Fi steps): the Critic flagged the Wi-Fi menu steps, one Replan added a Knowledge Step, the reply was then complete (trace `ad1d4a2abac44deda58401044488721a`).
- Single-topic, anonymous and login paths as before.
- **Problem 1:** [24] "Caixa 1 is offline: how do I set up Wi-Fi on that model?" got a one-Step Knowledge Plan: the Router read the account part as stated, not asked (trace `d73358e09c9d49f280835b0b00705d8c`).
- **Problem 2:** [23] "Why was my last sale declined and how do I fix it?" got the right dependent Plan, but the dependent Knowledge Step called no tool: with Support's findings in hand it answered from them (trace `0e871ad335c346f8ba4f00e0f7024315`).

Fixes (`addaf4d`, tests 541 → 545):
- Plan prompt: a how-to that refers to the Merchant's own terminal, sale or account ("Caixa 1", "that model", "my last sale") gets a `support` Step first and a dependent `knowledge` Step, even when the account part is stated rather than asked.
- Dependent (Corpus-only) Knowledge: a prompt rule (findings are account facts, not product knowledge; always search the Corpus; don't repeat them) and a `search_corpus_first` middleware that forces `tool_choice=search_corpus` on the first model call only.
- Re-check, 3 runs each: [23] and [24] got Support → Knowledge (dependent) 3/3, the dependent Step searched the Corpus every time, never `web_search`.

Post-run widening (`16fb291`): the [23] fix fact also accepts "another payment method | outra forma de pagamento". The fixture hint is "ask the customer for another card or Pix"; the model paraphrased it as "another payment method" in 2 of 3 runs. Changed after seeing results, so recorded here.

By hand:
- Escalation across Steps, 5 runs on 2 Messages (chargeback dispute + Pix; stolen Caixa 1 + Pix fee): 4/5 correct: Support escalates, Knowledge answers, the reply is the product answer plus the transfer message, Mode `waiting_human`, the Handoff Brief covers both parts. 1/5: the Router planned the whole chargeback + Pix Message as `unsupported` (Pix part dropped, refusal in Portuguese to an English Message).
- Anonymous Mixed question (deposits today + receivables advance): Support → login hint once, Knowledge answers, Critic skips the login Step, no Replan.
- Seen, not fixed: the Synthesizer writes "I couldn't find…" before the transfer message for the escalated part; one Brief gave a stolen terminal `priority: normal`; one answer Judge claimed an English Message was Portuguese.

### Ticket 07: eval (18:49–19:04, `16fb291`, 3 runs × 24 scenarios = 72 runs, 0 errors)

Thresholds, fixed before the run:

| Threshold | Result | Target | |
|---|---|---|---|
| Mixed incomplete | 6/15 = 40% (baseline 92%, −52pp) | ≤40% | PASS |
| Single-Step facts | 81% (baseline 81%) | ≥ baseline −5pp | PASS |
| Single-Step routing | 100% | 100% | PASS |
| Plan accuracy | 18/18 = 100% | ≥90% | PASS |

By plan type:

| Plan type | Runs | Coverage | Facts | Tokens/run | p50 | p90 |
|---|---|---|---|---|---|---|
| single | 54 | 0.88 | 81% | 3,914 | 4.5s | 11.5s |
| parallel | 7 | 0.81 | 100% | 7,681 | 10.0s | 14.8s |
| dependent | 11 | 0.87 | 55% | 9,608 | 17.2s | 28.1s |

- Overall: routing 100%, facts 78% (−4pp: support −9pp, knowledge +8pp), `answer` 0.55 (+0.11), `coverage` 0.88 (+0.06), `route` 0.91. Tokens 370,828 (+2,011 per run). recall@4 12/14 (unchanged).
- Mixed questions 15/72 = 21%; the coverage Judge agreed with the labelled Mixed scenarios 15/18.
- Weak spots:
  - The Router fix overshoots: [14] (3/3) and [15] (2/3), meant to run in parallel, got dependent Plans. Plan accuracy compares agent sets, so it passes, but those replies are serial (slower) and the route Judge scores them low (min 0.2).
  - [24] facts 0/3: right Plan, but the reply drops "offline" and/or "2.4 GHz" from Support's tool output.
  - [23] facts 1/3: "another card / payment method" still missing in 2 runs.
- Decision (human): accept; the thresholds were fixed before the run and pass. Narrowing the dependent rule and a re-run are left as future work, not tuned after seeing results.
- Results: `evals/results/20261125T214947Z.json` (gitignored). Baseline not replaced.
