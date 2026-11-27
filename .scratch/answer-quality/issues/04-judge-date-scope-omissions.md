# 04: Judge: current date, scope, no omission penalty

**Status:** done

**Blocked by:** 01

**What to build:** Fix the systematic false fails of the `answer` Judge (`app/judge.py`).

- **Date:** pass `today` (and the weekday) into the `answer` and `coverage` Judge inputs, both live (`app/main.py`) and in the eval. Rule: "Relative dates (today, yesterday) are resolved against Today."
- **Amounts rule:** the support rubric requires R$ amounts only when the Message asks about money (sales, deposits, fees, receivables). Otherwise it doesn't apply.
- **No omission penalty:** `ANSWER_PROMPT` says "Rate only correctness and grounding of what the reply says. Missing parts are scored by a separate coverage Judge; do not lower the score for omissions."
- **Scope:** the knowledge rubric accepts general web-search answers (weather, exchange rates) when grounded in the web Evidence; "not about Getnet" is not a fault. This follows the challenge (Knowledge Agent uses web search for general questions).
- **Conflicting Evidence:** a reply that picks one value from conflicting sources without saying so is a real fault (keep it, and name it in the rubric so it's consistent).
- **Language:** the escalation rubric checks the language against the Message's language as written. Add a test with an English Message + English transfer.

**Acceptance**
- [x] Judge inputs contain Today (fake model captures it), live and eval
- [x] Rubric text tests: R$ rule conditional, omission rule present, web-search scope rule present
- [ ] `--rejudge` on `20261125T214947Z.json`: list the per-scenario `answer` deltas for `710746b9`, `8f86656b`, `f2907ccc`, `451de505`, `32b0aa25`, `78ffaf1c`, `ef54618a` in the ticket comments: deferred to live run (ticket 10, human)
- [ ] κ vs human labels (if 03 done) not lower than the old Judge's: deferred to live run (ticket 10, human)

## Comments

- Today: `run_judges(..., today: date | None)`; the `answer` and `coverage` inputs start with `Today: YYYY-MM-DD (Weekday)` (`format_today`; None means `date.today()`), and both system prompts get `DATE_RULE` ("Relative dates (today, yesterday) are resolved against Today."). The `route` Judge doesn't get it (routing doesn't depend on the date).
- Live: `/chat` passes the app clock's date (`get_auth().clock().date()`, the same clock `/me` and the Operator detail resolve account data with). The graph's Agents still default to `date.today`; both are the current date in production, so no change there. Eval: `_judge` passes `date.fromisoformat(record["today"])`, so `_run_once` and `--rejudge` judge against the date the reply was given for, not the re-judge date.
- Rubrics: `ANSWER_PROMPT` adds the omission rule (ticket wording). `support`: R$ only when the Message asks about money (sales, deposits, fees, receivables), "Otherwise the amounts rule does not apply." `knowledge`: general questions (weather, exchange rates) grounded in the `web_search` Evidence are fine, "not being about Getnet is not a fault"; conflicting Evidence named: picking one value without saying so is a fault. Escalation: transfer message "in the language the Message is written in (an English Message gets an English transfer message)".
- Hash: all changed text lives in `ANSWER_PROMPT`, `ANSWER_RUBRICS`, `ESCALATION_RUBRIC`, `COVERAGE_PROMPT` (already hashed); `DATE_RULE` added as its own `judge_prompt_sha256` entry too (test: changing it changes the hash).
- Tests in new `tests/test_judge.py` (fake models only): Today in builder inputs, through `run_judges`, `/chat` (app clock) and eval + rejudge (record's `today`); rubric text tests; the English-escalation test checks the rubric and that the English Message and transfer reach the Judge (whether the Judge accepts it needs a real model).
- README Observability: Judge rubric rules and Today input.
- Deferred to live run (ticket 10, human): `--rejudge` deltas on `20261125T214947Z.json` (needs real Judge calls; that file also predates stored Evidence, so it must be re-run first), κ vs human labels.
