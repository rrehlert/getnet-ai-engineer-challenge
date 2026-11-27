# 01: Eval records keep Evidence; re-judge mode

**Status:** done

**What to build:** Make Judge changes measurable on fixed replies.

- `_run_once` (`scripts/eval.py`) stores in each record: `evidence` (list of `{tool, content}`, uncapped), `sources`, `user_id`, `handoff` (if any), and `today` (the date the graph used). Also store `evidence_chars` (total length before the Judge cap) and `evidence_truncated` (bool).
- New flag `--rejudge <results file>`: load the records, re-run the three Judges on `JUDGE_MODEL` with the stored inputs (no graph, no LLM reply calls), recompute aggregates, and write a new results file. Metadata marks `rejudged_from: <file>` plus the Judge prompt hash.
- Add a Judge prompt hash (sha256 of the system prompts + rubrics) to the metadata of every run. Show a warning in deltas when it differs from the baseline's, like the existing dataset-hash warning.
- Privacy: same note as today. The results file is raw and gitignored. The committed baseline holds fixture data only.

**Acceptance**
- [x] Records carry Evidence, Sources, today, truncation fields (fake graph test)
- [x] `--rejudge` re-scores a hand-built results file with a fake Judge model and makes no graph call
- [x] Judge prompt hash in metadata; delta warning when it differs
- [ ] One real run: report how many runs had `evidence_truncated` (answers the 6000-char question in the spec): deferred to live run (ticket 10, human)
- [x] No real LLM calls in tests

## Comments

- One helper `_judge(judge_model, privacy, record)` in `scripts/eval.py` runs the Judges from a record's stored fields; `_run_once` and `rejudge` both use it, so re-judging sees exactly the inputs the original run did.
- New record fields: `user_id`, `sources`, `evidence` (uncapped), `handoff`, `today`, `evidence_chars`, `evidence_truncated`. Failed runs carry empty defaults (`[]`, `None`, 0, False).
- `today`: the graph's Agents default to `date.today`, so `run_eval` takes a `today` provider (default `date.today`) and records `today().isoformat()` per run. Not wired into `build_default_graph` (a date mismatch at midnight is possible but harmless). Not passed to the Judges yet: `run_judges` has no date input (ticket 04 can read `record["today"]`).
- `app/judge.py`: `evidence_chars(evidence)` (length of the text `format_evidence` would cap) and `judge_prompt_sha256()`. Deviation: the hash also covers `ANONYMOUS_MERCHANT`, `ANONYMOUS_COVERAGE_RULE` and `EVIDENCE_CAP`, since they change what the Judges see (ticket 05 changes the cap). It lives in `judge.py` so new prompts added there are easy to include.
- `judge_prompt_sha256` added to `LIKE_FOR_LIKE_FIELDS`; the committed baseline has none, so the next run warns (like the dataset hash did).
- `rejudge` carries over the source metadata (reply model, dataset hash, run count, retrieval hash) and the `retrieval` section, overrides commit/dirty/date, `judge_model`, `judge_prompt_sha256`, adds `rejudged_from` (path as given). Token totals stay reply tokens (Judge tokens were never counted).
- A results file whose answered records lack `evidence` (from before this ticket) is refused with a ValueError rather than re-judged on empty Evidence.
- CLI: `--rejudge FILE` combines with `--save-baseline`, exclusive with `--retrieval-only`. No CLI test (it would write into `evals/results/`); `rejudge` is tested directly.
- README eval-runner section: rejudge command, record fields, Judge prompt hash warning, privacy note now mentions Evidence.
- Deferred: the real run counting `evidence_truncated` (ticket 10, human).
