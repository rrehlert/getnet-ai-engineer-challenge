# 07: Synthesizer keeps every Support fact

**Status:** done

**What to build:** Dependent replies stop dropping account facts (dependent facts 55%: `1bfb6e3d` drops 2.4 GHz and the weak signal, `5ab422c7` drops the "another card" hint).

- `app/synthesizer.py` prompt: "Keep every concrete fact from the Customer Support part (amounts, dates, statuses, signal, battery, codes, hints). Shorten wording, never drop facts. Put the Merchant-specific diagnosis before the general procedure, and adapt the procedure to it (e.g. 'your machine only supports 2.4 GHz')."
- Optional cheap check in code: extract numbers / R$ amounts / known hint strings from the Support Step answer and log a warning when one is missing from the reply (`synth_dropped_facts` count on the request line). No retry. This is only a signal.
- Fix the "I couldn't find…" before the transfer on an escalated Step (README limitation), same prompt.

**Acceptance**
- [x] Prompt rules covered by a test that checks the text (scripted fake model can't judge quality)
- [x] Dropped-facts check unit-tested if built
- [ ] Live: the 2 dependent scenarios × 5 runs, facts pass ≥ 4/5 each; replies in the comments — deferred to live run (ticket 10, human)

## Comments

- **Prompt:** the fact rule is in the Synthesizer `PROMPT` as worded in the ticket. Test (`tests/test_synthesizer.py`) checks the rule text reaches the model; quality is for the live run.
- **Escalated Step:** the root cause was the prompt showing an escalated Step's empty answer as `(no answer)`, so the model said "I couldn't find…". Now `part_answer` shows it as `(handed over to a person: a transfer message follows your reply)`, plus a rule: not unanswered, don't say it couldn't be found, leave it out (the Escalator's transfer message follows). The existing "say once what couldn't be found" rule stays for real misses.
- **Dropped-facts check (built):** `dropped_facts(support_answer, reply)` returns the numbers and known hints of a Support answer missing from the reply. Numbers compare by digits only, so `2.4` = `2,4` and `R$ 1.817,26` = `1,817.26` (replies switch language and format). Hints are a small bilingual table (`offline`, `weak`/`fraco`/`débil`, `GHz`, `another card`/`outro cartão`/`otra tarjeta`, `Pix`), since the Support answer and reply can be in different languages. Only non-escalated `support` Steps are checked; the Knowledge part isn't.
- **Signal only:** the Synthesizer sets `synth_dropped_facts` (new `GraphState` key) when its model reply is used; a warning logs the count only (the facts are account data). The request line has `synth_dropped_facts`, null without a synthesized reply (one-Step Plans, Synthesizer error/empty reply → joined answers). After a Replan the last Synthesizer's count wins. No retry.
- **Known noise:** exact digit match, so a reply writing `24/11/2026` for a Support `24/11` counts as a drop; a reply that omits an unimportant number (e.g. a battery %) counts too. Fine for a signal; don't gate on it.
- **Seams:** tested at `make_synthesizer` (prompt text, update), `dropped_facts`, and the `/chat` request line (fake graph nodes, no model calls). Seams not confirmed with a human (agent run); chosen as the module's public interface.
- **README:** Synthesizer bullet, request-line fields, and the two limitations (marked addressed, not re-measured live).
- **Deferred:** live acceptance (2 dependent scenarios × 5 runs) → ticket 10, human.
