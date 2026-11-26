# 10: Re-run, new baseline, README + diary

**Status:** ready-for-agent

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
- [ ] Thresholds table PASS/FAIL in the README
- [ ] 2×2 Judge/replies table
- [ ] κ table
- [ ] Baseline committed; tests green
