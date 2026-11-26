# Spec: Answer quality (Judge calibration + reply fixes)

Status: needs-triage

Vocabulary: `GLOSSARY.md` (Judge, Judge Type, Judge Score, Evidence, Plan, Step, Synthesizer). Decisions: `docs/adr/0007`. Builds on: eval runner (`scripts/eval.py`), orchestration run `16fb291` (`evals/results/20261125T214947Z.json`).
Origin: external review 8.4 (`private/rrehlert_getnet_ai_engineer_challenge_8.4.md`), gap 3 "Semantic Quality impede 9+" and gap 4 "Judge não possui human calibration".

## Problem Statement

The `answer` Judge mean is 0.55 (baseline 0.44) while routing is 100% and facts 78%. Reading every `answer` score below 0.5 in the orchestration run shows most low scores are **Judge errors**, not bad replies. The score is also almost binary: a "mostly grounded, but…" reason usually gets 0.0.

Judge false fails seen:
- **No current date.** Replies correctly say "yesterday = 24/11". The Judge argues it is 23/11 (`710746b9`, `8f86656b`, `f2907ccc`, `451de505`, about 12 runs at 0.0).
- **Support rubric demands "amounts in R$"** even for Terminal/Wi-Fi questions (`ef54618a`).
- **Penalises omissions.** Completeness is the `coverage` Judge's job (README already notes this).
- **Penalises in-scope web search as "off-topic"** (weather, euro rate: 0.0 every run).
- **Hallucinated language mismatch** (`8808137a` run 1: English reply called Portuguese).
- **Multi-Step replies scored with the first Step's rubric only.**
- **Evidence capped at 6000 chars in total.** Corpus chunks in multi-Step replies probably get cut, so grounded steps get flagged "not in evidence" (unverified: records don't keep Evidence).

Real reply defects:
- Dependent Plans drop Support facts (dependent facts 55%; `1bfb6e3d` omits 2.4 GHz and the weak signal).
- Possible made-up procedure steps / menu paths (`ef54618a`), if not explained by truncation.
- Picks one figure when sources conflict (euro 6.38 vs 6.52) without saying so.
- Overclaims ("Yes, you need a bank account" for Pix; Get Smart "more feature-rich" with no Get Clássica Evidence).
- Retrieval misses (`/duvidas/taxas/`, the Pix app-enablement page) → "couldn't confirm" replies.

Without human labels, any Judge change that raises the score can't be told apart from making the Judge lenient.

## Solution

1. Eval records keep the Evidence. A **re-judge** mode re-scores stored replies with the current Judge without re-running the graph, so Judge changes are measured on fixed replies.
2. A **human-labelled calibration set** and an agreement report: Cohen's κ, false-pass/false-fail rates and confusion matrix, Judge vs human.
3. Judge fixes (date, scope, rubric per Step, Evidence cap per Step, claim-checklist scoring), each validated by κ on the labelled set.
4. Reply fixes (Synthesizer keeps facts, grounding rules, retrieval misses).
5. Re-run the full eval, refresh the baseline, report old vs new Judge side by side.

## Success thresholds (fix before measuring)

Proposed. Confirm at triage, before ticket 10 runs.
- `answer` Judge vs human: Cohen's κ ≥ 0.6 at the 0.7 pass cut; false-pass rate ≤ 10%.
- New Judge κ ≥ old Judge κ on the same labels. Report it if the old Judge already agrees better.
- `answer` mean ≥ 0.70 on the full eval with the new Judge.
- Dependent facts ≥ 75% (from 55%). Overall facts ≥ 82% (the baseline).
- recall@4 14/14.
- Single-Step routing 100%, Mixed incomplete ≤ 40% (no regression).

## Out of scope

Coverage/route Judge calibration (only if time allows, same tooling). MRR/nDCG (separate review gap 5). Memory summary (gap 6). Tracing (gap 7).

## Tickets

| # | Ticket | Blocked by | Status |
|---|---|---|---|
| 01 | Eval records keep Evidence; re-judge mode | – | ready-for-agent |
| 02 | Calibration set + agreement report (κ) | 01 | ready-for-agent |
| 03 | Human labels for the calibration set | 02 | ready-for-human |
| 04 | Judge: current date, scope, no omission penalty | 01 | ready-for-agent |
| 05 | Judge: rubric per Step, Evidence cap per Step | 01 | ready-for-agent |
| 06 | Judge: claim-checklist scoring | 04, 05 | ready-for-agent |
| 07 | Synthesizer keeps every Support fact | – | ready-for-agent |
| 08 | Reply grounding rules (conflicts, steps, overclaims) | – | ready-for-agent |
| 09 | Retrieval misses | – | ready-for-agent |
| 10 | Re-run, new baseline, README + diary | 03, 06, 07, 08, 09, 11 | ready-for-agent |
| 11 | Narrow dependent Plans; action + product not `unsupported` | – | ready-for-agent |

## Diary

Follow the orchestration pattern: a feature log `ANSWER_QUALITY_RUN_DIARY.md` with no clock of its own; clock, tags and checkpoints stay in `IMPROVEMENT_RUN_DIARY.md`. At triage, record the success thresholds there **with the date, before any run**. Any fact or threshold changed after seeing results is recorded as such (as with the [23] fact widening in `16fb291`).

## Carried over from `ORCHESTRATION_RUN_DIARY.md`

- Dependent overshoot [14]/[15] and the 1/5 `unsupported` misplan → ticket 11.
- [24] drops "offline"/"2.4 GHz", [23] drops "another card" → ticket 07.
- Synthesizer "I couldn't find…" before the transfer → ticket 07.
- `answer` Judge called an English Message Portuguese → ticket 04.
- Not covered here: a Handoff Brief gave a stolen terminal `priority: normal` (Escalator; separate ticket if wanted).
