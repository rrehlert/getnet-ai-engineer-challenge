# 01: Eval records keep Evidence; re-judge mode

**Status:** ready-for-agent

**What to build:** Make Judge changes measurable on fixed replies.

- `_run_once` (`scripts/eval.py`) stores in each record: `evidence` (list of `{tool, content}`, uncapped), `sources`, `user_id`, `handoff` (if any), and `today` (the date the graph used). Also store `evidence_chars` (total length before the Judge cap) and `evidence_truncated` (bool).
- New flag `--rejudge <results file>`: load the records, re-run the three Judges on `JUDGE_MODEL` with the stored inputs (no graph, no LLM reply calls), recompute aggregates, and write a new results file. Metadata marks `rejudged_from: <file>` plus the Judge prompt hash.
- Add a Judge prompt hash (sha256 of the system prompts + rubrics) to the metadata of every run. Show a warning in deltas when it differs from the baseline's, like the existing dataset-hash warning.
- Privacy: same note as today. The results file is raw and gitignored. The committed baseline holds fixture data only.

**Acceptance**
- [ ] Records carry Evidence, Sources, today, truncation fields (fake graph test)
- [ ] `--rejudge` re-scores a hand-built results file with a fake Judge model and makes no graph call
- [ ] Judge prompt hash in metadata; delta warning when it differs
- [ ] One real run: report how many runs had `evidence_truncated` (answers the 6000-char question in the spec)
- [ ] No real LLM calls in tests
