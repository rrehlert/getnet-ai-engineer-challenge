# 06: Judge: claim-checklist scoring

**Status:** done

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
- [x] Score formula unit-tested (all supported, one major miss, minor misses only, no claims + not found)
- [x] Review flag still set below 0.7 (existing tests pass)
- [x] Log line counts present, claim text absent (privacy test)
- [ ] `--rejudge` score distribution before/after (histogram buckets) in the comments; κ vs labels if 03 done. Keep this ticket only if κ does not drop. Otherwise revert and note why. Deferred to live run (ticket 10, human).

## Comments

- `app/judge.py`: `Claim` and `GroundingVerdict` (`claims`, `not_found_ok`, `reason`); `score` is a pydantic `computed_field`, so it is not in the tool schema the Judge model fills but is in `.score` and `model_dump()`. Records, `/chat`'s Review flag (`answer.score < 0.7`), the eval aggregates and `calibrate report` (reads `verdicts.answer.score`) work unchanged. Results files now also hold the claims (gitignored, they already hold the reply).
- Formula: `max(0, supported/total - 0.5 * unsupported_major)`, rounded to 3 decimals (`MAJOR_MISS_PENALTY`). No claims: 1.0 if `not_found_ok`, else 0.0. Decision: no claims with `not_found_ok` false is the false "not found" (the reply says nothing was found but the Evidence has it), so 0.0; the `not_found_ok` description also counts a reply with no facts at all (greeting, clarifying question) as honest, since omissions are coverage's job.
- Schema split (`answer_schema`, documented there and at `CLAIMS_RULE`): `Verdict` for an escalated Turn (Handoff Brief judged), an anonymous visitor's `support`/`human` login reply and, deviation, an `unsupported` refusal too (its rubric is politeness/language/offer, not claims). `GroundingVerdict` otherwise. Multi-step Plan (ticket 05): checklist when any Step's rubric is claim-shaped (so an anonymous Plan with a knowledge Step uses it; login requests are "not claims" per the prompt). `JUDGES["answer"]` now holds a function picking the schema from the Judge inputs; `run_judges` calls it per Turn.
- Prompts: `ANSWER_PROMPT` / `ANSWER_PLAN_PROMPT` end in `{scoring}`: `CLAIMS_RULE` (list claims, severity, `not_found_ok`, "do not give a score") or `SCORE_RULE` ("Score 0-1."). `judge_prompt_sha256` adds `claims_rule`, `score_rule`, `major_miss_penalty` and the `GroundingVerdict` JSON schema (field descriptions are prompt text too).
- Log line: `claims_total`, `claims_unsupported` (`log_fields`); no claim text (test with a personal-data claim).
- Tests: fakes gain `grounding(claims, not_found_ok)` and `grounded(score)` (100 minor claims, exact to 0.01) in `tests/test_observability.py`; claim-shaped `answer` fakes switched from `verdict` to `grounded`. `tests/test_eval.py`'s cycling fake still answers escalated/anonymous scenarios with a checklist, so that Judge fails (logged, swallowed) there; no test asserts on it.
- Deferred to live run (ticket 10, human): `--rejudge` histogram before/after and κ vs labels (keep-or-revert decision).
