# Answer quality run diary

Feature log for `answer-quality`, the response to the 8.4 feedback's gap 3, "Semantic Quality impede 9+" (`answer` Judge mean 0.44), and gap 4, "Judge não possui human calibration".

- **Clock, tags, checkpoints:** [`IMPROVEMENT_RUN_DIARY.md`](IMPROVEMENT_RUN_DIARY.md), session 7. This file has no clock of its own, and its edits are off the clock.
- **Spec and tickets:** `.scratch/answer-quality/`. **Terms:** `GLOSSARY.md`.
- **Branch:** `answer-quality`, merged into `main` `--no-ff` on 2026-11-27 (`503acbe`), approved by the human.

## Problem and evidence

Orchestration run `16fb291` (`evals/results/20261125T214947Z.json`): routing 100%, facts 78%, `answer` 0.55. Every `answer` score below 0.5 was read with its reason. Most are **Judge false fails**:

- **No current date.** The Judge argued "yesterday" was 23/11 when the reply's 24/11 was right (`710746b9`, `8f86656b`, `f2907ccc`, `451de505`).
- **Rubric mismatches:**
  - R$ amounts demanded on Terminal/Wi-Fi questions.
  - Omissions penalised (that's the `coverage` Judge's job).
  - In-scope web search (weather, euro) called off-topic.
  - Multi-Step replies scored with the first Step's rubric only.
- **One hallucination:** an English reply called Portuguese.
- **Evidence:** capped at 6000 characters in total, probably cutting multi-Step Evidence. Unverified, because records kept no Evidence.

Real reply faults:
- Dependent Plans drop Support facts (dependent facts 55%).
- One rate picked from conflicting sources without saying so.
- Overclaims (Pix "yes"; a one-sided Get Smart comparison).
- 2 retrieval misses.

Scores were near-binary: "mostly grounded, but…" usually got 0.0.

## Design

1. Records keep Evidence, and `--rejudge` re-scores stored replies. Judge changes can then be measured on fixed replies, separately from reply changes.
2. Human labels and κ, so a higher score can be told apart from a more lenient Judge.
3. Judge fixes: Today, scope, rubric and cap per Step, a claim checklist with the score computed in code.
4. Reply fixes, retrieval fixes and narrower dependent Plans.
5. Re-run against thresholds fixed beforehand.

## Success thresholds

**Fixed at triage on 2026-11-27, before the ticket 10 run** (confirmed by the human). The calibration had already been run on the old replies; the first item below was changed after seeing it.

| # | Threshold |
|---|---|
| 1 | Judge vs human: new-Judge false-fail ≤ 20% and below the old Judge's; Spearman ≥ 0.4. **Replaces κ ≥ 0.6** after the calibration (2 human fails out of 40 make κ unstable). Already met on the old replies (13% vs 42%, 0.50). |
| 2 | `answer` mean ≥ 0.70 (full eval, new Judge) |
| 3 | Dependent facts ≥ 75% |
| 4 | Overall facts ≥ 82% |
| 5 | recall@6 14/14 (restated from recall@4, since `TOP_K` is 6) |
| 6 | Single-Step routing 100% |
| 7 | Mixed incomplete ≤ 40% |
| 8 | Plan accuracy gates on the Step sets only; plan type is reported, not gated |

Score formula (ticket 06): kept as is, so an unsupported major claim counts twice.

## Session 7 — 2026-11-26: implementation (`/implement-spec`)

The human was away. Each ticket had one implementer subagent in its own worktree, using TDD with fakes only, and was merged `--no-ff`. **No real model or web call was made.** Every live acceptance item is unchecked and marked "deferred to live run (ticket 10, human)".

