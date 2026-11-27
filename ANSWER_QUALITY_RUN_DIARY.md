# Answer quality run diary

Feature log for `answer-quality`, the response to the 8.4 feedback's gap 3, "Semantic Quality impede 9+" (`answer` Judge mean 0.44), and gap 4, "Judge não possui human calibration".

- **Clock, tags, checkpoints:** [`IMPROVEMENT_RUN_DIARY.md`](IMPROVEMENT_RUN_DIARY.md), session 7. This file has no clock of its own, and its edits are off the clock.
- **Spec and tickets:** `.scratch/answer-quality/`. **Terms:** `GLOSSARY.md`.
- **Branch:** `answer-quality`, not merged into `main` (waits for the human review).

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
