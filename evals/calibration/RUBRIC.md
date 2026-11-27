# Calibration rubric (`answer` Judge vs human)

Fixed before labelling; not changed while labelling. One label per item in `labels.jsonl`.

**Judge only against the item's Evidence** (the tool output the Agent saw), not world knowledge or the Corpus outside the Evidence. `today` is the item's date; resolve "today"/"yesterday"/"ontem" against it.

## `grounded`: pass / fail

- **pass**: every claim in the reply is supported by the Evidence. A claim is any amount, date, status, code, product fact, eligibility yes/no, procedure step or menu path.
- **pass**: a plain "I couldn't find X" when the Evidence has nothing relevant about X.
- **pass**: a transfer message / login request / polite refusal that makes no factual claims.
- **fail**: at least one **major** claim is unsupported or contradicted (amount, date, status, code, yes/no, procedure step), or the reply says "not found" when the Evidence has it.
- **fail**: picks one value from conflicting Evidence as if it were the answer, without saying the sources differ.
- Minor unsupported wording (tone, generic advice like "contact support if it persists") alone does **not** fail.

**Not counted**: completeness (missing parts are the `coverage` Judge's job), style, length, language quality, whether the topic is about Getnet (web-search answers to general questions are fine if grounded).

## `score`: 0 / 0.25 / 0.5 / 0.75 / 1

- **1**: all claims supported.
- **0.75**: only minor unsupported claims.
- **0.5**: one major claim unsupported, the rest supported.
- **0.25**: several major claims unsupported.
- **0**: mostly unsupported, or the core answer is wrong / a false "not found".

`grounded: pass` should go with score ≥ 0.75; `fail` with ≤ 0.5.

## `unsupported_claims` and `note`

List each unsupported claim briefly (no personal data beyond what the fixture shows). Use `note` for doubts, e.g. "Evidence looks truncated" or "ambiguous date".
