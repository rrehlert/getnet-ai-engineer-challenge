# 11: Narrow dependent Plans; keep the product part of action + product Messages

**Status:** ready-for-agent

**What to build:** Router Plan fixes left as future work in `ORCHESTRATION_RUN_DIARY.md` (ticket 07 eval, "Decision (human): accept…").

- **Dependent overshoot:** the `addaf4d` Plan-prompt rule ("a how-to that refers to the Merchant's own terminal… gets a `support` Step first and a dependent `knowledge` Step") overshoots. [14] `ef54618a` (3/3) and [15] `451de505` (2/3) were meant to run in parallel but got dependent Plans: serial (p50 17s vs 10s), route Judge min 0.2. Dependent replies are also where facts drop (55%), so fewer needless dependent Plans also helps 07.
  - Narrow the rule: a dependent Step only when the Knowledge answer *changes* with Support's findings (decline fix depends on the decline reason; Wi-Fi steps depend on the model / 2.4 GHz). Two independent asks ("why offline" + "how to set up Wi-Fi" in general; deposits + "how does advance work") → parallel.
  - Few-shot pairs in the prompt: [14] parallel vs [24] dependent, [15] parallel vs [23] dependent.
- **Plan accuracy checks Plan shape:** labelled scenarios gain `plan_type` (`parallel|dependent`). Plan accuracy = agent set **and** plan type match, reported both ways (sets only, sets + type) so the old number stays comparable.
- **Action + product Message planned as `unsupported`** (1/5 live: "dispute this chargeback for me, and how does Pix work?", refusal in Portuguese to an English Message): add a rule + a few-shot example. An action request goes to `support` (which escalates); `unsupported` is only for a Message refused entirely. Add it as a labelled scenario.

**Acceptance**
- [ ] Plan accuracy with plan type, tested on hand-built records; old metric still printed
- [ ] Labelled `plan_type` on the 6 Mixed scenarios + the new chargeback + Pix scenario
- [ ] Live: [14], [15], [23], [24], chargeback + Pix × 3 runs each, Plans in the comments
- [ ] Threshold proposal for ticket 10: plan accuracy (sets + type) ≥ 90%
