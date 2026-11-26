# 07: Synthesizer keeps every Support fact

**Status:** ready-for-agent

**What to build:** Dependent replies stop dropping account facts (dependent facts 55%: `1bfb6e3d` drops 2.4 GHz and the weak signal, `5ab422c7` drops the "another card" hint).

- `app/synthesizer.py` prompt: "Keep every concrete fact from the Customer Support part (amounts, dates, statuses, signal, battery, codes, hints). Shorten wording, never drop facts. Put the Merchant-specific diagnosis before the general procedure, and adapt the procedure to it (e.g. 'your machine only supports 2.4 GHz')."
- Optional cheap check in code: extract numbers / R$ amounts / known hint strings from the Support Step answer and log a warning when one is missing from the reply (`synth_dropped_facts` count on the request line). No retry. This is only a signal.
- Fix the "I couldn't find…" before the transfer on an escalated Step (README limitation), same prompt.

**Acceptance**
- [ ] Prompt rules covered by a test that checks the text (scripted fake model can't judge quality)
- [ ] Dropped-facts check unit-tested if built
- [ ] Live: the 2 dependent scenarios × 5 runs, facts pass ≥ 4/5 each; replies in the comments
