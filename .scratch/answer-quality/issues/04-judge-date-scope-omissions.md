# 04: Judge: current date, scope, no omission penalty

**Status:** ready-for-agent

**Blocked by:** 01

**What to build:** Fix the systematic false fails of the `answer` Judge (`app/judge.py`).

- **Date:** pass `today` (and the weekday) into the `answer` and `coverage` Judge inputs, both live (`app/main.py`) and in the eval. Rule: "Relative dates (today, yesterday) are resolved against Today."
- **Amounts rule:** the support rubric requires R$ amounts only when the Message asks about money (sales, deposits, fees, receivables). Otherwise it doesn't apply.
- **No omission penalty:** `ANSWER_PROMPT` says "Rate only correctness and grounding of what the reply says. Missing parts are scored by a separate coverage Judge; do not lower the score for omissions."
- **Scope:** the knowledge rubric accepts general web-search answers (weather, exchange rates) when grounded in the web Evidence; "not about Getnet" is not a fault. This follows the challenge (Knowledge Agent uses web search for general questions).
- **Conflicting Evidence:** a reply that picks one value from conflicting sources without saying so is a real fault (keep it, and name it in the rubric so it's consistent).
- **Language:** the escalation rubric checks the language against the Message's language as written. Add a test with an English Message + English transfer.

**Acceptance**
- [ ] Judge inputs contain Today (fake model captures it), live and eval
- [ ] Rubric text tests: R$ rule conditional, omission rule present, web-search scope rule present
- [ ] `--rejudge` on `20261125T214947Z.json`: list the per-scenario `answer` deltas for `710746b9`, `8f86656b`, `f2907ccc`, `451de505`, `32b0aa25`, `78ffaf1c`, `ef54618a` in the ticket comments
- [ ] κ vs human labels (if 03 done) not lower than the old Judge's
