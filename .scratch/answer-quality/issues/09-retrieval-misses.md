# 09: Retrieval misses

**Status:** ready-for-agent

**What to build:** Fix the 2 known recall@4 misses (`evals/retrieval.json`) without breaking the other 12.

- "Quais as taxas da maquininha Getnet" → `/duvidas/taxas/` not in the top 4. Investigate: chunking of that page, its title/heading in the chunk text, the threshold.
- "Como habilitar o recebimento de vendas via Pix no aplicativo" → a sibling Pix page ranks above it.
- Candidate fixes, smallest first: prepend page title + headings to each chunk's embedded text; adjust chunk size; k 4→6 with the relevance threshold unchanged. One change at a time, re-run `run_retrieval` after each, and record recall per change (a tiny ablation table, which also helps review gap 5).

**Acceptance**
- [ ] recall@4 14/14 (or a documented reason why not)
- [ ] Ablation table (change → recall) in the comments and the README retrieval section
- [ ] Chroma collection rebuilt by the existing hash mechanism; tests pass
