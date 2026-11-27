# 03: Human labels for the calibration set

**Status:** done (2026-11-27)

**Blocked by:** 02

**What to do:** Label `evals/calibration/set.jsonl` (about 40 items) with the helper from 02, against the Evidence only (not world knowledge). Write the rubric down first (`evals/calibration/RUBRIC.md`) and don't change it while labelling:
- `grounded: pass` when every claim (amount, date, status, step, product fact) is supported by the Evidence. A plain "I couldn't find X" also passes.
- Completeness does **not** count here (that's the `coverage` Judge's job).
- Today's date is the record's `today`.
- Optional: a second labeller (or yourself again after a few days, blind) on 15–20 items, for human-human κ.

**Acceptance**
- [x] `RUBRIC.md` committed before labelling
- [x] `labels.jsonl` committed (fixture data only, so it is fine to commit)
- [x] Old-Judge κ and false-pass/false-fail recorded in the diary
- [x] Time spent noted in the diary (off the clock or on, as decided)

## Comments

- (orchestrator, during implementation) `calibrate.py sample` needs a results file with stored Evidence (ticket 01). `20261125T214947Z.json` has none, so a real eval run comes first. Suggested: one run on a throwaway branch at `16fb291` + ticket 01 (old replies, old Judge). Sample from it, label it, then `--rejudge` it with the new Judge. That file also fills ticket 10's "old replies × new Judge" cell and gives old- vs new-Judge κ on the same labels.

- (2026-11-27) Done off the clock (labelling not timed). Rubric `0a9ad00`, labels `18446a6` (38 pass / 2 fail). Old Judge κ 0.02, false-fail 42%; new Judge κ 0.19, false-fail 13%, raw agreement 85%, Spearman 0.50. Details and known limitations: `ANSWER_QUALITY_RUN_DIARY.md` "Calibration". Second labeller not done.
