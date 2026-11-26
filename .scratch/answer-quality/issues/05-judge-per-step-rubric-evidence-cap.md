# 05: Judge: rubric per Step, Evidence cap per Step

**Status:** ready-for-agent

**Blocked by:** 01

**What to build:** Multi-Step replies get a fair `answer` Judge.

- When the Plan has ≥2 Steps, the `answer` Judge input lists the Plan. It shows the rubric of **each** Step's agent, labelled by Step, and groups the Evidence by Step (each Evidence item tagged with the Step id that produced it). This needs the graph to keep the Step id on Evidence. Check `app/graph.py` / Executor and add it if missing.
- Evidence cap: `EVIDENCE_CAP` applies **per Step** (6000 each), not to the total. Add a total hard cap (e.g. 18000) with the existing truncation marker.
- Single-Step replies: unchanged input, except the 04 changes.

**Acceptance**
- [ ] Evidence carries its Step id (graph test with fake nodes)
- [ ] Multi-Step Judge input has one rubric per Step and Evidence grouped by Step (fake model captures it)
- [ ] Per-Step cap and total cap tested
- [ ] Using ticket 01's truncation count: truncated runs before vs after, in the comments
- [ ] `--rejudge`: deltas for the parallel and dependent scenarios (`ef54618a`, `451de505`, `cbdc2a5e`, `8f86656b`, `5ab422c7`, `1bfb6e3d`)
