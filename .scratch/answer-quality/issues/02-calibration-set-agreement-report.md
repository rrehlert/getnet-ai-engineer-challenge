# 02: Calibration set + agreement report

**Status:** done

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
- [x] κ, confusion matrix and rates tested on hand-built verdicts/labels (include the κ = 0 and κ = 1 edge cases)
- [x] Sample is stratified and leaks no Judge score
- [x] Report on the current orchestration run's verdicts works (old-Judge κ once labels exist): checked on `20261125T214947Z.json` with 20 hand-built labels; the old-Judge κ itself waits for ticket 03's labels
- [x] README: how to sample, label and report

## Comments

- `scripts/calibrate.py`, three subcommands: `sample`, `label`, `report`. Pure functions `cohen_kappa`, `spearman`, `agreement`, `sample`, `format_agreement`, `label_items` are the tested seams (`tests/test_calibrate.py`); no model calls anywhere.
- Item id = `<scenario>.<run>`: both survive `--rejudge`, so one labels file scores the old and the new Judge.
- Strata: plan type; `answer` rubric category (escalated when the record has a Handoff Brief, anonymous when `user_id` is None, else the Intent, so `unsupported` is in too); Judge outcome (pass = Score ≥ 0.7, fail, and 0.0 with `facts_ok` true). Greedy cover of every stratum value first, then round-robin over (plan type, category, outcome) cells preferring unseen scenarios; shuffled with `--seed` (default 0).
- Set items hold exactly id, message, reply, evidence, sources, today (no Judge Score or reason, no Intent/Merchant either, to keep it to what the spec lists).
- Old results files: `sample` refuses (exit 1, message on stderr) when answered records lack `evidence`, like `rejudge`. So `20261125T214947Z.json` can't be sampled; ticket 03 needs a fresh run (or ticket 10's) to produce the set. `report` doesn't need Evidence and works on it.
- False-pass rate = Judge pass ∧ human fail / human fails; false-fail = Judge fail ∧ human pass / human passes (rates of the human class, `n/a` when the class is empty). κ is `None`/`n/a` when undefined (no items, or both raters use one label).
- Several labellers: the Judge is scored against the labeller with most labels (`--labeller` overrides); human-human κ is between the two labellers with most labels, on their shared ids.
- Label helper: CLI prompts (not HTML): shows id, today, Message, reply, Sources, Evidence; asks grounded (p/f), score (one of the 5 values, re-asked otherwise), unsupported claims (`;`-separated), note; appends each label at once and skips items the labeller already did (resumable).
- Eval runner: `--labels [FILE]` (default `evals/calibration/labels.jsonl`) works with a full run and with `--rejudge`, exclusive with `--retrieval-only`. `report()` then writes a `calibration` block into the results file (before `--save-baseline` copies it) and appends the text.
- `evals/calibration/` is not created yet (no set until a run with Evidence exists). `app/judge.py` untouched (ticket 04).
- Deferred: old-Judge κ on real labels (ticket 03, human; then ticket 10).
