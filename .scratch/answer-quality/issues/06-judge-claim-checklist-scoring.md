# 06: Judge: claim-checklist scoring

**Status:** ready-for-agent

**Blocked by:** 04, 05

**What to build:** Replace the near-binary 0–1 guess with a score computed from claims.

- New structured output for the `answer` Judge, `GroundingVerdict`:
  - `claims`: list of `{text, supported: bool, severity: "major"|"minor"}`, where major = amounts, dates, statuses, codes, eligibility yes/no, procedure steps;
  - `not_found_ok`: bool;
  - `reason`.
- Score in code, not by the model: `score = supported / total`, then 0.5 per unsupported major claim, capped at 0. No claims and an honest "not found" → 1.0. Keep `Verdict`-compatible fields (`score`, `reason`) so logs, the Review flag (< 0.7) and the eval keep working.
- Escalation and anonymous rubrics keep the existing `Verdict` (they aren't claim-shaped). Document the split in `app/judge.py`.
- The log line gains `claims_total` and `claims_unsupported` (counts only; claim text is never logged, it may hold personal data).

**Acceptance**
- [ ] Score formula unit-tested (all supported, one major miss, minor misses only, no claims + not found)
- [ ] Review flag still set below 0.7 (existing tests pass)
- [ ] Log line counts present, claim text absent (privacy test)
- [ ] `--rejudge` score distribution before/after (histogram buckets) in the comments; κ vs labels if 03 done. Keep this ticket only if κ does not drop. Otherwise revert and note why.
