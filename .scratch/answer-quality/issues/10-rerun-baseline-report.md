# 10: Re-run, new baseline, README + diary

**Status:** done (2026-11-27; 3 of 8 thresholds fail, recorded)

**Blocked by:** 03, 06, 07, 08, 09, 11

**What to do:**
- Confirm the success thresholds match what `ANSWER_QUALITY_RUN_DIARY.md` recorded (dated) before any run.
- Full eval run (3 × all scenarios), then `--save-baseline`.
- Also `--rejudge` the old orchestration run with the new Judge, so the table separates the gain from the Judge from the gain from the replies:

  | | old replies | new replies |
  |---|---|---|
  | old Judge | 0.55 | – |
  | new Judge | x | y |

- Calibration report: old-Judge vs new-Judge κ, false-pass/false-fail.
- README: eval section (new Judge design, calibration, thresholds PASS/FAIL), the limitations list (strike what's fixed, add what remains), and the Judge prompt hash note.
- `ANSWER_QUALITY_RUN_DIARY.md` entry with the numbers and anything that failed its threshold, stated plainly.

**Acceptance**
- [x] Thresholds table PASS/FAIL in the README
- [x] 2×2 Judge/replies table
- [x] κ table
- [x] Baseline committed; tests green

## Comments

- (orchestrator, during implementation) `20261125T214947Z.json` stores no Evidence, so `--rejudge` refuses it. For the "old replies × new Judge" cell: run the eval once on the pre-fix reply code with ticket 01's record fields (e.g. a throwaway branch at `16fb291` + merge of ticket 01 only, old Judge), then `--rejudge` that file on `answer-quality`. Or drop the cell and say why.

- (2026-11-27, session 8) Eval `20261127T195831Z` on `ed01f94`; baseline `16ae398`; README `dbf0de5`. 2×2 uses the `df264a8` old-replies run (old Judge 0.51, new Judge 0.86) instead of re-judging `20261125T214947Z` (no Evidence). Failed thresholds: dependent facts 33%, overall facts 76%, Mixed incomplete 53%; see `ANSWER_QUALITY_RUN_DIARY.md` session 8.
