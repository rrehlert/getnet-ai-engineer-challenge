# 03: Human labels for the calibration set

**Status:** ready-for-human

**Blocked by:** 02

**What to do:** Label `evals/calibration/set.jsonl` (about 40 items) with the helper from 02, against the Evidence only (not world knowledge). Write the rubric down first (`evals/calibration/RUBRIC.md`) and don't change it while labelling:
- `grounded: pass` when every claim (amount, date, status, step, product fact) is supported by the Evidence. A plain "I couldn't find X" also passes.
- Completeness does **not** count here (that's the `coverage` Judge's job).
- Today's date is the record's `today`.
- Optional: a second labeller (or yourself again after a few days, blind) on 15–20 items, for human-human κ.

**Acceptance**
- [ ] `RUBRIC.md` committed before labelling
- [ ] `labels.jsonl` committed (fixture data only, so it is fine to commit)
- [ ] Old-Judge κ and false-pass/false-fail recorded in the diary
- [ ] Time spent noted in the diary (off the clock or on, as decided)
