# 08: Reply grounding rules

**Status:** ready-for-agent

**What to build:** Fix the real grounding faults found in the Judge reasons (Knowledge prompt `app/knowledge.py` `_BASE_PROMPT`, Synthesizer prompt).

- **Conflicting sources:** when the search results disagree on a figure, give the range or the values with their sources and say they differ (euro: 6.38 vs 6.52).
- **Procedures:** give only steps and menu paths that appear in the Evidence. If the Corpus has no procedure, say so and point to the source page, don't write generic steps. Check `ef54618a` first: if ticket 01 shows its Evidence was just truncated, note that and keep the rule anyway.
- **No overclaims:** answer yes/no only when the Evidence states it; otherwise say what the Evidence says ("Getnet needs a Pix key linked to your receiving account"). Comparisons need Evidence for both sides; if one side is missing, say so (Get Clássica vs Get Smart).

**Acceptance**
- [ ] Prompt text tests for the three rules
- [ ] Live: `78ffaf1c`, `ef54618a`, `e2a96e21`, `fa42d2a0` × 3 runs, replies + new-Judge scores in the comments
- [ ] No fact regression on single-Step scenarios (eval subset)
