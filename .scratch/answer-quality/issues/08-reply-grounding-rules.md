# 08: Reply grounding rules

**Status:** done

**What to build:** Fix the real grounding faults found in the Judge reasons (Knowledge prompt `app/knowledge.py` `_BASE_PROMPT`, Synthesizer prompt).

- **Conflicting sources:** when the search results disagree on a figure, give the range or the values with their sources and say they differ (euro: 6.38 vs 6.52).
- **Procedures:** give only steps and menu paths that appear in the Evidence. If the Corpus has no procedure, say so and point to the source page, don't write generic steps. Check `ef54618a` first: if ticket 01 shows its Evidence was just truncated, note that and keep the rule anyway.
- **No overclaims:** answer yes/no only when the Evidence states it; otherwise say what the Evidence says ("Getnet needs a Pix key linked to your receiving account"). Comparisons need Evidence for both sides; if one side is missing, say so (Get Clássica vs Get Smart).

**Acceptance**
- [x] Prompt text tests for the three rules
- [ ] Live: `78ffaf1c`, `ef54618a`, `e2a96e21`, `fa42d2a0` × 3 runs, replies + new-Judge scores in the comments — deferred to live run (ticket 10, human)
- [ ] No fact regression on single-Step scenarios (eval subset) — deferred to live run (ticket 10, human)

## Comments

- **Knowledge prompt** (`app/knowledge.py` `_BASE_PROMPT`, so the regular, anonymous and corpus-only agents all get them): three rules after "Ground every claim". (1) Figures that disagree: give the range or each value with its source, say they differ, don't pick one. (2) Procedures: only steps and menu paths from the tool results, in their order; with no procedure, say so and point the Merchant to the page by its title (titles, not URLs: the existing "don't list URLs" rule stays, Sources are attached). Never generic steps. (3) Yes/no only when the results state it, otherwise what they state (Pix key example from the ticket); a comparison needs results for both sides, else say what was found for each and that the other is missing, no ranking.
- **Synthesizer prompt** (on top of ticket 07): keep differing values with their sources; add no steps or menu paths, keep each menu path as the part that gave it; don't turn a hedged answer into yes/no or a one-sided comparison into a ranking. Needed because the Synthesizer rewrites the Knowledge answer and could undo the rules.
- **`ef54618a` check:** the orchestration run results (`20261125T214947Z.json`, pre ticket 01) keep no Evidence, so truncation can't be confirmed from records. Reading the 3 replies against the Corpus and `data/merchants.json`: "Settings > Wi-Fi", "Settings > Connections > Chip" and "hold the power button for 10 seconds" are Merchant fixture hints (Support Evidence), and "Wi-Fi > Procurar Redes" is the Corpus page. So the menu paths are grounded, but run 1 swaps the Corpus path for the fixture's "Settings > Wi-Fi" in the setup steps and adds generic ones ("check the Wi-Fi on another device"). Likely the Judge didn't see the Support Evidence (6000-char total cap, ticket 05) plus that swap. Rule kept anyway, plus the Synthesizer "keep each menu path as the part that gave it" for the swap. Re-check with stored Evidence in ticket 10.
- **Seams:** prompt text at `build_prompt` (Knowledge) and `make_synthesizer` (prompt seen by the model), like ticket 07. A scripted fake can't judge quality. Seams not confirmed with a human (agent run).
- **README:** Knowledge Agent and Synthesizer bullets; Get Clássica limitation (marked as addressed in the prompt, not checked live).
- **Deferred:** live runs (`78ffaf1c`, `ef54618a`, `e2a96e21`, `fa42d2a0` × 3) and the single-Step fact regression check → ticket 10, human.