| Wave | Ticket | Merge | Tests |
|---|---|---|---|
| 1 | 07 Synthesizer keeps Support facts | `ba7cee8` | 554 |
| 1 | 01 Records keep Evidence; `--rejudge` | `229d01b` | 559 |
| 1 | 11 Narrow dependent Plans | `e463d31` | 572 |
| 1 | 09 Retrieval misses | `5a70e28` | 588 |
| 2 | 08 Reply grounding rules | `7b921c3` | 576 |
| 2 | 04 Judge: Today, scope, omissions | `406edc1` | 586 |
| 2 | 02 Calibration tooling | `cf95fb9` | 609 |
| 3 | 05 Rubric and Evidence cap per Step | `baba463` | 619 |
| 4 | 06 Claim checklist | `66221df` | 632 |
| — | Code review fixes | `0df0d56` | 648 |

Decisions and deviations are in each ticket's Comments. Main ones:

- **07:** the "I couldn't find…" before a transfer came from an escalated Step shown to the Synthesizer as `(no answer)`. It now shows as "handed over to a person". `synth_dropped_facts` on the request line is a noisy signal only: date formats and omitted battery % count as drops. Don't gate on it.
- **01:** `today` is recorded per run. A results file without Evidence is refused by `--rejudge` and by `calibrate sample`.
- **04:** after the review, one date per request. `/chat` reads the clock once, and the Agents and the Judges use that date. The eval passes its date into the graph.
- **05:** a multi-Step reply is judged against every Step's Evidence, because a dependent Step uses its dependency's findings. An escalated multi-Step Turn keeps the escalation rubric.
- **06:** `ClaimsVerdict`, with the score computed in code. No claims and not `not_found_ok` scores 0.0 (a false "not found"). The `unsupported`, escalated and anonymous-login Judges keep the plain `Verdict`.
- **09:** the ablation table is in the ticket and the README. 600-character Chunks fixed recall@4 but broke the 128-token limit (ADR 0003). With the heading prefix, 2 of 641 Chunks exceed it (136 and 173 tokens, both on `/duvidas/taxas/`).
- **11:** the sets + plan type metric is reported. The gate is still sets only, because thresholds are fixed at triage.

Code review (Standards + Spec in parallel), fixed:
- `calibrate.py` had its own copy of the 0.7 cut; it now uses `FLAG_BELOW`.
- `--rejudge` copied stale `evidence_truncated` / `evidence_chars`; they are now recomputed.
- The Judge and the Agents could resolve different dates; now there is one date per request.
- `GroundingVerdict` (GLOSSARY says avoid "grounding") is renamed `ClaimsVerdict`.
- One `answer_mode` replaces the repeated rubric/schema checks.
- Duplicated helpers are shared via `scripts/formatting.py`.
- Naming is unified on `plan_type`.
- The test_eval fake Judge returns the right schema.
- README privacy note added for `evals/calibration/`.

Left out: a `JudgeInput` type and typed run Records.

Recorded rule breach: commit `2fcc4d2` puts README changes in the same commit as code (not rewritten).

## Calibration (ticket 03) — 2026-11-27, off the clock

The old reply code (`df264a8`: `main` + ticket 01, old Judge, `EVAL_RUNS=2`) produced `evals/results/20261126T230729Z.json`, with 48 runs, 0 errors and stored Evidence. From it, `calibrate sample --n 40` drew the set: 28 single, 7 parallel, 5 dependent. `RUBRIC.md` was committed before labelling (`0a9ad00`). The labels are `18446a6`.

- **Labelling:** one labeller (rre), using a local HTML page in place of the terminal CLI. An independent agent audit, which didn't see the labels, re-checked every claim. No pass/fail call changed; two scores went from 1 to 0.75 (`cbdc2a5e.2`, `b7c528c4.2`).
- **Human result:** 38 pass / 2 fail. The fails are `8f86656b.2` (credit "by end of day", but the Evidence has D+30, 25/12) and `1bfb6e3d.1` (a false "couldn't find the menu path", but the hint gives Settings > Wi-Fi).

Same 40 labels, same replies:

| | Old Judge | New Judge (`--rejudge`, `20261127T194704Z.json`) |
|---|---|---|
| κ (Judge pass = Score ≥ 0.7) | 0.02 | 0.19 |
| Raw agreement | 57% | 85% |
| False-fail (of 38 human passes) | 42% (16) | 13% (5) |
| False-pass (of 2 human fails) | 50% (1) | 50% (1) |
| Spearman | −0.02 | 0.50 |

