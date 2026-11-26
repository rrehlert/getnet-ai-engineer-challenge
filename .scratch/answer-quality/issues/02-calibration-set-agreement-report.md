# 02: Calibration set + agreement report

**Status:** ready-for-agent

**Blocked by:** 01

**What to build:** Tooling to compare the `answer` Judge with human labels.

- `scripts/calibrate.py sample <results file> --n 40`: pick about 40 records, stratified so the set holds:
  - every plan type (single / parallel / dependent);
  - every Intent with an `answer` Judge (knowledge, support, escalated, anonymous);
  - both Judge outcomes, including the 0.0-with-facts-passing cases.

  Write `evals/calibration/set.jsonl`: id, Message, reply, Evidence, Sources, today, and **no Judge score** (labellers must not see it).
- Label format `evals/calibration/labels.jsonl`, one line per item:
  - `id`, `labeller`;
  - `grounded`: `pass` / `fail`, meaning every claim is supported by the Evidence or is a plain "not found";
  - `score`: 0, 0.25, 0.5, 0.75 or 1;
  - `unsupported_claims`: list of strings;
  - `note`.
- A small label helper: CLI prompts per item, or a static HTML page that exports JSONL. The agent picks; keep it simple.
- `scripts/calibrate.py report <results file> [labels]`: join the Judge verdicts with the labels and print:
  - **Cohen's κ** on pass/fail (Judge pass = score ≥ 0.7);
  - raw agreement;
  - confusion matrix;
  - **false-pass rate** (Judge pass, human fail) and **false-fail rate** (Judge fail, human pass);
  - Spearman correlation on the graded scores;
  - the disagreeing items with both reasons.

  If 2 labellers exist, also print human-human κ, the ceiling the Judge can reach.
- The eval runner's summary gains a `calibration` block when `--labels` is passed. The report works on old results (old Judge) and on `--rejudge` output (new Judge), so both are scored on the same labels.

**Acceptance**
- [ ] κ, confusion matrix and rates tested on hand-built verdicts/labels (include the κ = 0 and κ = 1 edge cases)
- [ ] Sample is stratified and leaks no Judge score
- [ ] Report on the current orchestration run's verdicts works (old-Judge κ once labels exist)
- [ ] README: how to sample, label and report
