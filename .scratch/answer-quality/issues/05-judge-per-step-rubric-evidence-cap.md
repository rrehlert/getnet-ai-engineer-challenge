# 05: Judge: rubric per Step, Evidence cap per Step

**Status:** done

**Blocked by:** 01

**What to build:** Multi-Step replies get a fair `answer` Judge.

- When the Plan has ≥2 Steps, the `answer` Judge input lists the Plan. It shows the rubric of **each** Step's agent, labelled by Step, and groups the Evidence by Step (each Evidence item tagged with the Step id that produced it). This needs the graph to keep the Step id on Evidence. Check `app/graph.py` / Executor and add it if missing.
- Evidence cap: `EVIDENCE_CAP` applies **per Step** (6000 each), not to the total. Add a total hard cap (e.g. 18000) with the existing truncation marker.
- Single-Step replies: unchanged input, except the 04 changes.

**Acceptance**
- [x] Evidence carries its Step id (graph test with fake nodes)
- [x] Multi-Step Judge input has one rubric per Step and Evidence grouped by Step (fake model captures it)
- [x] Per-Step cap and total cap tested
- [ ] Using ticket 01's truncation count: truncated runs before vs after, in the comments: deferred to live run (ticket 10, human)
- [ ] `--rejudge`: deltas for the parallel and dependent scenarios (`ef54618a`, `451de505`, `cbdc2a5e`, `8f86656b`, `5ab422c7`, `1bfb6e3d`): deferred to live run (ticket 10, human)

## Comments

- Step id: `Evidence` gets an optional `step` (Step id). The Executor's `run_step` tags each item of its specialist's Evidence, so `step_results[id]["evidence"]` and the Synthesizer's concatenated `evidence` both carry it. Single-Step paths (specialist straight from the Router) leave it untagged. Test: `tests/test_executor.py` (three fake Steps; the existing dedup test now expects the tag).
- Caps (`app/judge.py`): `EVIDENCE_CAP = 6000` per Step, new `EVIDENCE_TOTAL_CAP = 18000` on the whole text, same `[Evidence truncated: N more characters cut]` marker. Evidence with one Step id (or none) is formatted exactly as before (no header); with several, one `Step <id>:` block per Step, in Step id order, items numbered across Steps. The total cap matters only after a Replan (up to `MAX_STEPS` Steps) or with headers/markers on 3 near-full Steps. `format_evidence` is shared with the Escalator, so its prompt also gets the per-Step blocks.
- `answer` Judge, Plan with 2+ Steps and no Handoff Brief: `ANSWER_PLAN_PROMPT` (same base text as `ANSWER_PROMPT`) with one `Step <id> (<agent>): <rubric>` line per Step (`answer_rubric`: the login rubric for an anonymous visitor's `support`/`human` Step), and the human input adds `Plan:` (one Step per line, as the `route` Judge sees it). Each part is judged by its Step's rubric "against the Evidence of every Step" (not only its own: a dependent Step uses its dependency's findings). An escalated multi-step Turn keeps the escalation rubric (the brief is what is judged), with Evidence grouped by Step. Single-Step input unchanged.
- Eval: `evidence_truncated` now comes from `judge.evidence_truncated(evidence)` (true if the per-Step or the total cap cut anything), so a 2-Step reply of 5000+5000 characters is no longer counted as truncated. `evidence_chars` stays the length before any cap (no Step headers). Records keep `step` on Evidence, so `--rejudge` regroups it. Results files from before this ticket have untagged multi-step Evidence: re-judged, it is one block under the 6000 cap (as before), so re-run rather than re-judge for the per-Step comparison.
- Hash: `judge_prompt_sha256` adds `answer_plan` and `evidence_total_cap`; the next run warns against the baseline.
- README (Judge Types, eval Output) and GLOSSARY (Evidence) updated.
- Deferred to live run (ticket 10, human): truncated runs before vs after (needs a real run's records), `--rejudge` deltas for the parallel and dependent scenarios.
