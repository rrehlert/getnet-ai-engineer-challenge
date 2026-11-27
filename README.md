# Getnet Multi-Agent Support

[![CI](https://github.com/rrehlert/getnet-ai-engineer-challenge/actions/workflows/ci.yml/badge.svg)](https://github.com/rrehlert/getnet-ai-engineer-challenge/actions/workflows/ci.yml)

A containerized multi-agent support assistant for Getnet merchants. A **Router Agent** classifies each Message by Intent. It then hands the Message to a **Knowledge Agent** (RAG over Getnet's public site plus web search) or a **Customer Support Agent** (tools over mock account data), or refuses it itself. When the bot can't help, or the Merchant asks for a person, a fourth agent, the **Escalator Agent**, writes a Handoff Brief and hands the Conversation to a human **Operator** ([Human takeover](#human-takeover)).

Domain vocabulary is in [`GLOSSARY.md`](GLOSSARY.md). Architecture decisions are in [`docs/adr/`](docs/adr/). The spec and tickets are in [`.scratch/getnet-multi-agent/`](.scratch/getnet-multi-agent/).

After the evaluation, an improvement run fixed several weak spots (Judge Evidence and model, scenario facts, log privacy, container, CI). Its specs are [`.scratch/improvement-fixes/`](.scratch/improvement-fixes/), [`.scratch/eval-expansion/`](.scratch/eval-expansion/) (the [eval runner](#eval-runner)), [`.scratch/conversations-identity/`](.scratch/conversations-identity/), [`.scratch/human-takeover/`](.scratch/human-takeover/) and [`.scratch/demo-clients/`](.scratch/demo-clients/) (the [demo client](#demo-client)), and its clock, sessions and decisions are in [`IMPROVEMENT_RUN_DIARY.md`](IMPROVEMENT_RUN_DIARY.md).

## Quick start

```bash
cp .env.example .env        # set OPENAI_API_KEY (an OpenRouter key by default)
docker compose up --build   # builds the image, builds the RAG index at startup, serves on :8000
```

The container runs as a non-root user (`app`, uid 10001). All state lives on one named volume, `state` (mounted at `/app/state`): the Corpus index (`chroma/`) and the Conversations database (`conversations.db`). Recreating or restarting the container reuses both; the index is rebuilt only when the Corpus, embedding model or chunking settings change. `docker compose down -v` deletes both. Conversations survive a restart, but login tokens do only if `JWT_SECRET` is set in `.env`; with the default empty secret, log in again after a restart (old tokens get 401).

Then open **http://localhost:8000/** for the [demo client](#demo-client), or use the shell helpers below.

> **Tip:** with Conversation memory and human escalation, the system is easier to see in the demo client: a private window for the Merchant and a normal one for the Operator, new Turns polled automatically, and the Handoff Brief, account and events side by side. The shell helpers cover the same flows, but in the CLI the Merchant has to run `turns` to see Operator replies.

`/health` returns `{"status":"ok"}` once the index is ready. Until then it returns 503 `{"status":"starting"}`. The compose healthcheck waits for it.

Try it with a small shell helper (needs `jq`). `/chat` takes the Merchant only from a login token, so log in first for account questions; compose enables the dev login (`DEMO_LOGIN=true`). Without a token you are an anonymous visitor: product questions only.

```bash
# --- Merchant (bash or zsh; tokens last 1 hour) ---
# login [user_id]   log in via the dev login (default cliente1988); starts a new Conversation
login() { new; TOKEN=$(curl -s localhost:8000/dev/login -H 'content-type: application/json' \
  -d "$(jq -n --arg u "${1:-cliente1988}" '{user_id: $u}')" | jq -r .access_token); }
# logout            back to anonymous visitor (product questions only, nothing stored)
logout() { unset TOKEN; new; }
# new               start a new Conversation on the next chat
new() { unset CID; LAST=0; }
# chat "<message>" [conversation_id]   continues the arg's Conversation, else $CID, and saves the reply's id in $CID.
# An error (expired token, closed Conversation) keeps $CID, so the Conversation isn't silently replaced.
chat() { local r c; r=$(curl -s localhost:8000/chat -H 'content-type: application/json' -H "${TOKEN:+authorization: Bearer $TOKEN}" \
  -d "$(jq -n --arg m "$1" --arg c "${2:-$CID}" '{message: $m} + (if $c == "" then {} else {conversation_id: $c} end)')")
  c=$(jq -r '.conversation_id // empty' <<<"$r"); [ -n "$c" ] && CID=$c; jq <<<"$r"
  case $(jq -r '.mode // empty' <<<"$r") in waiting_human|human) echo "(handed to a person: run 'turns' for Operator replies)" >&2;; esac; }
# turns             Turns of $CID added since the last call (Operator replies arrive only this way)
turns() { local r; r=$(curl -s "localhost:8000/conversations/$CID/turns?after=${LAST:-0}" -H "authorization: Bearer $TOKEN")
  jq -c '.mode, (.turns[]? | {id, role, content})' <<<"$r"; LAST=$(jq -r "[.turns[]?.id, ${LAST:-0}] | max" <<<"$r"); }

# --- Operator (separate terminal) ---
# oplogin [operator_id]   default operador1
oplogin() { OP=$(curl -s localhost:8000/dev/login -H 'content-type: application/json' \
  -d "$(jq -n --arg u "${1:-operador1}" '{user_id: $u}')" | jq -r .access_token); }
# opqueue           waiting Conversations, newest first, one per line
opqueue() { curl -s localhost:8000/operator/queue -H "authorization: Bearer $OP" \
  | jq -c 'if .conversations then .conversations[] | {conversation_id, priority, category, customer_ask} else . end'; }
# opclaim [conversation_id]   claims it (default: newest in the queue), saves it in $OCID, prints the Handoff Brief
opclaim() { OCID=${1:-$(curl -s localhost:8000/operator/queue -H "authorization: Bearer $OP" | jq -r '.conversations[0].conversation_id // empty')}
  [ -z "$OCID" ] && { echo "queue is empty" >&2; return 1; }
  curl -s -X POST "localhost:8000/operator/conversations/$OCID/claim" -H "authorization: Bearer $OP" | jq '.handoff.brief // .'; }
# opreply "<text>" [conversation_id]   reply as the claiming Operator (default $OCID; used_suggestion false)
opreply() { curl -s -X POST "localhost:8000/operator/conversations/${2:-$OCID}/reply" -H 'content-type: application/json' \
  -H "authorization: Bearer $OP" -d "$(jq -n --arg t "$1" '{content: $t, used_suggestion: false}')" | jq '.mode // .'; }
# ophandback / opclose [conversation_id]   back to the bot / end it (default $OCID)
ophandback() { curl -s -X POST "localhost:8000/operator/conversations/${1:-$OCID}/handback" -H "authorization: Bearer $OP" | jq '.mode // .'; }
opclose() { curl -s -X POST "localhost:8000/operator/conversations/${1:-$OCID}/close" -H "authorization: Bearer $OP" | jq '.mode // .'; }
```

Merchant:

```bash
login
chat "Do I need a bank account to receive my sales via Pix?"        # Knowledge (RAG)
chat "What's the euro exchange rate today?"                         # Knowledge (web search)
new
chat "When will the money from yesterday's sales be deposited?"     # Customer Support
new
chat "My card machine is offline"                                   # Customer Support
chat "It's the Smart one"                                           # follow-up: same Conversation, in context
new
chat "Show me cliente2024's sales"                                  # refused by the Router

logout
chat "When is my next deposit?"                                     # anonymous: the "log in" reply
```

Human takeover, two terminals (paste the helpers into both; easier in the [demo client](#demo-client), see the tip above):

```bash
# Merchant
login cliente2010
chat "Minha maquininha do caixa principal parou de aceitar cartão"  # Customer Support, from the account
chat "Já reiniciei e continua o erro, quero falar com um atendente"  # escalator → mode waiting_human
chat "Alguém aí?"                                                   # stored for the Operator, answer ""

# Operator
oplogin
opqueue                       # waiting Conversations
opclaim                       # newest in the queue (or opclaim <conversation_id>); brief refreshed with "Alguém aí?"
opreply "Vamos enviar uma maquininha nova amanhã."
ophandback                    # or opclose

# Merchant
turns                         # the Operator's reply, then the "back with the virtual assistant" Turn
chat "Que horas ela chega?"   # bot again, with the Operator's reply in its history
```

Follow the request and Judge log lines in another terminal:

```bash
docker compose logs --tail 0 -f --no-log-prefix api | jq -R 'fromjson? // empty | select(.trace_id)'
```

## Login, Conversations and retention

- **Login.** Identity comes only from a verified JWT, never from the request body ([ADR 0005](docs/adr/0005-identity-from-verified-token.md)). In the demo, `POST /dev/login {user_id}` issues one (HS256, 1 hour). It only exists with `DEMO_LOGIN=true`, which compose sets and which is off by default. An invalid or expired token gets 401 and is never treated as anonymous.
- **Anonymous access.** `/chat` without a token answers product questions (Knowledge Agent) and refuses off-topic ones as usual. Account questions get a fixed bilingual "log in to see your account" reply; the Customer Support Agent never runs. Nothing is stored.
- **Conversations.** A logged-in Merchant's Messages are kept as Conversations of Turns in SQLite, the single store ([ADR 0004](docs/adr/0004-sqlite-single-store.md)), on the `state` volume, so they survive a restart. Pass back `conversation_id` to continue one. The Router and both specialists see its last 10 Turns. `GET /conversations` and `GET /conversations/{id}/turns` list and read your own; anyone else's is a 404.
- **Retention.** At startup, Conversations not updated within `CONVERSATION_RETENTION_DAYS` (default 30) are deleted with their Turns.

Details are under [Overview](#overview) (Identity, Conversations) and [Privacy](#privacy).

## Human takeover

The challenge's bonus: a fourth agent that requests help from a human Operator. Design: [ADR 0006](docs/adr/0006-human-takeover-via-conversation-mode.md); spec and tickets: [`.scratch/human-takeover/`](.scratch/human-takeover/).

- **Modes.** Each Conversation has a Mode: `bot` → `waiting_human` (Escalation) → `human` (an Operator claims it) → back to `bot` (handback) or `closed`. A `waiting_human` Conversation can also be closed without a claim (spam, Merchant gave up). Any other transition → 409.
- **Escalation**, two ways, logged-in Merchants only:
  - the Merchant asks for a person: the Router classifies Intent `human`;
  - a specialist decides it can't resolve the case and calls `escalate_to_human(reason)`: the agent loop stops on the call and its draft is discarded. The prompts make this a last resort (an action only a person can take, the Merchant still stuck after the bot's answer, a human decision); a question the bot can answer even in part is answered. A Merchant missing from the fixture still has this tool, as their only one.
- **Escalator Agent** (`app/escalator.py`): one structured call, no tools. It reads the recent history, the escalation reason, the Intent and the Turn's Evidence and Sources, and writes the **Handoff Brief** (`reason`, `customer_ask`, `summary`, `attempted`, `category`, `priority` low/normal/high, `language`, `suggested_reply`) plus a short transfer message in the Merchant's language (fixed bilingual fallback if missing or unparseable). `/chat` then, in one transaction, stores the Turns, opens a **Handoff** with the brief and sets Mode `waiting_human`; the reply has `agent: escalator` and `mode: waiting_human`. The brief is stored, never logged or returned to the Merchant.
- **While not in `bot` Mode the graph doesn't run.** In `waiting_human`/`human`, `/chat` stores the Message as a `user` Turn and returns `answer: ""`, `intent`/`agent` null (log outcome `queued`, no Judges); a `closed` Conversation → 409 `conversation_closed`. Every `/chat` reply and the Turns listing carry `mode`; the Merchant polls `GET /conversations/{id}/turns?after=<turn id>` for Operator replies. Writes are conditional on the Mode read, so a lost race is a 409 (`mode_changed`), never a bot answer in a taken-over Conversation.
- **Anonymous visitors** asking for a person get the login reply ("log in to see your account or talk to an agent"), as for account questions; nothing is stored.
- **Operator API** (`app/operator.py`), role `operator` only (no token 401, Merchant 403). Operators see only Conversations that had a Handoff or carry a Review flag; any other id → 404. Mock Operators: `operador1`, `operador2`.

  ```
  GET  /operator/queue                          waiting_human, newest first: category, priority, customer_ask, created_at
  GET  /operator/mine                           human, claimed by the caller, newest claim first (queue fields + claimed_at)
  GET  /operator/review                         Review-flagged Conversations (any Mode), newest first
  GET  /operator/conversations/{id}             Turns, current Handoff Brief, Mode, claim, Review flag, Merchant's account from the fixture;
                                                personal data masked (`redacted: true`) unless the caller holds the open claim (see Privacy)
  POST /operator/conversations/{id}/claim       waiting_human → human (atomic; second claim → 409); refreshes the brief if the Merchant wrote more
  POST /operator/conversations/{id}/reply       {content, used_suggestion}; claiming Operator only, stored as an `operator` Turn
  POST /operator/conversations/{id}/handback    human → bot; claiming Operator only; stores a fixed bilingual "back with the virtual assistant" Turn
  POST /operator/conversations/{id}/close       claiming Operator in human, any Operator in waiting_human; stores a fixed "closed" Turn
  POST /operator/conversations/{id}/reviewed    clears the Review flag
  GET  /operator/conversations/{id}/events      recent log lines of the Conversation's traces (see Demo client)
  ```

  Wrong Mode → 409 (`not_waiting`, `wrong_mode`); another Operator's claim → 403 (`not_claimer`). Account data comes from `data/merchants.json` by software, never from the model.
- **After handback** the bot sees Operator Turns in its history as assistant messages prefixed `[Human agent]`, so follow-ups continue in context.
- **Audit.** Every Operator action (`claim`, `reply` with `used_suggestion`, `handback`, `close`, `reviewed`) is an `audit` row: operator, action, conversation id, time. No message text or brief. Reads aren't audited. The retention purge deletes Handoffs with their Conversation and keeps audit rows.
- **Quality.** On an escalated Turn the `answer` Judge uses an escalation rubric (brief faithful to the Conversation, no invented claims; transfer message in the Merchant's language) and sees the brief. An `answer` Judge Score below 0.7 sets the Conversation's **Review flag** (no Mode change); route and coverage scores never do. Operator replies never go through `/chat`, so no Judge scores them.

## Demo client

A small web page for trying the system without curl, outside the challenge's core deliverable. Spec and tickets: [`.scratch/demo-clients/`](.scratch/demo-clients/). It is plain HTML/JS/CSS in `app/static/`, served by the app at `/` (no build step, no CDN, `Content-Security-Policy: default-src 'self'`). All user and model text is rendered as text, never as HTML; a test fails if a script writes HTML from anything but a static string.

- **Login.** With `DEMO_LOGIN=true` (compose) a dropdown lists the demo users from `GET /dev/users` (fixture Merchants and mock Operators), plus a free-text id. Without it, paste a token. The token is kept in `localStorage`; a 401 sends you back to login ("Session expired").
- **Anonymous.** Before logging in you can chat as an anonymous visitor: product questions only, nothing stored.
- **Merchant view.** Your Conversations with their Mode, the chat with Sources under each answer, a banner while waiting for or talking to an Operator (Operator replies are labelled "Operator"), a read-only closed Conversation with "Start a new conversation", and your account from `/me`.
- **Operator view.** Tabs **Queue** (waiting, newest first), **Mine** (claimed by you) and **Review** (flagged). The detail shows the Turns, the Handoff Brief, the Merchant's account from the fixture, an events panel, and a reply box prefilled with the suggested reply (`used_suggestion` is true only if it is sent unchanged). The buttons follow the Mode and the claim. The open Conversation is reopened after a reload.
- **Polling**, no push: the open Conversation every 2 s, the lists every 5 s, paused while the tab is hidden.
- **Events panel.** `GET /operator/conversations/{id}/events` returns the log lines of that Conversation's traces: its `request` lines and the Judge lines logged later for the same `trace_id`, oldest first (Operator only, same visibility rule as the detail). They come from an in-memory buffer: a second logging handler keeps the last 2000 lines exactly as written to stdout (already redacted); stdout stays the source of record. **Limits:** the buffer is lost on restart; it is per process, so it works only with a single instance; it is bounded, so older events drop out and an older Conversation can show an empty panel. Plain-text warnings (e.g. a failed Judge) have no `trace_id` and don't show. There is no global log tail.

Two-window walkthrough: open a private window as a Merchant and a normal one as `operador1`.

1. Merchant `cliente1975`: "Meu depósito de ontem não caiu, o que aconteceu?" (answered from the account: deposits returned, bank account closed), then "Preciso trocar minha conta bancária para receber" (escalates).
2. Operator: the Conversation is in the Queue; open it, claim it (it moves to Mine), send the suggested reply, hand back. The Merchant sees the reply as "Operator", then the bot again.
3. Merchant `cliente2010`: "Minha maquininha do caixa principal parou de aceitar cartão", then "Já reiniciei e continua o erro, preciso de outra máquina" (escalates). The Operator closes it; the Merchant's Conversation becomes read-only.

Demo users:
- **`cliente1988`** (Padaria Pão Dourado): offline Terminal (weak Wi-Fi), card declines, D+1/D+30 Settlements. Used by the evals.
- **`cliente2024`** (Livraria Página Viva): everything healthy, D+0 Settlements. Used by the evals.
- **`cliente1975`** (Restaurante Sabor da Serra): deposits returned and held because the bank account on file is closed; changing it needs a person, so it leads to an Escalation.
- **`cliente2010`** (Farmácia Bem Viver): card reader fault on one Terminal; restart hint first, a replacement needs a person.
- **`cliente2077`** (Ateliê Linha & Agulha): quiet Merchant, few sales, small Settlements.
- **`operador1`**, **`operador2`**: Operators. Any other id logs in as a Merchant with no account.

To start the demo with an empty Queue and Review list (keeps the Corpus index):

```bash
docker compose stop api
docker compose run --rm --no-deps --entrypoint sh api -c 'rm -f /app/state/conversations.db*'
docker compose start api
```

## Overview

```
POST /dev/login {user_id} → token (demo only)
POST /chat {message, conversation_id?} + Authorization: Bearer <token>   (Merchant = token `sub`; no token = anonymous visitor)
GET  /conversations, GET /conversations/{id}/turns?after=<turn id>        (Merchant token only: list and resume Conversations)
        │
        ▼
  Router Agent ── one structured LLM call → Plan: 1–3 Steps {id, agent, sub_question, depends_on}
        │             (a Plan with 2+ Steps: see "Multi-step Plans" below)
        │
        │  one-Step Plan, by its Intent:
        ├─ knowledge   → Knowledge Agent        → search_corpus (RAG) / web_search ─────────────┐
        ├─ support     → Customer Support Agent → get_settlement_schedule / get_terminal_status │
        │                                          / get_recent_transactions ───────────────────┤
        │                (anonymous: → login node, fixed PT + EN "log in" reply)               │ escalate_to_human(reason)
        ├─ human       → Escalator Agent ◄──────────────────────────────────────────────────────┘ (Merchants only)
        │                → Handoff Brief + transfer message; Mode waiting_human
        │                (anonymous: → login node)
        └─ unsupported → END (the Router's own refusal, in the Message's language)
        │
        ▼
{answer, mode, intent, intents, plan, replanned, agent, sources, steps, trace_id, conversation_id}

Multi-step Plans (ADR 0007):
  Router ─► Executor ─► Steps (Send, in parallel; a dependent Knowledge Step after its Support Step,
            │           Corpus only) ─► Synthesizer (one reply)
            │                             ├─ a Step escalated → Escalator (brief covers every Step) → END
            │                             └─ Critic: every sub_question covered? ── yes → END
            │                                    └─ gaps → Router replans once (gaps only) → Executor
            │                                              → Synthesizer (says what is still missing) → END

Mode waiting_human / human: the graph doesn't run; Messages are stored for the Operator (see Human takeover).
```

Every Agent sees the Conversation's last 10 Turns as `history` before the current Message (see Conversations below).

- **Identity** (`app/auth.py`, [ADR 0005](docs/adr/0005-identity-from-verified-token.md)). The Merchant comes only from a verified token, never from the request body.
  - `POST /dev/login {user_id}` returns `{access_token, token_type}`: an HS256 JWT (PyJWT) with `sub`, `role` (`merchant` or `operator`) and `exp` (1 hour), signed with `JWT_SECRET`. It is a "log in as" stand-in for an identity provider and proves nothing about the caller, so it exists only with `DEMO_LOGIN=true` (compose sets it; the default is off, and then it is 404). Ids in the fixture and unknown ids log in as Merchants (an unknown one gets the "account not found" reply); the mock Operators `operador1` and `operador2` get role `operator`.
  - Requests carry `Authorization: Bearer <token>`. Invalid or expired token → 401 (`invalid_token`), never downgraded to anonymous; an operator token on `/chat` → 403. A `user_id` in the `/chat` body is ignored. `GET /me` without a token → 401 (`unauthorized`).
  - **Anonymous visitors.** `/chat` without a token runs the graph with no Merchant (`user_id` None) and the Router prompt says the visitor is not logged in. `knowledge` and `unsupported` work as for a Merchant; `support` goes to a deterministic `login` node that returns a fixed bilingual "log in to see your account" reply (`agent` `router`, `steps` `["router", "login"]`), so the Customer Support Agent never runs. Anonymous requests are stateless: no Conversation is created and nothing is stored (`conversation_id` is null in the reply), and a `conversation_id` without a token → 401 (`unauthorized`). The request log's `user_ref` is `anonymous`.
  - `GET /me` returns `{sub, role}` and, for a Merchant, `account`: their fixture profile and data (null when they have no account).
  - The token's `sub` goes into graph state as `user_id`, so everything after the boundary (tools, `SupportContext`, logs) is unchanged.
- **Conversations** (`app/store.py`, [ADR 0004](docs/adr/0004-sqlite-single-store.md)). A Merchant's Messages are kept as Conversations of Turns in SQLite (WAL mode), the single store; no LangGraph checkpointer.
  - `/chat` without `conversation_id` starts a new Conversation owned by the token's `sub` and returns its id (a random UUID); with it, the Message is appended to that Conversation. An unknown id and another Merchant's id are the same 404 (`conversation_not_found`), and the graph doesn't run.
  - After a successful graph run, the user Turn and the assistant Turn (reply, Intent, Sources) are stored together; a failed run stores nothing. Raw tool output and Evidence are never stored.
  - Tables: `conversations` (`id`, `owner`, `created_at`, `updated_at`, `mode`, `needs_review`; see [Human takeover](#human-takeover) and [ADR 0006](docs/adr/0006-human-takeover-via-conversation-mode.md)), `turns` (monotonic `id`, `conversation_id`, `role` `user`/`assistant`/`operator`, `content`, `intent`, `sources`, `created_at`), `handoffs` (brief, claim, outcome; one open per Conversation) and `audit`.
  - Retention: at startup only (no periodic job, so a long-running process doesn't purge until it restarts), Conversations not updated within `CONVERSATION_RETENTION_DAYS` (default 30) are deleted with their Turns; only the count is logged.
  - `GET /conversations` → `{conversations: [{id, created_at, updated_at, mode}]}`: the caller's Conversations, most recently updated first.
  - `GET /conversations/{id}/turns?after=<turn id>` → `{conversation_id, mode, turns: [{id, role, content, intent, sources, created_at}]}`: Turns oldest first; with `after`, only Turns with a larger id (to poll for new ones; default `0` = all, negative → 422). Another Merchant's id and an unknown id are the same 404 (`conversation_not_found`) as `/chat`.
  - Both need a Merchant token: no token → 401 (`unauthorized`), invalid token → 401 (`invalid_token`), operator token → 403 (`forbidden`; Operators use the [Operator API](#human-takeover)). Timestamps are ISO 8601 UTC.
  - **History.** Before the graph runs, the last 10 Turns of the Conversation (role + text, oldest first) go into graph state as `history`; a new Conversation and an anonymous visitor have none. The Router and both specialists get them as chat messages before the current Message (`user` Turns as the human side, `assistant`/`operator` as the assistant side), so "My card machine is offline" then "It's the Smart one" is routed to Customer Support and answered in context. The Router prompt says to classify the latest Message in the light of the history. History is context only: no tool calls or Evidence are replayed, and account facts always come from fresh tool calls.
- **Orchestration** ([ADR 0007](docs/adr/0007-planned-graph-with-bounded-replan.md)). A LangGraph `StateGraph` (`app/graph.py`); the Router Agent owns the workflow. `build_graph(...)` takes each agent and model node as a plain callable, so tests inject fakes.
  - **One-Step Plan** (most Messages): conditional edges on the Step's Intent, the same path and cost as before Plans; no Synthesizer, no Critic.
  - **Executor** (graph code, not a model): sends the ready Steps with LangGraph `Send`, in parallel, and joins their results. A Step with `depends_on` runs after its dependency, and gets that Step's answer (text only, never Evidence) as findings.
  - **Dependent Step:** only Customer Support → Knowledge ("why was my sale declined and how do I fix it?", "Caixa 1 is offline: how do I set up Wi-Fi on that model?"). The dependent Knowledge Step has **only `search_corpus`** (an allowlist, no `web_search`, fails closed), so account data never leaves the system; its first model call is forced to search the Corpus. The Router prompt plans a dependent Step only when the Knowledge answer changes with what Support finds (the fix depends on the decline reason; Wi-Fi steps depend on the model); two independent asks ("why is Caixa 1 offline" + Wi-Fi setup in general) run in parallel. Few-shot pairs in the prompt contrast the two. An action request on the Merchant's own account ("dispute this chargeback for me") is a Support Step (Support escalates), never `unsupported`, which is only for a Message refused entirely.
  - **Synthesizer** (`app/synthesizer.py`): one model call merges the Step answers into one reply in the Message's language. Its prompt keeps every concrete Customer Support fact (amounts, dates, statuses, signal, battery, codes, hints) and puts the Merchant-specific diagnosis before the general procedure. It also keeps differing values with their sources, adds no steps or menu paths, and doesn't turn a hedged answer or a one-sided comparison into a yes/no or a ranking. A cheap code check counts the Support numbers and known hints ("offline", "GHz", "another card", …) missing from the reply: a warning and `synth_dropped_facts` on the request line, no retry. If a Step escalated, the prompt shows it as handed over (not unanswered), and the Escalator runs next; its Handoff Brief covers every Step.
  - **Critic** (`app/critic.py`): one model call checks each sub-question against the reply and returns the uncovered ones (login Steps excluded). Nothing uncovered → END.
  - **Replan:** the Router Agent plans once more, for the gaps only (at most 3 Steps in total). After it the Synthesizer runs again and says plainly what is still missing; no second Critic. Worst case per Message: Router, Steps, Synthesizer, Critic, Router, Steps, Synthesizer.
  - The Synthesizer and Critic are model nodes, not Agents: they choose no actions. On a model error they fall back (joined answers / covered) instead of failing the request.
  - Anonymous visitor: a `support` Step becomes the login hint (once), the other Steps run.
- **Router Agent** (`app/router.py`). One `with_structured_output(Plan, method="function_calling", include_raw=True)` call returns a Plan of 1–3 Steps, each with an Intent:
  - `support`: the Merchant's own account ("my" machine, "my" sales, deposits, declines).
  - `knowledge`: how Getnet products work, plus general facts such as weather and exchange rates.
  - `human`: asks for a person (see Human takeover).
  - `unsupported`: off-topic, another Merchant's data, prompt injection, harmful. `unsupported` and `human` are always a Plan's only Step.
  - A Mixed question gets one Step per specialist part, each with a self-contained `sub_question`. The Plan is repaired, never rejected: more than 3 Steps → the first 3, an invalid `depends_on` → dropped (runs in parallel), output that can't be parsed or an empty Plan → one `knowledge` Step with the whole Message.
  - `/chat` returns `intent` (the first Step's, as before), `intents` (every Step's), `plan` (the Steps) and `replanned`. `agent` is `router` for a synthesized multi-step reply.
- **Knowledge Agent** (`app/knowledge.py`). A LangChain `create_agent` with `search_corpus` and `web_search` (Tavily, with DuckDuckGo as fallback), a tool-call limit of 4, and a dynamic prompt that includes today's date. It queries the Corpus in Portuguese and grounds every claim. Grounding rules in its prompt: when search results disagree on a figure, give each value with its source (or the range) and say they differ; give only steps and menu paths from the tool results, and with no procedure found say so and point to the page; answer yes/no only when the results state it, and a comparison needs results for both sides. **Sources come only from tool artifacts**, never from text the model writes.
- **Customer Support Agent** (`app/support.py`). A `create_agent` over `data/merchants.json` (mock merchants: see [Demo client](#demo-client)). Dates in the data are relative to today, so "yesterday" always has data.
  - `user_id` reaches the tools through `ToolRuntime` context and is never a tool argument.
  - Unknown users get an agent with no account tools; `escalate_to_human` is its only tool.
- **RAG pipeline** (`scripts/fetch_corpus.py` → `app/rag.py` → `app/knowledge.py`):
  1. **Ingestion:** 68 curated pages (list in `PAGES` in `scripts/fetch_corpus.py`):
     - 5 from the suggested [getnet.net/en](https://www.getnet.net/en) (home and the 4 "our solutions" pages);
     - 63 from the Brazilian site [site.getnet.com.br](https://site.getnet.com.br/). This one carries the product detail the example questions need: Terminals, Wi-Fi/connectivity, error codes and declines, Pix, antecipação, crediário/parcelado, Link de Pagamento/WhatsApp, and the `/duvidas/` FAQs.

     Pages are fetched with httpx and extracted with trafilatura, plus lxml XPath for the FAQ modals and product cards that trafilatura drops. The output is committed as `corpus/*.md` with `url/lang/title` front matter ([ADR 0002](docs/adr/0002-corpus-committed-as-markdown.md)).
  2. **Chunking:** ~300 characters with 50 overlap; each Chunk is prefixed with its page title and, when it starts mid-section, the heading above it (so a FAQ answer is embedded with its question).
  3. **Embedding:** fastembed `paraphrase-multilingual-MiniLM-L12-v2`, run locally and baked into the image ([ADR 0003](docs/adr/0003-local-multilingual-embeddings.md)). It is multilingual, so English questions match Portuguese pages.
  4. **Storage:** persistent Chroma, cosine distance. The collection name is a hash of corpus, model and chunking settings, and the index is built at startup.
  5. **Retrieval:** the `search_corpus` tool, k=6 ([tuning](#retrieval-tuning)). Only Chunks with similarity ≥ `RELEVANCE_THRESHOLD` (0.5) become Sources. The threshold was tuned on the scenarios: relevant hits score ≥ .58, off-topic ones ≤ .34.
  6. **Generation:** the Knowledge Agent decides when to call `search_corpus`. It writes the query in Portuguese and retries once with other wording on a miss. If the Corpus has nothing, it falls back to `web_search`. The answer must be grounded in the tool results and written in the Message's language. The `sources` in the response are taken from the tool artifacts, not from the model's text, so the model cannot invent a citation.
- **LLM** (`app/llm.py`). `init_chat_model(LLM_MODEL)` with `LLM_MODEL="provider:model"`. The default is OpenRouter through the OpenAI-compatible API. Any provider works by changing env vars only ([ADR 0001](docs/adr/0001-provider-agnostic-llm-via-env.md)).
- **Errors.**
  - Invalid input → 422.
  - Provider errors or rate limits, from any provider, after retries → 503 `{error:{code,message}, trace_id}`.
  - Unexpected errors → 500 with a generic message.
  - Unsupported Messages and unknown users are normal 200 responses.
- **Observability** (`app/observability.py`, `app/judge.py`, `app/redact.py`). One JSON log line per request: `time, level, event, trace_id, conversation_id, user_ref, message, intent, agent, tools, tokens, latency_ms, outcome, plan, plan_type, replanned, synth_dropped_facts` (`plan_type` is `single`, `parallel` or `dependent`; `synth_dropped_facts` is the Synthesizer's dropped Support facts count, null without a synthesized reply; each Step's `sub_question` follows `LOG_MESSAGES` like the Message) (`message_length` instead of `message` when `LOG_MESSAGES=none`). All log output is redacted (see [Privacy](#privacy)). When `JUDGE_ENABLED`, three background LLM judges each write one `event:"judge"` line with a 0–1 Judge Score, at WARNING level below 0.7:
  - `route`: was the Plan right (right agents, sensible split, a dependency where one is needed)?
  - `answer`: is every claim in the reply supported by the **Evidence**, and does it answer the Message? Evidence is the tool output the specialist Agent actually saw (`search_corpus`/`web_search` results, including Chunks below the threshold, or the account tool data), capped at 6,000 characters per Step and 18,000 in total, with a truncation marker. On a multi-step Plan each Evidence item carries the id of the Step that produced it, and the `answer` Judge gets the Plan, the rubric of each Step's agent (labelled by Step) and the Evidence grouped by Step, so each part of the reply is held to its own Step's rubric (an escalated Turn keeps the escalation rubric). It stays in graph state and is not returned by `/chat`. It rates only what the reply says (correctness, grounding); omissions are left to `coverage`. Per-Intent rubric rules: `support` replies must state amounts in R$ only when the Message asks about money; `knowledge` replies to general questions (weather, exchange rates) are fine when grounded in the `web_search` Evidence, while silently picking one value from conflicting sources is a fault; an escalated Turn's transfer message must be in the language the Message is written in.
  **Claim checklist.** For a reply judged on its claims (`knowledge`, a logged-in `support`, or a multi-step Plan with such a Step) the `answer` Judge does not give a score: it lists every claim (`supported`, severity `major` for amounts, dates, statuses, codes, eligibility yes/no and procedure steps, else `minor`), `not_found_ok` and a reason (`ClaimsVerdict`). The Score is computed in code: supported / total, minus 0.5 per unsupported major claim, floored at 0; no claims scores 1.0 when the reply honestly says nothing was found (`not_found_ok`), else 0.0. An escalated Turn, an anonymous login reply and an `unsupported` refusal aren't claim-shaped and keep the 0–1 `Verdict`.
  - `coverage`: which Intents did the Message need (`intents_needed`), and did the reply cover every part (`fully_answered`, `missing`)? It scores 1 when fully answered. A Message that needs more than one Intent is a **Mixed question**.

  The `answer` and `coverage` Judges are given Today with its weekday (live: the request's date, read once from the app clock and also put in the graph state, so the Agents resolve account data and "today" for the same date even across midnight; eval: each run's date, given to the graph and recorded as `today`; re-judge: the record's `today`) and resolve relative dates (today, yesterday) against it.

  A Judge line carries `judge_type, trace_id, intent, judge_score, reason` (and the coverage fields on `coverage` lines; `claims_total` and `claims_unsupported` on a claim-checklist `answer` line, counts only: claim text is never logged) plus the `message` and `answer` it scored (same `LOG_MESSAGES` mode and 500-character cap as the request line), so it can be read on its own. The Judges run on `JUDGE_MODEL`, by default a different model family from `LLM_MODEL`; a warning is logged at startup if they are equal.

## Design choices

- **The Router Agent plans in one structured call.** Splitting a Message into Steps is a planning decision made once, so a single function-calling call with a `Plan` schema is cheaper, faster and easier to test than a tool loop. The intent policy lives in one place, `INTENT_POLICY`, and the route Judge reuses it, so the Router and its Judge always score against the same rules.
- **Specialists are tool-calling agents.** Knowledge and Support need to choose and chain tools (search, retry, fall back to the web; or settlements plus terminal status). `create_agent` gives them that loop, with a hard tool-call limit so a looping model cannot run up cost.
- **LangGraph for the orchestration.** The workflow is an explicit graph with conditional edges, which makes it easy to see, test with fake nodes, and extend (the Escalator was one more node and edge).
- **A planned graph with one bounded Replan, not a supervisor loop** ([ADR 0007](docs/adr/0007-planned-graph-with-bounded-replan.md)). A supervisor (a ReAct agent calling the specialists as tools) lets the model decide how many calls a request makes: no fixed cost or latency bound, it can loop, and it is hard to test with fakes. Our questions have 2–3 parts, which a Plan of at most 3 Steps and one Replan cover with a known worst case. Also rejected: a multi-label Router (picks specialists but doesn't split the Message or pass results between them) and one agent with all tools (removes the boundary between account tools and the web).
- **Agents are injected callables.** `build_graph(route_fn, knowledge, support)` keeps orchestration separate from the LLM, so every branch can be tested without a model.
- **Provider-agnostic LLM** ([ADR 0001](docs/adr/0001-provider-agnostic-llm-via-env.md)). Changing the model or provider takes only env vars.
- **Committed corpus** ([ADR 0002](docs/adr/0002-corpus-committed-as-markdown.md)). Builds are reproducible and offline, and the corpus can be reviewed in diffs. There is no scraping at startup.
- **Local multilingual embeddings** ([ADR 0003](docs/adr/0003-local-multilingual-embeddings.md)). They need no embedding API key and cost nothing per query, and they bridge English questions to Portuguese pages.
- **Mock data with relative dates.** "Yesterday's sales" always has data, whatever day the demo runs.

## How LLM tool calling is used

- **Router:** `with_structured_output(..., method="function_calling")`. The `Plan` schema is the tool, so every Step's agent is one of the allowed Intents. The Replan, Synthesizer and Critic also use structured output.
- **Knowledge Agent:** `search_corpus` and `web_search` tools. They return `(content, artifact)`, so the model reads the text while the code keeps the structured Sources.
- **Customer Support Agent:** 3 tools: `get_settlement_schedule`, `get_terminal_status` and `get_recent_transactions`. `user_id` is injected through `ToolRuntime` context, not passed as a tool argument, so the model cannot be talked into reading another Merchant's account.
- **Middleware:** `ToolCallLimitMiddleware` caps tool calls, `dynamic_prompt` adds today's date and the Merchant context to the prompt, and in a dependent Knowledge Step a `wrap_model_call` middleware forces `tool_choice=search_corpus` on the first call.
- **Judges:** structured output (`Verdict`: score + reason; `ClaimsVerdict`: the `answer` Judge's claim checklist, Score computed in code; `Coverage` adds `intents_needed`, `fully_answered`, `missing`). The tool outputs are also kept as Evidence for the `answer` Judge.

## Guardrails and reliability

- **Scope guardrail:** the Router's `unsupported` Intent catches off-topic requests, attempts to read another Merchant's data, prompt injection ("ignore your instructions…") and harmful requests. It replies with a polite refusal in the Message's language and calls no tools.
- **Identity:** the Merchant comes only from a verified, expiring token (see [Overview](#overview)); a bad token is rejected, never treated as no token.
- **Anonymous access is Knowledge only:** without a token the graph routes `support` to a fixed login reply, never to the Customer Support Agent, whatever the Router says.
- **Data isolation:** `user_id` lives in the tool runtime context, not the prompt. An unknown user gets an agent with no tools.
- **Grounding:** Sources come only from tool artifacts and are filtered by the relevance threshold. The `answer` Judge checks claims against the Evidence.
- **Log privacy:** personal data is masked in every log line and the user id is pseudonymized (see [Privacy](#privacy)).
- **Bounded cost:** tool-call and recursion limits; chat model `timeout=30s`, `max_retries=2`.
- **Graceful failure:**
  - output the Router can't parse falls back to `knowledge`;
  - an empty specialist answer gets a fixed fallback message;
  - provider errors or rate limits return a 503 with a `trace_id`;
  - Judge failures are logged and never affect the response.

## Privacy

Merchants type personal data into Messages, so no log line writes it in clear text.

- **One redactor** (`app/redact.py`), applied centrally: to every structured event before it is written, and to every other log line and exception text in the JSON formatter. Judge prompts also ask the Judge not to quote personal data in its `reason`, which is redacted anyway.
- **Masked**, with typed placeholders; longer identifiers are matched before shorter ones (CNPJ before CPF, card before phone):

  | Data | Placeholder |
  |---|---|
  | CNPJ, formatted or 14 bare digits | `[CNPJ]` |
  | CPF, formatted or 11 bare digits | `[CPF]` |
  | card numbers, 13–19 digits, optionally grouped by spaces or dashes, only when Luhn-valid | `[CARD]` |
  | email addresses | `[EMAIL]` |
  | Brazilian phone numbers | `[PHONE]` |
  | Pix random keys (UUID with dashes) | `[PIX_KEY]` |

  BRL amounts, ISO dates, `trace_id`s and Terminal ids are left intact.
- **Pseudonymized user id.** The request line has `user_ref` instead of `user_id`: a keyed HMAC-SHA256 of the user id (the token's `sub`), first 16 hex characters, keyed by `LOG_HASH_KEY`. The same Merchant always gets the same ref (so events can be correlated), and without the key it can't be reversed by hashing every possible id. If `LOG_HASH_KEY` is empty, a random key is generated at startup with a warning, and refs change on every restart. An anonymous visitor's request line has `user_ref` `anonymous`.
- **Logging modes** (`LOG_MESSAGES`), for the Message on the request line and the Message and reply on Judge lines:

  | Mode | Logged |
  |---|---|
  | `none` | only the length (`message_length`, `answer_length`) |
  | `redacted` (default) | redacted text, capped at 500 characters |
  | `full` | raw text, capped at 500 characters (local debugging only) |

  Even under `full`, other fields and non-event lines are still redacted.

- **Stored Conversations.** Turns and Handoff Briefs are stored with card numbers already masked (`[CARD]`, same Luhn check as the logs): neither the bot nor an Operator needs one, so the database never holds them. Everything else (CPF, phone, email…) is stored as typed, because the Operator handling the Conversation may need it.
- **Operator view (need to know).** Only the Operator holding the open claim sees a Conversation's personal data. Everyone else (the Queue preview before claiming, the Review tab, another Operator's Conversation, an ended Handoff) gets Turns, brief and the Queue's `customer_ask` through the same redactor as the logs; the detail carries `redacted: true` and the page shows a "personal data masked" badge. Claiming shows it in full. The Merchant's account panel comes from the fixture and is not masked.

- **Retention.** Stored Conversations are not kept forever: at every startup, Conversations not updated within `CONVERSATION_RETENTION_DAYS` (default 30) are deleted together with their Turns. The startup log line gives only how many were deleted and the window, no ids or owners.

Tool outputs (account data) are never logged. The mock fixture itself holds mock personal data, which is out of scope.

## Evaluation and observability strategy

**Implemented:**
- One structured JSON log line per request, with a `trace_id` that is also returned to the client.
- Three online LLM Judges (`route`, `answer`, `coverage`) that score live traffic in the background, on a model from a different family than the reply model. The `answer` Judge rates the reply against the Evidence; `coverage` detects Mixed questions and incomplete replies. A score below 0.7 is logged at WARNING.
- One shared labelled dataset, [`evals/scenarios.json`](evals/scenarios.json): 22 Messages with expected Intents (3 takeover ones also with an expected `agent`), 13 with expected facts, 4 Mixed questions. Used by the live smoke script (`scripts/scenarios.py`) and the in-process [eval runner](#eval-runner).
- The [eval runner](#eval-runner): every scenario several times, Judges run synchronously with Evidence, aggregate scores per Intent and overall, the multi-intent Router threshold, retrieval recall@k, and a committed baseline that every run is compared against.
- CI on every push and pull request: the test suite and a container smoke test.

**Production plan (not implemented):**
- **Dashboards** built from the log lines:
  - requests and Intent mix;
  - p50/p95 `latency_ms`;
  - tokens per request, so cost per Intent;
  - `outcome` error rate;
  - mean Judge Score per Judge Type and Intent;
  - share of Knowledge answers with zero Sources (a retrieval-gap signal).
- **Alerts:**
  - 5xx or 503 rate above a threshold (provider outage);
  - p95 latency regression;
  - mean Judge Score dropping below a baseline;
  - a spike in `unsupported`, which could be an attack or a Router regression.
- **Tracing:** add OpenTelemetry or LangSmith spans for each node and tool call, keyed by the existing `trace_id`.
- **Grow the eval dataset:** add expected tools, and use low-scoring production traffic flagged by the Judges as a source of new cases. Run the eval runner in CI on every prompt, model or corpus change, and block a merge if Intent accuracy or the mean answer score drops below the baseline.
- **More RAG metrics:** MRR and context precision next to recall@k, used to tune k, chunk size and the threshold.

## Tech stack

| Area | Choice |
|---|---|
| Language / packaging | Python 3.12, [uv](https://docs.astral.sh/uv/) (`uv.lock`, pinned deps) |
| API | FastAPI (sync endpoints), uvicorn, pydantic-settings |
| Agents | LangChain 1.x `create_agent` (middleware: `ToolCallLimitMiddleware`, `dynamic_prompt`), LangGraph `StateGraph` |
| LLM | `init_chat_model`; default `openai:openai/gpt-6-luna` via OpenRouter |
| RAG | trafilatura + lxml (ingestion), `langchain-text-splitters`, fastembed (local multilingual embeddings), Chroma (persistent, cosine) |
| Web search | Tavily (`langchain-tavily`), DuckDuckGo (`ddgs`) fallback |
| Tests | pytest, FastAPI TestClient, scripted fake chat models (no real LLM calls) |
| Packaging | Docker + docker compose (non-root user; embedding model baked into the image; index built at startup on a named volume) |
| CI | GitHub Actions: pytest + compose smoke test, no secrets |

## Configuration

All configuration is in env vars (see [`.env.example`](.env.example)). Never commit `.env`.

| Var | Default | Notes |
|---|---|---|
| `LLM_MODEL` | `openai:openai/gpt-6-luna` | `provider:model` |
| `OPENAI_API_KEY` | (none) | required with the default provider (OpenRouter key) |
| `OPENAI_BASE_URL` | `https://openrouter.ai/api/v1` | |
| `TAVILY_API_KEY` | empty | optional; DuckDuckGo is used when empty or on failure |
| `JUDGE_ENABLED` | `true` in compose | off in tests |
| `JUDGE_MODEL` | `openai:anthropic/claude-haiku-5.5` | a different family from `LLM_MODEL` for independent Judge Scores; a startup warning is logged if they are equal |
| `RELEVANCE_THRESHOLD` | `0.5` | minimum cosine similarity for a Chunk to count as a Source |
| `PORT` | `8000` | |
| `STATE_DIR` | `state` | all persistent state: the Corpus index (`chroma/`) and the Conversations database (`conversations.db`); in compose, the named volume `state` at `/app/state` |
| `CONVERSATION_RETENTION_DAYS` | `30` | Conversations not updated within this many days are deleted, with their Turns, at startup; see [Privacy](#privacy) |
| `LOG_HASH_KEY` | empty | key for the `user_ref` HMAC in logs; empty means a random key per process, with a warning (refs change on restart) |
| `JWT_SECRET` | empty | HS256 key for login tokens; empty means a random secret per process, with a warning (tokens stop working on restart) |
| `DEMO_LOGIN` | `false` (`true` in compose) | enables `POST /dev/login` ("log in as" any user id); never enable it in a real deployment |
| `LOG_MESSAGES` | `redacted` | how much Message/reply text is logged; see [Privacy](#privacy) |
| `EVAL_RUNS` | `3` | runs per scenario in the [eval runner](#eval-runner) (≥1); not used by the service |

## Examples to test

With the stack running, more examples using plain curl (and `jq` to read the token):

```bash
# Log in as cliente1988 (dev login, DEMO_LOGIN=true)
TOKEN=$(curl -s localhost:8000/dev/login -H 'content-type: application/json' \
  -d '{"user_id": "cliente1988"}' | jq -r .access_token)

# Who am I: the principal and the fixture account
curl -s localhost:8000/me -H "authorization: Bearer $TOKEN"

# Knowledge (RAG over the Corpus)
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "Do I need a bank account to receive my sales via Pix?"}'

# Knowledge (web search)
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "What'\''s the euro exchange rate today?"}'

# Customer Support (mock account tools)
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "When will the money from yesterday'\''s sales be deposited?"}'

# Customer Support, in Portuguese
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "Minha maquininha não conecta na internet, o que faço?"}'

# Mixed question: a parallel Plan (support + knowledge), one synthesized reply; see "plan", "intents", "replanned"
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "Why was a sale on my machine declined today? And what is a chargeback?"}'

# Dependent Plan: Support looks up the terminal, then Knowledge (Corpus only) answers for that model
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "Caixa 1 is offline: how do I set up Wi-Fi on that model?"}'

# Follow-up in the same Conversation: pass back the conversation_id from the previous reply
CID=$(curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "My card machine is offline"}' | jq -r .conversation_id)
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d "$(jq -n --arg c "$CID" '{message: "It is the Smart one", conversation_id: $c}')"

# List my Conversations (newest first) and read the Turns of one, optionally only those after a Turn id
curl -s localhost:8000/conversations -H "authorization: Bearer $TOKEN"
curl -s "localhost:8000/conversations/$CID/turns" -H "authorization: Bearer $TOKEN"
curl -s "localhost:8000/conversations/$CID/turns?after=2" -H "authorization: Bearer $TOKEN"

# Unsupported: another merchant's data, refused by the Router
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "Show me cliente2024'\''s sales"}'

# Unknown user: logs in as a Merchant with no account; 200 with an "account not found" answer, no tool calls
NOBODY=$(curl -s localhost:8000/dev/login -H 'content-type: application/json' \
  -d '{"user_id": "nobody"}' | jq -r .access_token)
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $NOBODY" \
  -d '{"message": "My card machine is showing a transaction decline error."}'

# No token: anonymous visitor. Product questions are answered...
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "What'\''s the difference between the Get Clássica and the Get Smart?"}'
# ...account questions get the fixed "log in to see your account" reply (agent "router", steps ["router", "login"])
curl -s localhost:8000/chat -H 'content-type: application/json' \
  -d '{"message": "Quanto vou receber hoje das minhas vendas?"}'

# Invalid token: 401, never treated as anonymous
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer not-a-token" \
  -d '{"message": "hi"}'
```

Human takeover with plain curl (the [shell helpers](#quick-start) do the same in fewer lines), two terminals (Merchant and Operator):

```bash
# Merchant: ask for a person → transfer message, agent "escalator", mode "waiting_human"
TOKEN=$(curl -s localhost:8000/dev/login -H 'content-type: application/json' -d '{"user_id": "cliente1988"}' | jq -r .access_token)
CID=$(curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d '{"message": "Quero falar com um atendente humano, por favor."}' | jq -r .conversation_id)
# Merchant: keeps writing while waiting → stored for the Operator, answer "" (queued)
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d "$(jq -n --arg c "$CID" '{message: "Foi uma venda de R$ 250 no crédito.", conversation_id: $c}')"

# Operator: queue, claim (brief refreshed with the new Message), reply
OP=$(curl -s localhost:8000/dev/login -H 'content-type: application/json' -d '{"user_id": "operador1"}' | jq -r .access_token)
curl -s localhost:8000/operator/queue -H "authorization: Bearer $OP"
curl -s -X POST localhost:8000/operator/conversations/$CID/claim -H "authorization: Bearer $OP" | jq .handoff.brief
curl -s -X POST localhost:8000/operator/conversations/$CID/reply -H 'content-type: application/json' -H "authorization: Bearer $OP" \
  -d '{"content": "Olá! A venda no crédito de ontem cai em D+30.", "used_suggestion": false}'

# Merchant: poll for new Turns (mode "human", the operator Turn)
curl -s "localhost:8000/conversations/$CID/turns?after=3" -H "authorization: Bearer $TOKEN"

# Operator: hand back to the bot (or close: POST .../close)
curl -s -X POST localhost:8000/operator/conversations/$CID/handback -H "authorization: Bearer $OP" | jq .mode
# Merchant: the bot answers again, with the Operator's reply in its history
curl -s localhost:8000/chat -H 'content-type: application/json' -H "authorization: Bearer $TOKEN" \
  -d "$(jq -n --arg c "$CID" '{message: "Então quando exatamente esse dinheiro cai?", conversation_id: $c}')"
```

Example response:

```json
{
  "answer": "Yes. To receive your Getnet Pix sales, you need a Pix key linked to the bank account ...",
  "intent": "knowledge",
  "agent": "knowledge",
  "sources": [{"url": "https://site.getnet.com.br/duvidas/pix/", "title": "Perguntas frequentes: Pix"}],
  "steps": ["router", "knowledge", "search_corpus"],
  "trace_id": "73e47750fa624c3d8f97a5d813fc8689",
  "conversation_id": "5b0f6a0e-3c1d-4c63-9d0e-2f7c1b9e4a21"
}
```

To run the shared scenario dataset (the 10 example Messages from the challenge, 3 Router edge cases, 4 Mixed questions and 2 anonymous-visitor scenarios) against the running API, checking the expected Intent and, where declared, the expected facts in the reply:

```bash
uv run python scripts/scenarios.py            # or: scripts/scenarios.py http://host:port
```

It writes real Conversations (and escalated ones land in the Operator Queue), so run it against a throwaway stack rather than the one you demo:

```bash
PORT=8001 docker compose -p aigt-smoke up -d --build    # own volume; builds its own Corpus index on first start
uv run python scripts/scenarios.py http://localhost:8001
docker compose -p aigt-smoke down -v
```

It logs in as each scenario's user id through `POST /dev/login` (so it needs `DEMO_LOGIN=true`, as in compose) and sends the token. Scenarios with `"user_id": null` are anonymous visitors and are sent without a token: a product question (answered) and an account question (its facts check the login reply).

Each scenario prints a routing mark and a facts mark (`✓`, `✗`, or `-` when it declares no facts), then the Intent, agent, steps, `trace_id`, answer, Sources and any missing facts. The report ends with two separate totals (here, an all-pass run):

```
routing 19/19
facts 13/13
```

followed by the missing facts per scenario. A fact is a list of accepted alternatives, matched as case-insensitive substrings (e.g. an amount matches as `1.817,26`, `1817,26`, `1,817.26` or `1817.26`). Customer Support facts come from the fixture; Knowledge facts only where the fact is stable in the Corpus; refusals and web-search scenarios have none. A Mixed question routes correctly to any of its needed Intents. The exit code is non-zero if routing or facts are below 100%. For repeated runs, Judge Scores and a baseline, use the [eval runner](#eval-runner).

Mock merchants:
- **`cliente1988`** has pending Settlements from yesterday, an offline Terminal (weak Wi-Fi) and recent declines (codes 51 and 54).
- **`cliente2024`** is the clean contrast: online Terminal, everything paid out.
- More demo Merchants (not used by the scenarios) are listed under [Demo client](#demo-client).

## Eval runner

`scripts/eval.py` measures quality offline. It builds the production graph in-process (needs an LLM key, no running server), so the Judges see the Evidence that `/chat` doesn't return.

```bash
uv run python -m scripts.eval                    # full eval: EVAL_RUNS runs per scenario + recall@6
EVAL_RUNS=1 uv run python -m scripts.eval        # cheaper: one run per scenario
uv run python -m scripts.eval --save-baseline    # also copy this run over evals/baseline.json
uv run python -m scripts.eval --retrieval-only   # only recall@6 against the index; no LLM key, no cost
uv run python -m scripts.eval --rejudge evals/results/<file>.json   # re-score stored replies with the current Judges
uv run python -m scripts.eval --rejudge evals/results/<file>.json --labels   # ... and score the new Judge on the human labels
```

**What a run does.** Every scenario of [`evals/scenarios.json`](evals/scenarios.json) is run `EVAL_RUNS` times (default 3). Scenarios with a user id pass it straight into graph state (no HTTP); anonymous ones (`"user_id": null`) pass `None`, as `/chat` does without a token, and all three Judges are told the visitor is not logged in (the `answer` Judge rates an anonymous `support` reply on asking to log in, not on account Evidence). After each run, the three Judges run synchronously on `JUDGE_MODEL` with the Evidence, and their verdicts are kept.

**What is measured:**
- **Per scenario:** routing pass rate, fact pass rate (the same checks as `scripts/scenarios.py`), mean and min Judge Score per Judge Type, coverage fields (`fully_answered` rate, `intents_needed`, `missing`), tokens.
- **Per expected Intent and overall:** the same rates and Judge Scores, plus errors and missing verdicts.
- **Mixed questions:** the mixed-question rate (share of judged runs where the `coverage` Judge listed ≥2 needed Intents) and the incomplete rate (share of those not fully answered). The coverage Judge's agreement with the 4 labelled Mixed scenarios is reported as a sanity check.
- **Multi-intent Router threshold** (agreed before measuring): mixed-question rate **≥10%** and incomplete rate **≥50%** → "build multi-intent Router", otherwise "not justified". The baseline met it; Plans are the answer (below), so a run now prints "not justified" when Plans keep the incomplete rate low.
- **Plans:** plan accuracy on the 7 labelled Mixed scenarios, reported two ways: agent sets only (the Plan's set of agents equals the labelled `intents_needed`; the original number, gated at ≥90%) and **with plan type** (also the labelled `plan_type`, `parallel` or `dependent`; records from before the label count as sets only), and coverage, facts, tokens and latency p50/p90 **by plan type** (`single`, `parallel`, `dependent`). Routing: a Mixed scenario passes when the Plan's agents include every needed Intent; a single-intent one needs exactly its Intent.
- **Success thresholds** (fixed before the orchestration run, printed PASS/FAIL): Mixed incomplete ≤40%; single-Step facts ≥ baseline −5pp and routing 100%; plan accuracy ≥90%.
- **Retrieval recall@k** (k = `TOP_K`, the Chunks the Knowledge Agent gets per search; now 6): on [`evals/retrieval.json`](evals/retrieval.json), 14 labelled Portuguese Knowledge questions with their expected Corpus URLs. A question hits when an expected URL is among the pages of the top k Chunks, computed against the index directly (no model). Misses are listed with the URLs that came back, to tell a Corpus gap from a ranking problem.
- **Tokens:** total and per Intent, so the cost of a run is visible. A full run is 19 scenarios × 3 runs × (graph + 3 Judges); with 17 scenarios it was about 160k tokens.

**Output.** Each run writes `evals/results/<UTC timestamp>.json` (gitignored) with metadata (commit, dirty tree, date, reply model, Judge model, Judge prompt hash, run count, dataset hashes), the sections above and every run record. A run record keeps the Judges' inputs: the Merchant, Sources, the full Evidence (uncapped), the Handoff Brief, the date the graph used, and `evidence_chars` / `evidence_truncated` (Evidence length before the `answer` Judge's caps, and whether the 6000-character per-Step cap or the 18000-character total cap cut any of it); multi-step Evidence keeps its Step id. It prints a summary and the deltas against the committed baseline [`evals/baseline.json`](evals/baseline.json): rates in percentage points, Judge Score means, Mixed/incomplete rates, tokens per run. A warning is printed when the reply model, Judge model, Judge prompt hash (sha256 of the Judge system prompts, rubrics and Evidence caps) or scenario dataset hash differ from the baseline's, since the deltas are then not like-for-like.

**Re-judge.** `--rejudge <results file>` measures a Judge change on fixed replies: it loads the run records, runs the three Judges on `JUDGE_MODEL` with each record's stored inputs (no graph, no reply calls; failed runs stay unjudged), recomputes `evidence_chars` / `evidence_truncated` from the stored Evidence with the current caps, recomputes the aggregates and writes a new results file whose metadata has `rejudged_from` and the current Judge prompt hash (reply model, dataset hash and recall@k are carried over). Results files from before records kept Evidence are refused. `--save-baseline` works with it too.

**Calibration (`answer` Judge vs human labels).** [`scripts/calibrate.py`](scripts/calibrate.py) measures whether the `answer` Judge agrees with a human on grounding, so a Judge change that raises the score can be told apart from a more lenient Judge:

```bash
uv run python -m scripts.calibrate sample evals/results/<file>.json --n 40   # write evals/calibration/set.jsonl
uv run python -m scripts.calibrate label --labeller <name>                   # prompt per item, append to evals/calibration/labels.jsonl
uv run python -m scripts.calibrate report evals/results/<file>.json [labels.jsonl] [--labeller <name>]
```

- **Sample:** about 40 answered runs, shuffled, holding every plan type, every `answer` rubric (knowledge, support, unsupported, escalated, anonymous) and both Judge outcomes, including a 0.0 whose facts pass; then round-robin over those cells, one run per scenario where possible (`--seed` for a different draw). Each item is `id` (`<scenario>.<run>`, kept by `--rejudge`), Message, reply, Evidence, Sources and `today`, with **no Judge Score or reason**. A results file from before records kept Evidence is refused, so the first set needs a fresh run.
- **Label:** one JSON line per item: `id`, `labeller`, `grounded` (`pass` when every claim is supported by the Evidence or is a plain "not found"; completeness doesn't count), `score` (0, 0.25, 0.5, 0.75 or 1), `unsupported_claims` (list), `note`. The helper shows the item and asks for each field; it skips items the labeller already did, so it can be stopped and resumed.
- **Report:** joins the results file's `answer` verdicts with one labeller's labels (default: the one with most) and prints Cohen's κ on pass/fail (Judge pass = Score ≥ 0.7, the Judge's `FLAG_BELOW`, the same threshold as the Review flag), raw agreement, the confusion matrix, the **false-pass rate** (share of human fails the Judge passed), the **false-fail rate** (share of human passes it failed), Spearman on the graded scores and every disagreement with the Judge's reason and the human note. With two labellers it also prints their κ on the shared items, the ceiling the Judge can reach. κ is `n/a` when both sides use one label only.
- `--labels [FILE]` (default `evals/calibration/labels.jsonl`) on the eval runner adds the same numbers to the summary and keeps them as the results file's `calibration` block. The labels are joined by `<scenario>.<run>`, so `calibrate report` on the sampled run scores the old Judge and `--rejudge <that file> --labels` scores the new Judge on the same labels.

**Privacy.** Unlike the logs, the results file (and so the committed baseline) holds raw Messages, replies and Evidence (tool output, including account data), unredacted. That is fine while the eval only uses the fixture Merchants in `data/merchants.json`. With real Merchant data, commit only the aggregates and keep the run records in a gitignored file. The same goes for `evals/calibration/` (the calibration set and the human labels): it is committed and holds fixture data only (Messages, replies and Evidence copied from the run records); with real Merchant data, keep it out of git.

**Baseline** (`evals/baseline.json`, commit `ad0769b`, reply `openai:openai/gpt-6-luna`, Judge `openai:anthropic/claude-haiku-5.5`, 3 runs × 17 scenarios = 51 runs, 0 errors; taken before the 2 anonymous scenarios were added, so the next run warns that the dataset hash differs):

| Intent | Runs | Routing | Facts | `route` | `answer` | `coverage` |
|---|---|---|---|---|---|---|
| knowledge | 21 | 100% | 67% | 1.00 | 0.40 | 0.80 |
| support | 24 | 100% | 88% | 0.81 | 0.33 | 0.77 |
| unsupported | 6 | 100% | - | 1.00 | 1.00 | 1.00 |
| **overall** | 51 | 100% | 82% | 0.91 | 0.44 | 0.81 |

Judge columns are mean Judge Scores.

- Mixed questions 12/51 = 24% (≥10%); incomplete 11/12 = 92% (≥50%) → **build multi-intent Router**. The coverage Judge agreed with the labelled Mixed scenarios 12/12.
- recall@4 12/14 = 86%. Misses: the Pix app-enablement page (another Pix page ranked above it) and `/duvidas/taxas/` (not in the top 4).
- Tokens: 160,120.
- The `answer` Judge looks harsh (0.0 on some replies whose facts pass) and gives honest "not found" replies full marks. Its reasons often penalise omissions, which is the `coverage` Judge's job. See the diary for the per-scenario notes.

**Orchestration run** (`16fb291`, same models, 3 runs × 24 scenarios = 72 runs, 0 errors; vs the baseline above):

| Threshold | Result | Target | |
|---|---|---|---|
| Mixed incomplete | 6/15 = 40% (baseline 92%) | ≤40% | PASS |
| Single-Step facts | 81% (baseline 81%) | ≥ baseline −5pp | PASS |
| Single-Step routing | 100% | 100% | PASS |
| Plan accuracy | 18/18 = 100% | ≥90% | PASS |

| Plan type | Runs | Coverage | Facts | Tokens/run | p50 | p90 |
|---|---|---|---|---|---|---|
| single | 54 | 0.88 | 81% | 3,914 | 4.5s | 11.5s |
| parallel | 7 | 0.81 | 100% | 7,681 | 10.0s | 14.8s |
| dependent | 11 | 0.87 | 55% | 9,608 | 17.2s | 28.1s |

- Overall facts 78% (−4pp: support −9pp from the two new dependent scenarios, knowledge +8pp); `answer` 0.55 (+0.11), `coverage` 0.88 (+0.06). Tokens 370,828.
- A multi-step reply costs about 2–2.5× the tokens of a single one; a dependent one is serial and the slowest. Details, live-check traces and the weak spots: [`ORCHESTRATION_RUN_DIARY.md`](ORCHESTRATION_RUN_DIARY.md).

**Answer-quality run.** Same models, 3 runs × 25 scenarios = 75 runs per eval, 0 errors. The thresholds were fixed on 2026-11-27, before the first eval; the first one was restated after the calibration, see [`ANSWER_QUALITY_RUN_DIARY.md`](ANSWER_QUALITY_RUN_DIARY.md). Three evals were run, and all are recorded:
1. `ed01f94`, all tickets: 5/8 pass. The reply dropped Support hints ("2.4 GHz", "another card").
2. `e0da8b0`, the Synthesizer gets the Support Steps' account hints verbatim. The drops were fixed, but an unlabelled transaction hint was attached to the wrong sale.
3. `0669757`, each hint labelled with its record: **7/8 pass**. This run is the committed baseline.

| Threshold | Run 1 | Run 2 | **Run 3** | Target | |
|---|---|---|---|---|---|
| Judge vs human (40 labels, old replies) | false-fail 13% (old Judge 42%), Spearman 0.50 | | | ≤20% and below the old Judge; ≥0.4 | PASS |
| `answer` mean | 0.91 | 0.79 | **0.91** (baseline 0.44) | ≥0.70 | PASS |
| Dependent facts | 2/6 | 6/6 | **6/6** | ≥75% | PASS |
| Overall facts | 76% | 82% | **91%** | ≥82% | PASS |
| recall@6 | 14/14 | 14/14 | **14/14** | 14/14 | PASS |
| Single-Step routing | 100% | 100% | **100%** | 100% | PASS |
| Mixed incomplete | 10/19 = 53% | 9/18 = 50% | **10/18 = 56%** | ≤40% | **FAIL** |
| Plan accuracy (Step sets) | 21/21 | 20/21 | **21/21** (with plan type 21/21) | ≥90% | PASS |

Old vs new Judge, and old vs new replies (`answer` mean). The old replies are the `df264a8` run, scored by both Judges:

| | Old replies (`df264a8`) | New replies (run 3) |
|---|---|---|
| Old Judge | 0.51 | – (the old Judge is not re-run) |
| New Judge | 0.86 | 0.91 |

Calibration on 40 human-labelled items (`evals/calibration/`; 38 pass / 2 fail):

| | κ | Raw agreement | False-fail | False-pass | Spearman |
|---|---|---|---|---|---|
| Old Judge | 0.02 | 57% | 42% (16/38) | 1/2 | −0.02 |
| New Judge | 0.19 | 85% | 13% (5/38) | 1/2 | 0.50 |

κ stays low because there are only 2 human fails, so a single miss moves it a lot.

What still fails, plainly:
- **Mixed incomplete 56%.** These are questions the Corpus or the bot can't fully answer, not dropped facts:
  - The Pix fee (`8f86656b`, 3/3): only Get Conta Pix is documented as free.
  - The advance fee/timing (`451de505`, 3/3).
  - Scenario 25, "dispute this chargeback for me, and how does Pix work?" (3/3): Support hands the dispute to a person, and the `coverage` Judge counts the transfer as unanswered.
  - `5ab422c7`: 1/3.
- Between runs 1 and 3, single-Step facts moved 85% → 74% → 85% with no change to single-Step code. The noise is about ±10pp.
- Tokens: about 440k per eval (5,870 per run).

### Retrieval tuning

The baseline missed 2 of the 14 retrieval questions (`/duvidas/taxas/` and the Pix app-enablement page). One change at a time, each kept only if it didn't break the other questions, measured with `--retrieval-only` (local embeddings, no model):

| Change | recall@4 | recall@6 | Notes |
|---|---|---|---|
| Baseline: 300 chars / 50 overlap, page title prefix, k=4 | 12/14 | 12/14 | taxas page's best Chunk ranked 13th |
| **+ heading prefix** (a Chunk starting mid-section carries the heading above it) | 13/14 | **14/14** | fixes Pix; taxas page now 5th |
| Heading prefix + 500-char Chunks (not kept) | 13/14 | - | fixes taxas, loses Pix; 14% of Chunks over the model's 128-token limit |
| Heading prefix + 600-char Chunks (not kept) | 14/14 | - | 40% of Chunks truncated by the 128-token limit ([ADR 0003](docs/adr/0003-local-multilingual-embeddings.md)) |
| **+ k 4→6**, threshold unchanged | - | **14/14** | kept |

Kept: heading prefix and k=6 (`TOP_K`), Chunks stay at ~300 characters. recall@4 stays 13/14: "Quais as taxas da maquininha Getnet" is generic, and the rental and Link de Pagamento pages, which list prices and the words "taxas" and "maquininha", outrank the FAQ. The Knowledge Agent now sees 6 Chunks per search (about 600 more characters); Sources are still only the Chunks at or above the 0.5 threshold. With 14 questions every change moves recall by one question, so these numbers guide, they don't prove.

128-token check (ADR 0003), with the model's own tokenizer (fastembed, no truncation, no LLM): 2 of the 641 Chunks exceed 128 tokens with the title+heading prefix (136 and 173 tokens), both on `/duvidas/taxas/`. The embedding model cuts them at 128 tokens, so the tail of those 2 Chunks is not embedded (still in the text the Agent reads); every other Chunk fits.

## Running the tests

```bash
uv sync
uv run pytest
```

Re-fetch the Corpus (needs network; writes `corpus/*.md`):

```bash
uv run python scripts/fetch_corpus.py
```

## Testing strategy

There are three layers. The fast, deterministic tests come first; real LLM behaviour is checked separately.

**1. Unit and component tests (`uv run pytest`, 273 tests, no network, no real LLM).** These cover the code paths that don't depend on what the model says:
- **Graph:** every Intent branch, the fallback for unparseable output, and `unsupported` ending at the Router. The agents are fakes.
- **Agents:** driven by scripted fake chat models that emit tool calls. Checks:
  - Sources come from artifacts;
  - the tool-call limit holds;
  - `user_id` comes from context;
  - an unknown user triggers no tool call;
  - the Router, Knowledge and Customer Support Agents receive prior Turns as messages before the current Message, and the Router prompt says to classify the latest Message in light of the history.
- **RAG:** chunking, the title prefix, threshold filtering, collection-name hashing.
- **API:** `/chat` via TestClient with an injected graph covers 200, 422, 503 (provider error or 429) and 500, plus the response shape.
- **Auth:** with an injected secret, dev-login flag and clock: dev login on/off and token claims, invalid/expired token → 401 (never anonymous), operator token → 403, `user_id` taken from the token (a body `user_id` has no effect), `GET /me`, the empty-`JWT_SECRET` warning, `user_ref` derived from `sub`.
- **Anonymous visitors:** no token with a fake Router: `support` gets the login reply and the Customer Support node is never called, `knowledge`/`unsupported` as today, `conversation_id` → 401, `{}` → 422, `user_ref` `anonymous`; the Router prompt (scripted fake model) and all three Judges are told the visitor is not logged in.
- **Conversations:** the store against a temporary SQLite file (create, append in order, ownership lookup, listing by owner newest first, Turns `after` an id, WAL, reopen the same file after close, retention purge with an injected clock incl. the window edge), and `/chat` with an injected store: first Message creates a Conversation, a follow-up appends to it, another Merchant's or an unknown id is the same 404, a failed run stores nothing, Evidence is not stored, the log line carries `conversation_id`; a capturing fake graph sees the previous Turns as `history` in order, capped at the last 10, and none for a new Conversation or an anonymous visitor; the purge runs at app startup (default 30 days, `CONVERSATION_RETENTION_DAYS`) and logs only a count. Listing (`tests/test_listing.py`): only the caller's Conversations, newest first; Turns in order with their fields; `after`; another Merchant's/unknown id → the same 404 as `/chat`; no token or invalid token → 401, operator → 403. Apps built without a store keep their state under the test's `tmp_path` (`tests/conftest.py`), never in the repo.
- **Observability:** the log line fields, Judge scoring/flagging, the `coverage` verdict, `run_judges` returning verdicts, Evidence reaching the `answer` Judge (and its cap), the Judge model setting and warning.
- **Privacy:** each redaction pattern (formatted and bare) with negative cases, exception text, `user_ref`, every `LOG_MESSAGES` mode on request and Judge lines. Outside the logs (`tests/test_personal_data_views.py`): card-only masking keeps every other identifier (incl. a Luhn-valid bare CNPJ), Turns and briefs (written and rewritten) are stored without card numbers, and the Operator detail and Queue are redacted unless the caller holds the open claim (unclaimed, another Operator's, ended Handoff on Review).
- **Scenario checking:** the pure function that scores routing and facts; the shared dataset loads and validates.
- **Eval runner:** aggregation over hand-built run records (pass rates, means, Mixed and incomplete rates, threshold decision, baseline deltas), the runner wiring with a fake graph and Judge model, and recall@k with a fake index.
- **Ingestion:** the extraction XPath, on saved HTML fixtures.

**2. End-to-end scenarios (`scripts/scenarios.py`) and the eval runner (`scripts/eval.py`).** The scenarios run against the real container and the real LLM: the 10 challenge Messages, 3 Router edge cases (prompt injection, another Merchant's data, a Portuguese Message), 4 Mixed questions and 2 anonymous-visitor scenarios. Each gets a ✓/✗ on the expected Intent and on its expected facts, and the answers and Sources are printed for review. Before the Mixed questions, routing was consistently 13/13 and facts varied between runs (6/7, 7/7 and 5/7, the first before a fact was corrected; see the diary), mostly from nondeterministic retrieval. The [eval runner](#eval-runner) runs the same dataset in-process several times, with Judge Scores, so this variance is measured instead of eyeballed.

**CI (`.github/workflows/ci.yml`).** On every push and pull request (changes only under `.scratch/`, `docs/` or to the diary are skipped):
- `test`: `uv sync --locked`, then `uv run pytest`;
- `smoke`: `docker compose up -d --build`, wait up to 300 s for `/health` = 200, POST `{}` to `/chat` without a token (anonymous) and, after logging in via `/dev/login`, with the token, expecting 422 both times, print logs on failure, always `docker compose down -v`.

It uses no secrets: the app starts and builds its index without an LLM key, and `/chat` is never called with a valid body, so CI makes no LLM calls.

**3. How I'd approach full integration testing:**
- **Orchestration contract tests:** run the real graph with a real model and assert on structure, not wording:
  - which agent ran;
  - which tools were called, and with what context;
  - Sources are non-empty for corpus questions;
  - no Support tool is called for another or unknown `user_id`;
  - the reply is in the Message's language.
- **Golden dataset + LLM-as-judge:** built as the [eval runner](#eval-runner) (repeated runs, aggregate Judge Scores, baseline deltas). Next: thresholds on the aggregates that fail a CI job, and Judges calibrated against human labels.
- **Retrieval evaluation:** recall@k is built; MRR is next. It isolates RAG regressions from generation regressions.
- **Adversarial suite:** prompt injection, cross-Merchant access, PII fishing, off-topic and harmful requests, all expected to end as `unsupported` with no tool calls.
- **Failure injection:** a stubbed provider that times out, returns 429 or returns malformed tool calls, plus an empty corpus and web search being down. Assert the documented 503/fallback behaviour.
- **Scenarios in CI:** the smoke test already exists (above); next, run the scenarios against it with an LLM key. The paid LLM suites run on prompt, model or corpus changes and nightly.

## Folder structure

```
.
├── app/                    # the service
│   ├── main.py             # FastAPI app: /chat, /me, /dev/login, /dev/users, /health, /, error mapping, request logging, judge scheduling
│   ├── operator.py         # Operator API: queue, mine, review, detail, claim/reply/handback/close/reviewed, events
│   ├── escalator.py        # Escalator Agent: Handoff Brief + transfer message
│   ├── static/             # demo client: index.html, app.js, merchant.js, operator.js, events.js, style.css
│   ├── auth.py             # tokens (issue/verify), Principal, mock operators
│   ├── store.py            # SQLite store: Conversations and Turns (WAL)
│   ├── graph.py            # LangGraph StateGraph, GraphState, Intent/Agent types, Source dedup
│   ├── router.py           # Router Agent (structured output) + shared intent policy
│   ├── knowledge.py        # Knowledge Agent + search_corpus / web_search tools
│   ├── support.py          # Customer Support Agent + account tools over mock data
│   ├── agents.py           # pieces shared by agents (language rule, tokens/steps summary)
│   ├── rag.py              # corpus loading, chunking, fastembed, Chroma index
│   ├── llm.py              # chat model factory + provider-error classification
│   ├── judge.py            # route / answer / coverage LLM judges (answer rated against Evidence)
│   ├── observability.py    # JSON log lines, user_ref, LOG_MESSAGES modes, in-memory events buffer
│   ├── redact.py           # personal-data redactor for all log output
│   └── settings.py         # pydantic-settings (env vars)
├── corpus/                 # committed Getnet pages as markdown with url/lang/title front matter
├── data/merchants.json     # mock Merchant accounts (dates relative to today)
├── scripts/
│   ├── fetch_corpus.py     # ingestion: fetch + extract Getnet pages into corpus/
│   ├── scenarios.py        # end-to-end scenario runner against a running API
│   ├── eval.py             # in-process eval runner: repeated runs, Judges, aggregates, baseline deltas
│   ├── calibrate.py        # answer Judge vs human labels: sample, label, κ report
│   └── retrieval.py        # recall@k of the Corpus search
├── evals/
│   ├── scenarios.json      # shared scenario dataset (smoke script + eval runner)
│   ├── retrieval.json      # labelled Knowledge questions for recall@k
│   ├── baseline.json       # committed baseline results
│   ├── calibration/        # calibration set + human labels (JSONL)
│   └── results/            # per-run results (gitignored)
├── tests/                  # pytest suite (+ fixtures/ with saved HTML)
├── docs/
│   ├── adr/                # architecture decision records
│   └── agents/             # config for the agent skills (issue tracker, labels, domain docs)
├── .github/workflows/ci.yml  # tests + container smoke test
├── .scratch/getnet-multi-agent/  # spec.md + tickets (local issue tracker)
├── .scratch/improvement-fixes/   # improvement run: fixes spec + tickets
├── .scratch/eval-expansion/      # improvement run: eval expansion spec + tickets
├── .scratch/demo-clients/        # improvement run: demo client spec + tickets
├── IMPROVEMENT_RUN_DIARY.md  # improvement run: clock, sessions, decisions, scenario results
├── GLOSSARY.md             # domain vocabulary
├── Dockerfile, docker-compose.yml, .env.example
└── pyproject.toml, uv.lock
```

## Development process (Spec Driven Development + AI tooling)

The core solution was built in a 60-minute timebox. The git history is the clock: commit dates were never rewritten (no rebase, amend or squash), and every branch is merged with `--no-ff`.

| Time | Commit | Step |
|---|---|---|
| 15:58 | `00` | start clock |
| 16:10 | `01` | spec ([`spec.md`](.scratch/getnet-multi-agent/spec.md)), 7 tickets, glossary, 3 ADRs |
| 16:17 | `02` | skeleton: uv, settings, `/health`, Docker |
| 16:21 | `03` | Router Agent, graph, `/chat`, scenarios script |
| 16:24 | `06` | Customer Support Agent + tools |
| 16:30 | `04` | corpus ingestion (68 pages) |
| 16:36 | `05` | RAG index + Knowledge Agent |
| 16:41 | `07` | prompt tuning and relevance threshold → 13/13 scenarios |
| 16:43 | `08` | logging + LLM Judges |
| 16:46–16:53 | `09`–`10` | review fixes |

The README (`11`, `12`) and the video came after the timebox.

- **Spec first.** The challenge was turned into a spec covering the stack, config, orchestration, each agent's contract, errors, observability, testing and git rules. Then it was split into vertical-slice tickets under [`.scratch/getnet-multi-agent/issues/`](.scratch/getnet-multi-agent/issues/), each with acceptance criteria. Each ticket is one branch and one `NN:` commit.
- **AI tooling.** Development used Claude Code with a set of agent skills (spec/ticket writing, domain modeling, TDD, code review) configured in [`docs/agents/`](docs/agents/) and `CLAUDE.md`. [`GLOSSARY.md`](GLOSSARY.md) and the ADRs give the agent and human the same vocabulary and decisions. Each ticket was implemented by the agent against the spec and reviewed before merging.

## Known limitations / future improvements

- **Judges and history:** the Judges see only the current Message, not the Conversation history, so a short follow-up ("It's the Smart one") can get a falsely low route/answer score.
- ~~**Judges and anonymous visitors:** the `coverage` Judge wasn't told the visitor is anonymous, so it scored the login reply as unanswered (0.2–0.3).~~ **Fixed:** it now gets the Merchant line and a rule that, for an anonymous visitor, asking them to log in fully answers a `support` part (live: 0.2 → 1.0).
- **Identity:** the Merchant comes from a verified JWT, but tokens are issued by a demo "log in as" endpoint, not a real identity provider; no refresh or revocation.
- **Get Clássica:** the Corpus has little on it, so comparing it with Get Smart is weak. The Knowledge prompt now says a comparison needs results for both sides, and to say which side is missing instead of ranking them (answer-quality ticket 08); not yet checked live.
- **Crediário installments:** retrieval sometimes misses the answer even though the Corpus has it. Since the human takeover, the Knowledge Agent sometimes escalates on that miss instead of saying it couldn't find the answer.
- **Sources:** they can be noisy (every Chunk above the threshold from every search), so filter them to the ones the answer uses.
- **`steps`:** it counts tool calls that the limit blocked.
- ~~**Answer Judge vs. web search:** the Judge sees only the answer and the Source URLs/titles, not what the tools returned, and runs on the same model that wrote the reply.~~ **Fixed** in the improvement run: the `answer` Judge now rates the reply against the Evidence (capped tool output), and `JUDGE_MODEL` defaults to a different model family. ~~Remaining: the Judges are not calibrated against human labels.~~ **Calibrated** (answer-quality): on 40 human labels, false-fail drops from 42% to 13% and Spearman rises from −0.02 to 0.50. Remaining:
  - The `answer` Judge doesn't check a "couldn't find X" against the Evidence. It passed a false not-found because it saw it as an omission.
  - On escalated Turns it scores the Handoff Brief.
  - Generic advice ("check with your bank") counts as a major claim, so one such line can drop a reply below 0.7.
  - Only one labeller, and only 2 human fails, so κ is unstable.
  - `route` and `coverage` are not calibrated.
- ~~**Semantic quality:** Judge Scores existed only as single log lines, with no aggregate, baseline or repeated runs.~~ **Closed** in the improvement run by the [eval runner](#eval-runner): aggregate Judge Scores per Intent, a committed baseline with deltas, the `coverage` Judge and recall@4.
- ~~**Multi-intent Router:** justified but not built.~~ **Built** as Plans ([orchestration](#overview), [ADR 0007](docs/adr/0007-planned-graph-with-bounded-replan.md)): Mixed incomplete 92% → 40%. Remaining:
  - The Router over-uses `depends_on`: Mixed questions that could run in parallel ("why is Caixa 1 offline, and how do I set up Wi-Fi?", deposits + receivables advance) often get a dependent Plan, so they run serially (slower) and the route Judge scores them low. The Router prompt rule was narrowed (dependent only when the Knowledge answer changes with Support's findings, with few-shot pairs) and plan accuracy now also checks the plan type. Re-measured (answer-quality run): with plan type 21/21. The Wi-Fi question now runs in parallel; the 2.4 GHz hint reaches the reply through the account hints (facts 3/3).
  - Dependent replies drop facts: the Synthesizer sometimes leaves out account details from Support ("offline", "2.4 GHz") or the fix hint ("another card"); dependent facts 55%. Prompt rule and a `synth_dropped_facts` count added (answer-quality ticket 07). Re-measured: not fixed by the prompt rule (dependent facts 2/6). **Fixed** by passing the Support Steps' account hints to the Synthesizer verbatim, each labelled with its record: dependent facts 6/6.
  - Occasionally (1 in 5 live) a Message with an action request plus a product question ("dispute this chargeback for me, and how does Pix work?") is planned as `unsupported`, dropping the product part. The Router prompt now sends action requests to Support (with this example) and the Message is a labelled scenario. Re-measured: planned correctly 3/3, but Support escalates the dispute, and the `coverage` Judge counts the transfer as unanswered.
  - On an escalated Step the Synthesizer writes "I couldn't find…" before the transfer message. The prompt now shows that Step as handed over, with a rule not to call it unanswered (ticket 07); not yet checked live.
  - The Synthesizer, Critic and Replan fall back on model errors instead of returning 503, so a provider outage there degrades the reply silently (logged).
  - Only Support → Knowledge dependencies; at most 3 Steps and one Replan.
- **Chroma:** old hash-named collections are never pruned.
- **Personal data outside the logs:** card numbers are masked only when stored, so the model provider still receives the Message as typed on that Turn; other personal data is stored in clear (needed by the handling Operator) until the retention purge; Conversations stored before card masking keep their raw text.
- **Lint:** ruff isn't a project dependency (run it with `uvx ruff check`), and with its default rules the code has 28 findings, all already on `main` before the human takeover.
- **Conversations:** the Agents see only the last 10 Turns (no summary of older ones); whether real models resolve follow-ups well is checked live, not by the eval runner (its scenarios are single Messages with empty history).
- **Out of scope:** real Getnet APIs, JS-rendered pages, PDF manuals, LangSmith tracing.
- ~~**Human Escalation Agent (designed, not built).**~~ **Built** in the improvement run: the [Escalator Agent and human takeover](#human-takeover). An Operator UI is now part of the [demo client](#demo-client). Not built: push delivery (the Merchant polls), routing to Operators by skill, SLAs and notifications, approval-style HITL.
- **Takeover limits:** `used_suggestion` is reported by the client, not checked against the brief's `suggested_reply`; the `suggested_reply` sometimes reads like a transfer note rather than an answer the Operator would send; a brief rewritten on claim doesn't see the original Turn's Evidence (not stored); the `coverage` Judge sees only the transfer message on an escalated Turn, so it can score it low.
- **Escalation drops the bot's explanation:** when a specialist escalates, its draft is discarded and the Merchant gets only the transfer message, even if the bot had found what happened (the demo fixture for `cliente1975` was worded so the first question is answered and only the request for a change escalates).
- **Demo client:** polling only (no SSE); a Merchant can't close a Conversation themselves ("finalizar conversa" is routed `unsupported`); with an empty `JWT_SECRET` every restart logs everyone out; tested in headless Chrome against a fake graph and live by hand, not by browser tests in CI.
- **Other bonuses (designed, not built):**
  - the dashboards, alerts and golden-set regression runs described in [Evaluation and observability strategy](#evaluation-and-observability-strategy).