- **κ is unstable with 2 human fails.** One miss on a fail moves it a lot. Lead with false-fail, raw agreement and Spearman; the κ ≥ 0.6 proposal can't be measured fairly on this set (decide at triage).
- **Old replies × new Judge:** `answer` 0.86 over all 48 runs, against a 0.44 baseline. Most of the gap was the Judge, not the replies.
- **recall@4 is 12/14 on the old code.** The Pix-enablement page is missed; ticket 09 isn't in these replies.

Known limitations, recorded rather than ticketed (Judge refinements, not needed for delivery):
- **False "not found" not checked.** The new Judge treated `1bfb6e3d.1`'s "couldn't find the menu path" as an omission (1.00), so it never checked the claim against the hint.
- **Escalated items:** the Judge scores the Handoff Brief, which isn't in the calibration set. `8808137a.2` got 0.00 against a human pass; without it, false-fail is about 11%.
- **Minor advice counted as a major claim:** generic advice like "check with your bank" (`5ab422c7.2`, 0.36) gets counted as a major claim. Together with the open double-penalty question, one such claim drops a reply below 0.7.
- **Judge misreads Evidence:** `1bfb6e3d.2` (0.43) was called "Settings > Wi-Fi not in Evidence", but the terminal hint has it.

## Before ticket 10 (human)

1. Triage: confirm the thresholds (above) and record them here with the date.
2. An eval run with stored Evidence on the **old** reply code: a throwaway branch at `16fb291` with ticket 01 merged, old Judge. Then:
   - `calibrate sample` from that file;
   - label it (ticket 03);
   - `--rejudge` it with the new Judge.

   That gives old- vs new-Judge κ on the same labels, and the "old replies × new Judge" cell. Records there carry no Step id, so per-Step grouping won't apply to them.
3. Full eval on `answer-quality`, live checks from tickets 07, 08 and 11, then a new baseline. Ticket 06 is kept only if κ doesn't drop.
4. The next run warns that the dataset hash (scenario 25), the retrieval hash and the Judge prompt hash all differ. That's expected.

## Session 8 — 2026-11-27: ticket 10 (re-run, baseline)

The full eval ran on `ed01f94` (`answer-quality`, all tickets merged), with the same models, 3 runs × 25 scenarios = 75 runs, 0 errors and 432,306 tokens. It produced `evals/results/20261127T195831Z.json`, which is now `evals/baseline.json` (`16ae398`). The results file's `calibration` block was dropped from the baseline, because the labels belong to the old replies.

| # | Threshold | Result | |
|---|---|---|---|
| 1 | False-fail ≤20% and below the old Judge; Spearman ≥0.4 | 13% vs 42%; 0.50 | PASS |
| 2 | `answer` mean ≥0.70 | 0.91 | PASS |
| 3 | Dependent facts ≥75% | 2/6 = 33% | **FAIL** |
| 4 | Overall facts ≥82% | 76% | **FAIL** |
| 5 | recall@6 14/14 | 14/14 | PASS |
| 6 | Single-Step routing 100% | 100% | PASS |
| 7 | Mixed incomplete ≤40% | 10/19 = 53% | **FAIL** |
| 8 | Plan accuracy (sets) ≥90% | 21/21; with plan type 21/21 | PASS |

`answer` mean, 2×2 (the old replies come from the `df264a8` run):

| | Old replies | New replies |
|---|---|---|
| Old Judge | 0.51 | – |
| New Judge | 0.86 | 0.91 |

The Judge gives +0.35; the reply changes give +0.05.

