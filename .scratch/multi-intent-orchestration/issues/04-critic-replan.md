# 04: Critic checks the reply; one Replan; honest partial answer

**What to build:** After the Synthesizer, a Critic checks each sub-question against the reply. If something is uncovered, the Router Agent replans once for the gaps only. The final reply says plainly what is still missing.

- Critic node (`app/critic.py`): one structured call, only for ≥2-Step Plans with no escalated Step. Input: sub-questions + drafted reply. Output `uncovered: list[step_id]`. Uncovered = unanswered **or** answered only with "not found". Unparseable → covered (warning).
- No gaps → END. Gaps and not `replanned` → Replan.
- Replan: the Router Agent is called with the Plan, the Step results and the uncovered ids; returns new Steps (same `Plan` schema and repair rules) for the gaps only (a reworded sub-question or the other specialist). New ids continue after the existing ones; prior results are kept; `replanned = true`.
- New Steps → Executor → Synthesizer with "state plainly any sub-question the results don't answer" → END. No second Critic. At most 1 Replan.
- `/chat` `plan` = the final Plan, including the Replan Steps. Log `replanned`.

**Blocked by:** 02

**Status:** ready-for-agent

- [ ] Critic covered → END, the Router is called once
- [ ] Critic gap → the Router is called a second time with the gaps; the new Step runs; the Synthesizer re-runs with the missing-parts rule; the Critic is called once in total
- [ ] Replan never happens twice (a forced gap after Replan still ends)
- [ ] One-Step Plan: the Critic fake is never invoked
- [ ] Critic unparseable → treated as covered
- [ ] `plan` in the response includes the Replan Steps; `replanned` logged

## Comments
