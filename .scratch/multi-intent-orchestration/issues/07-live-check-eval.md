# 07: Live check, eval re-run, README

**What to build:** Show on real models that Mixed questions are answered in full, without regressing single-topic ones, and document it.

- Throwaway stack. `scripts/scenarios.py`: the 4 labelled Mixed + 2 dependent scenarios; check the Plans, the dependent Step's Corpus-only search (no `web_search` in its steps), the Critic/Replan behaviour, and an escalation across Steps by hand.
- `uv run python -m scripts.eval` vs `evals/baseline.json`; the thresholds from the spec, decided before the run.
- README: graph diagram, orchestration section (Plan, Executor, Synthesizer, Critic, Replan; why not a supervisor; privacy of the dependent Step), `/chat` `intents`/`plan`, results by plan type, limitations. Diary entry.

**Blocked by:** 01, 02, 03, 04, 05, 06

**Status:** done

- [x] Live check notes with trace ids in the diary
- [x] Eval results saved; thresholds reported pass/fail as they came out
- [x] README updated and `ORCHESTRATION_RUN_DIARY.md` filled in: live check, eval by plan type vs thresholds (off the clock)

## Comments

Live check 18:27–18:48 on a throwaway stack (port 8001): 2 Plan problems found and fixed (`addaf4d`: dependent Plan for a how-to about the Merchant's own terminal; dependent Knowledge forced to search the Corpus first), one fact widened after the run (`16fb291`). Escalation across Steps 4/5 by hand, anonymous Mixed question OK. Eval 72 runs, all 4 thresholds pass (Mixed incomplete 92% → 40%, single-Step facts 81%, routing 100%, plan accuracy 100%); the human accepted without re-tuning. Notes and traces: `ORCHESTRATION_RUN_DIARY.md`; README updated.