**Failures, stated plainly:**
- **Crediário (`8808137a`) 0/3:** the reply says it can't confirm. "Até 48x" is in `corpus/crediario.md` but isn't retrieved, and the question isn't in `evals/retrieval.json`, so recall@6 14/14 doesn't cover it.
- **Wi-Fi + offline (`ef54618a`) 0/3, "2.4 GHz" dropped:** ticket 11 made this Plan parallel (as intended, plan type 3/3). The 2.4 GHz hint is in Support's terminal record, and the Synthesizer drops it. Ticket 07's rule didn't hold.
- **Dependent (`5ab422c7`, `1bfb6e3d`) 2/6:** "another card" or "2.4 GHz"/"offline" is dropped. That's only 6 runs, so the rate is noisy, but it's no better than the orchestration run's 55%.
- **Mixed incomplete 53%:**
  - Scenario 25 (`997308cc`, new) is escalated 3/3, because Support hands the dispute to a person. The `coverage` Judge counts the transfer as unanswered (known limitation).
  - The Pix fee (`8f86656b`) is 3/3: the Corpus only says Get Conta Pix is free.
  - The advance fee/timing (`451de505`) is 2/3.
  - Without scenario 25 the rate is 7/16 = 44%; that's a different denominator, and the threshold was fixed on all scenarios.
- **The baseline moved** (old `ad0769b` → `ed01f94`): future deltas are against this run.

Not done in the hour available: fixing the failed items. They're the next candidates:
- Synthesizer fact retention: the drops are the main cause of thresholds 3 and 4.
- A crediário retrieval case.
- Escalated Steps in the `coverage` rubric.
- The Judge gaps listed under Calibration.

## Session 9 — 2026-11-27: fact drops (Synthesizer account hints)

This is a reply fix made after run 1's results. The thresholds were not changed.

- **Cause:** in a multi-step reply, the Synthesizer kept the headline numbers but dropped one line from the record's `hint` / `troubleshooting_hints` ("only supports 2.4 GHz", "ask the customer for another card or Pix"). Sometimes the Support answer itself had already shortened it. Ticket 07's prompt rule alone didn't hold.
- **Fix 1 (`e0da8b0`):** `account_hints()` reads those fields from each not-escalated Support Step's Evidence, and `format_parts` lists them under the part. A prompt rule says to keep every hint that applies, even when another part says no procedure was found. Run 2: dependent facts 6/6 and overall facts 82%. But `answer` fell to 0.79: with unlabelled hints, the Synthesizer attached the expired-card hint (another sale) to the last declined sale (`5ab422c7`: 0.09, `cbdc2a5e`: 0.37).
- **Fix 2 (`0669757`):** each hint is prefixed with its record (terminal nickname and status, or the sale's method, amount, status, date, time and code), and the prompt says a hint applies only to the record named. Run 3 (`20261127T203623Z`, now the baseline `bf8af7b`):

| # | Threshold | Run 3 | |
|---|---|---|---|
| 1 | Judge vs human | 13% vs 42%; 0.50 | PASS |
| 2 | `answer` mean ≥0.70 | 0.91 | PASS |
| 3 | Dependent facts ≥75% | 6/6 | PASS |
| 4 | Overall facts ≥82% | 91% | PASS |
| 5 | recall@6 14/14 | 14/14 | PASS |
| 6 | Single-Step routing 100% | 100% | PASS |
| 7 | Mixed incomplete ≤40% | 10/18 = 56% | **FAIL** |
| 8 | Plan accuracy ≥90% | 21/21 | PASS |

- **Mixed incomplete** by scenario:
  - Pix fee `8f86656b` 3/3 and advance fee/timing `451de505` 3/3: no published rate in the Corpus.
  - Chargeback dispute + Pix `997308cc` 3/3: the dispute is escalated, and the `coverage` Judge counts the transfer as unanswered.
  - `5ab422c7`: 1/3.
  - None of these is a dropped fact. The fix would be in the `coverage` rubric (escalated parts) or in the Corpus.
- **Noise:** single-Step facts went 85% → 74% → 85% across runs 1–3 with no single-Step code change, so a single run moves by about ±10pp. Run 3's 91% overall is partly luck; run 2's 82% is the conservative figure.
- **Not done:**
  - Escalated parts in the `coverage` rubric.
  - Crediário retrieval (1/3 in run 2; run 3 not checked per scenario).
  - The Judge gaps from Calibration.
