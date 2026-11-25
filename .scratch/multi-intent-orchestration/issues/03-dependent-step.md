# 03: Dependent Step Customer Support → Knowledge, Corpus only

**What to build:** A Knowledge Step with `depends_on: [support step]` runs after that Step and uses its answer to ask a better question ("Wi-Fi setup for the model of Caixa 1"). Account data never reaches the web search.

- The Executor sends a dependent Step only after its dependency's result is in `step_results`.
- The dependent Step's input gets a "Findings from earlier Steps" block holding the dependency's **answer text** (not raw Evidence).
- The Knowledge Agent for a dependent Step is built **without `web_search`** (only `search_corpus` + `escalate_to_human` for a Merchant), enforced in code, not by prompt. Prompt variant has no web_search line.
- Dependency escalated, or its answer is empty/fallback → the dependent Step runs on its `sub_question` without findings.
- `plan_type` = `dependent` when any Step has `depends_on`.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] Support fake's answer text appears in the dependent Knowledge Step's input; its Evidence does not
- [ ] Dependent Knowledge agent's tool list has no `web_search` (asserted); a non-dependent Knowledge Step still has it
- [ ] Ordering: the Knowledge Step never starts before the Support result exists
- [ ] Failed/escalated dependency → Knowledge Step runs without findings
- [ ] Mixed Plan with one dependent and one independent Step works

## Comments
