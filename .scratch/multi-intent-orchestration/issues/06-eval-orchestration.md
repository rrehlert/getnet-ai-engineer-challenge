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

**Status:** done

- [x] `routing_ok` superset rule, plan accuracy, `plan_type` breakdown, thresholds: tested on hand-built records
- [x] Route Judge input contains the Plan (fake model captures it)
- [x] Two dependent scenarios load and validate
- [x] No real LLM calls in tests

## Comments

Built in parallel with 01, against its announced result shape: `plan` = `[{id, agent, sub_question, depends_on}]`, `plan_type` in `single|parallel|dependent`, `intent` = first Step's agent; `replanned` (ticket 04) read with `.get(..., False)`. Missing `plan` → one Step `{id: 1, agent: intent, sub_question: "", depends_on: []}`; missing `plan_type` → derived (1 Step `single`, any `depends_on` `dependent`, else `parallel`). Helpers `plan_of` / `plan_type_of` in `scripts/scenarios.py` (stdlib only, so the live smoke can use them). `app/router.py` and `app/graph.py` untouched; `app/main.py` only passes `plan=result.get("plan")` to `run_judges`.

Decisions:
- `routing_ok` (`check_reply`, shared by eval and live smoke): Mixed/labelled scenario → set of Plan agents ⊇ `intents_needed`; single-intent scenario → set **equals** `{intent}` (spec wording; a needless extra Step fails single-Step routing). `agent` check unchanged. The old "any needed Intent is enough" rule is gone (its test replaced).
- Plan accuracy (`plan_ok` per record, `plan_accuracy` in results): labelled scenarios only; a failed run counts as wrong. Overall and per scenario.
- `by_plan_type`: answered runs only (failed runs have no Plan; they stay in `errors`). Coverage mean = coverage Judge Score mean. Latency p50/p90 nearest-rank. Records from before Plans (old baseline) count as `single`.
- Thresholds (`success_checks`, printed at the end of `report` as PASS/FAIL/n/a): Mixed incomplete = the existing `mixed.incomplete_rate` (coverage-Judge Mixed, same measure as the 92% baseline). "Single-Step scenarios" = scenarios without `intents_needed`; facts compared only over scenario ids in both run and baseline (the dataset changed); exactly −5pp passes. No baseline → facts `n/a`.
- Route Judge: prompt now scores right agents / sensible split / dependency where needed; input shows the Plan as one JSON Step per line (no Plan → one Step of the Intent). The old "choosing any one needed Intent is correct" rule removed. Plan/sub-questions go to the Judge model only, never logged.
- Old results files (no `plan_accuracy`/`by_plan_type`) still report: both recomputed from `runs`. Sanity run of `report` on the current `evals/baseline.json`: incomplete 92% FAIL, single-Step facts 81% PASS, routing 100% PASS, plan accuracy 0% FAIL (expected: one-Intent baseline).

New scenarios (appended; ids hash the Message, so order is irrelevant; dataset hash changes):
- "Why was my last sale declined and how do I fix it?": facts `insufficient funds|saldo insuficiente`, BRL `24.80`, `another card|other card|different card|outro cartão`. Source: `data/merchants.json` cliente1988, today's 08:57 decline (code 51) and its hint "ask the customer for another card or Pix". The Corpus has no decline-fix page with a stable string, so the fix fact is the fixture hint.
- "Caixa 1 is offline: how do I set up Wi-Fi on that model?": facts `offline`, `2.4 GHz` spellings (fixture: Caixa 1 GT-58A1-0093 offline, hint "only supports 2.4 GHz"), `password|senha` (Corpus `get-ajuda-configuracoes-como-configurar-o-wi-fi-na-sua-maquininha-getnet.md`, step 4 "Insira a senha do Wi-Fi").

Left out / unverified:
- No live run: fact strings unverified against real replies (the "last sale" was actually approved at 09:03; the reply must pick the last *declined* one). Check with the live smoke after 01–04 land.
- `agent_for` in the eval still maps from `intent`; a synthesized multi-Step reply's `agent: router` is 01's to wire.
- Errored runs have no plan type row; `replanned` is recorded but not aggregated.
