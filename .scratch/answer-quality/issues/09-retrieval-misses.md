# 09: Retrieval misses

**Status:** done

**What to build:** Fix the 2 known recall@4 misses (`evals/retrieval.json`) without breaking the other 12.

- "Quais as taxas da maquininha Getnet" → `/duvidas/taxas/` not in the top 4. Investigate: chunking of that page, its title/heading in the chunk text, the threshold.
- "Como habilitar o recebimento de vendas via Pix no aplicativo" → a sibling Pix page ranks above it.
- Candidate fixes, smallest first: prepend page title + headings to each chunk's embedded text; adjust chunk size; k 4→6 with the relevance threshold unchanged. One change at a time, re-run `run_retrieval` after each, and record recall per change (a tiny ablation table, which also helps review gap 5).

**Acceptance**
- [x] recall@4 14/14 (or a documented reason why not): recall@4 13/14 (reason below), recall@6 14/14 with k=6
- [x] Ablation table (change → recall) in the comments and the README retrieval section
- [x] Chroma collection rebuilt by the existing hash mechanism; tests pass

## Comments

Ablation (`scripts.eval --retrieval-only`, local embeddings; the non-kept rows measured with exact cosine over the same Chunks in a scratch script, the kept ones on the real Chroma index):

| Change | recall@4 | recall@6 | Notes |
|---|---|---|---|
| Baseline 300/50, title prefix, k=4 | 12/14 | 12/14 | taxas best Chunk 13th, Pix 7th |
| + heading prefix | 13/14 | 14/14 | fixes Pix; taxas 5th |
| heading + 500 chars (dropped) | 13/14 | - | fixes taxas, loses Pix; 49/358 Chunks > 128 tokens |
| heading + 600 chars (dropped) | 14/14 | - | 119/301 Chunks > 128 tokens (ADR 0003 limit), so dropped |
| + k 4→6, threshold 0.5 unchanged | - | 14/14 | kept |

Other sizes with the heading prefix, k=4: 250 13, 350 13, 400 12, 450 13; overlap 0/80 at 300: 13. Noise of ±1 question everywhere.

Decisions:
- Heading prefix: `chunk_page` uses the splitter's `start_index`; a Chunk that starts mid-section gets `<title>\n<nearest heading above>\n<passage>`; a Chunk that starts at its heading isn't prefixed twice. `size` still bounds the passage, not the prefix.
- Hash: `CHUNKING = "title+heading"` is hashed into `collection_name` (new `chunking` param), so a Chunk-format change rebuilds the index even when size/overlap don't change. Verified: `--retrieval-only` logged "corpus index built" with a new collection name.
- `TOP_K` 4→6: the retrieval eval measures at `TOP_K` (what the Knowledge Agent sees), so the eval now prints `recall@6`. Retrieval tests that check the miss mechanics pass `k=4` explicitly; one new test pins the default to 6. README, eval docstrings and the `evals/retrieval.json` comment say recall@k (the comment change changes `retrieval_sha256`).
- Why not recall@4 14/14: "Quais as taxas da maquininha Getnet" is generic; `/aluguel/` and the Link de Pagamento pages list prices with "taxas"/"maquininha" and outrank the FAQ. Only larger Chunks fixed it at k=4, and those break the 128-token limit.
- Threshold unchanged; top similarity of off-topic probes with the heading prefix unchanged (weather .34, "capital of France" .27); lowest best-expected similarity .65.

Left out / for ticket 10:
- k=6 gives the Knowledge Agent ~600 more chars per search and can add Sources (all hits >= 0.5). Its effect on facts, Judge Scores and tokens is unmeasured: deferred to live run (ticket 10, human).
- Chroma data is gitignored (`state/`), nothing committed.
- Baseline README line "recall@4 12/14" left as is (historical).
