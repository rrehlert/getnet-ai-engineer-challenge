# 11: Narrow dependent Plans; keep the product part of action + product Messages

**Status:** done

**What to build:** Router Plan fixes left as future work in `ORCHESTRATION_RUN_DIARY.md` (ticket 07 eval, "Decision (human): accept…").

- **Dependent overshoot:** the `addaf4d` Plan-prompt rule ("a how-to that refers to the Merchant's own terminal… gets a `support` Step first and a dependent `knowledge` Step") overshoots. [14] `ef54618a` (3/3) and [15] `451de505` (2/3) were meant to run in parallel but got dependent Plans: serial (p50 17s vs 10s), route Judge min 0.2. Dependent replies are also where facts drop (55%), so fewer needless dependent Plans also helps 07.
  - Narrow the rule: a dependent Step only when the Knowledge answer *changes* with Support's findings (decline fix depends on the decline reason; Wi-Fi steps depend on the model / 2.4 GHz). Two independent asks ("why offline" + "how to set up Wi-Fi" in general; deposits + "how does advance work") → parallel.
  - Few-shot pairs in the prompt: [14] parallel vs [24] dependent, [15] parallel vs [23] dependent.
- **Plan accuracy checks Plan shape:** labelled scenarios gain `plan_type` (`parallel|dependent`). Plan accuracy = agent set **and** plan type match, reported both ways (sets only, sets + type) so the old number stays comparable.
- **Action + product Message planned as `unsupported`** (1/5 live: "dispute this chargeback for me, and how does Pix work?", refusal in Portuguese to an English Message): add a rule + a few-shot example. An action request goes to `support` (which escalates); `unsupported` is only for a Message refused entirely. Add it as a labelled scenario.

**Acceptance**
- [x] Plan accuracy with plan type, tested on hand-built records; old metric still printed
- [x] Labelled `plan_type` on the 6 Mixed scenarios + the new chargeback + Pix scenario
- [ ] Live: [14], [15], [23], [24], chargeback + Pix × 3 runs each, Plans in the comments — deferred to live run (ticket 10, human)
- [x] Threshold proposal for ticket 10: plan accuracy (sets + type) ≥ 90%

## Comments

- **Router prompt** (`app/router.py`): the `addaf4d` rule ("a how-to that refers to the Merchant's own terminal… gets a dependent Step") replaced by: `depends_on` only when the Knowledge answer *changes* with what Support finds; a how-to pointing at one specific thing of the Merchant's ("that model", "my last sale") still gets the lookup first; two independent asks run in parallel. Few-shot lines (Message -> Plan shape): [14] parallel vs [24] dependent, [15] parallel vs [23] dependent. New rule: an action request on the Merchant's own account (dispute a chargeback, cancel a sale, unblock a terminal) is a `support` Step (Support hands it to a person), with the chargeback + Pix example; `unsupported` only for a Message refused entirely. Prompt tests are text checks only (no model).
- **Dataset**: `plan_type` (`parallel|dependent`) is a new optional scenario field, valid only with `intents_needed` (`DatasetError` otherwise). [14] [15] [16] [17] parallel, [23] [24] dependent. New scenario 25: "A customer opened a chargeback on my R$ 127 Visa sale from yesterday: dispute this chargeback for me, and how does Pix work?", `intents_needed` support + knowledge, `plan_type: parallel`, `agent: escalator` (Support escalates the dispute, as the single-intent chargeback scenario). No facts: no stable Pix fact on the Corpus to check. Dataset hash changes (expected).
- **Plan accuracy** (`scripts/eval.py`): records carry `expected_plan_type` (one line in `_run_once`'s record dict; ticket 01 also edits `_run_once`, expect a trivial merge). `plan_accuracy` keeps `correct`/`rate` (agent sets only, unchanged and still the gated threshold) and adds `typed_correct`/`typed_rate` (sets + plan type), overall and per scenario. Records without the label (older results, the committed baseline) count typed == sets. Summary prints both lines. A stored `plan_accuracy` without `typed_correct` is recomputed from the runs.
- **Threshold proposal for ticket 10**: plan accuracy (sets + type) ≥ 90%, on the 7 labelled Mixed scenarios. Not added to `success_checks` here: thresholds are fixed at triage (spec), so ticket 10 / the human decides whether to gate it. The sets-only check stays at ≥90%.
- README: orchestration section (narrowed dependent rule, action → support), eval Plans bullet (two numbers, 7 scenarios), limitations (both items marked "not yet re-measured live").
- Deferred: the live 3× runs of [14], [15], [23], [24] and chargeback + Pix (ticket 10, human).
