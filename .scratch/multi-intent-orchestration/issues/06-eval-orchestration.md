# 06: Eval and Judges score Plans

**What to build:** The eval measures orchestration: plan accuracy, routing that accepts multi-step Plans, two dependent scenarios, and a breakdown by plan type. The route Judge scores the Plan.

- Eval records gain `plan`, `plan_type`, `replanned` (from the graph result).
- `routing_ok`: the set of Plan agents ⊇ the needed Intents (`intents_needed`, or `{intent}` for single-intent scenarios).
- Plan accuracy: the set of Plan agents == the labelled `intents_needed`; overall and per scenario.
- By `plan_type`: runs, coverage mean, fact pass rate, tokens mean, latency p50/p90. In the summary and the comparison output.
- Success thresholds printed with pass/fail: Mixed incomplete ≤ 40%; single-Step scenario facts ≥ baseline −5pp and routing 100%; plan accuracy ≥ 90%.
- Route Judge (`app/judge.py`): input gains the Plan; it scores right agents, a sensible split and a dependency where needed. Live `/chat` Judges pass the Plan too.
- Scenarios (`evals/scenarios.json`, Merchant `cliente1988`): "Why was my last sale declined and how do I fix it?" and "Caixa 1 is offline: how do I set up Wi-Fi on that model?", `intents_needed: [support, knowledge]`, facts from the fixture + Corpus (check the fixture/Corpus for exact strings).
- `scripts/scenarios.py` shows the Plan per scenario.

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] `routing_ok` superset rule, plan accuracy, `plan_type` breakdown, thresholds: tested on hand-built records
- [ ] Route Judge input contains the Plan (fake model captures it)
- [ ] Two dependent scenarios load and validate
- [ ] No real LLM calls in tests

## Comments
