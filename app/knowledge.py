"""Knowledge Agent: answers Getnet product questions from the Corpus and
general facts (weather, exchange rates) from web search.

Sources come only from the tools' artifacts, never from model-written text.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import (
    ModelRequest,
    ModelResponse,
    ToolCallLimitMiddleware,
    dynamic_prompt,
    wrap_model_call,
)
from langchain.tools import BaseTool, tool
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage

from app.agents import (
    ESCALATION_RULE,
    LANGUAGE_RULE,
    conversation_messages,
    escalation_update,
    run_summary,
    stop_on_escalation,
)
from app.graph import GraphState, Node, Source, dedup_sources
from app.rag import TOP_K, Index, relevant_sources

log = logging.getLogger(__name__)

KNOWLEDGE_TOOL_CALL_LIMIT = 4
# Backstop if the model keeps calling tools past the limit: ~4 graph steps per round
# (model, limit hook, tools, slack) for the allowed rounds plus 4 spare rounds.
KNOWLEDGE_RECURSION_LIMIT = 4 * (KNOWLEDGE_TOOL_CALL_LIMIT + 4)


SEARCH_CORPUS = "search_corpus"


def make_search_corpus(index: Index, threshold: float) -> BaseTool:
    @tool(SEARCH_CORPUS, response_format="content_and_artifact")
    def search_corpus(query: str) -> tuple[str, list[Source]]:
        """Search Getnet's public pages (products, fees, Pix, card machines, receivables
        anticipation, FAQs). The pages are in Portuguese: write the query in Portuguese."""
        hits = index.search(query, k=TOP_K)
        content = "\n\n".join(
            f"[{i}] ({h.chunk.url})\n{h.chunk.text}" for i, h in enumerate(hits, 1)
        )
        return content or "No results.", relevant_sources(hits, threshold)

    return search_corpus


SearchFn = Callable[[str], Any]


def _tavily_results(tavily: SearchFn, query: str) -> list[dict] | None:
    """Tavily returns `{"error": ...}` instead of raising; treat that as failure."""
    try:
        res = tavily(query)
    except Exception as exc:
        log.warning("tavily failed: %r", exc)
        return None
    if not isinstance(res, dict) or "error" in res or not res.get("results"):
        log.warning("tavily returned no results: %r", res if isinstance(res, dict) and "error" in res else "")
        return None
    return [{"title": r.get("title", ""), "url": r["url"], "body": r.get("content", "")} for r in res["results"]]


def _ddg_results(ddg: SearchFn, query: str) -> list[dict] | None:
    try:
        hits = ddg(query)
    except Exception as exc:
        log.warning("duckduckgo failed: %r", exc)
        return None
    return [{"title": h.get("title", ""), "url": h["href"], "body": h.get("body", "")} for h in hits]


def make_web_search(tavily: SearchFn | None, ddg: SearchFn) -> BaseTool:
    """`tavily` is None when no key is set; DuckDuckGo is the fallback."""

    @tool(response_format="content_and_artifact")
    def web_search(query: str) -> tuple[str, list[Source]]:
        """Search the web for general, non-Getnet facts such as weather, exchange
        rates or news. Not for Getnet products: use search_corpus for those."""
        results = _tavily_results(tavily, query) if tavily else None
        if results is None:
            results = _ddg_results(ddg, query)
        if results is None:
            return "Web search failed; no results are available.", []
        content = "\n\n".join(f"[{i}] {r['title']} ({r['url']})\n{r['body']}" for i, r in enumerate(results, 1))
        sources = [{"url": r["url"], "title": r["title"]} for r in results]
        return content or "No results.", sources

    return web_search


def default_web_search(tavily_api_key: str) -> BaseTool:
    tavily = None
    if tavily_api_key:
        from langchain_tavily import TavilySearch

        client = TavilySearch(max_results=3, tavily_api_key=tavily_api_key)
        tavily = lambda q: client.invoke({"query": q})  # noqa: E731

    def ddg(query: str) -> list[dict]:
        from ddgs import DDGS

        return DDGS(timeout=10).text(query, region="br-pt", max_results=3)

    return make_web_search(tavily, ddg)


_BASE_PROMPT = """You are the Knowledge Agent of Getnet's support assistant for merchants.
Today is {today} ({weekday}).

Tools:
- search_corpus: Getnet's public pages (products, card machines, Pix, fees, receivables
  anticipation, FAQs). The pages are in Portuguese, so ALWAYS write the query in
  Portuguese, even when the Message is in another language.{web_tool}

Rules:
- Ground every claim in what the tools returned. Never invent fees, rates, prices,
  deadlines or procedures.
- If the search results disagree on a figure (a rate, a fee, a price), don't pick one:
  give the range, or each value with the source that gives it, and say that they differ.
- Procedures: give only steps and menu paths that appear in the tool results, in their
  order. If the results have no procedure for what was asked, say so and
  point the Merchant to the page that covers the topic (by its title); never write generic steps.
- Answer yes or no only when the tool results state it; otherwise say what they do state
  (e.g. "Getnet needs a Pix key linked to your receiving account", not "Yes, you need a
  bank account"). A comparison needs results for both sides: if one side is missing,
  say what was found for each and that the other wasn't found, without ranking them.
- If the tools return nothing relevant to a general question, say plainly that you
  didn't find the information.{cant_resolve}
- Use at most a few searches, then answer with what you have.
- Do not list URLs or sources in the answer; they are attached separately.
- If a search misses, retry once with different Portuguese wording (synonyms,
  the product's name, the FAQ question form) before saying it wasn't found.
- Reply in the same language as the Merchant's Message, even when tool data is in
  Portuguese. """ + LANGUAGE_RULE + """ Be concise and practical."""

# A Merchant's Agent may escalate; an anonymous visitor has no Conversation to hand over,
# so their Agent gets neither the rule nor the `escalate_to_human` tool.
PROMPT = _BASE_PROMPT.replace(
    "{cant_resolve}", " For a Getnet case you can't resolve, escalate (below)."
) + "\n\n" + ESCALATION_RULE
ANONYMOUS_PROMPT = _BASE_PROMPT.replace("{cant_resolve}", "")

WEB_SEARCH = "web_search"
_WEB_TOOL_LINE = """
- web_search: general facts that are not about Getnet, such as weather, exchange
  rates or news.
  Merchants are in Brazil: exchange rates are against the Brazilian real (BRL) unless
  the Message names another currency."""


_FINDINGS_RULE = """

The Message carries findings from an earlier Step: the Merchant's account facts, not
product knowledge. Use them to choose what to search, always search the Corpus before
answering, and don't repeat the findings: answer only the how-to part."""


def build_prompt(today: date, anonymous: bool = False, corpus_only: bool = False) -> str:
    prompt = ANONYMOUS_PROMPT if anonymous else PROMPT
    prompt = prompt.format(
        today=today.isoformat(), weekday=today.strftime("%A"), web_tool="" if corpus_only else _WEB_TOOL_LINE
    )
    return prompt + _FINDINGS_RULE if corpus_only else prompt


@wrap_model_call
def search_corpus_first(request: ModelRequest, handler: Callable[[ModelRequest], ModelResponse]) -> ModelResponse:
    """Forces `search_corpus` on a corpus-only agent's first call (no tool result yet): with
    account findings in hand the model otherwise answers without the Corpus."""
    if not any(isinstance(m, ToolMessage) for m in request.messages):
        request = request.override(tool_choice=SEARCH_CORPUS)
    return handler(request)


@dataclass(frozen=True)
class KnowledgeContext:
    """Per-run context: the date the prompt states as Today."""

    today: date


def make_knowledge(
    model: BaseChatModel, tools: list[BaseTool], today: Callable[[], date] = date.today, corpus_only: bool = False
) -> Node:
    """The Knowledge Agent node. `corpus_only` (a dependent Knowledge Step, ADR 0007) keeps only
    `search_corpus` (an allowlist: any other tool is dropped) and drops the web prompt line, so
    findings from account data never reach the web, and forces a Corpus search on the first
    call (`search_corpus_first`). `escalate_to_human` comes from the escalation middleware,
    as for the regular agent. The prompt's Today is the state's `today` (the request's date),
    falling back to the `today` clock."""
    if corpus_only:
        tools = [t for t in tools if t.name == SEARCH_CORPUS]

    def agent(anonymous: bool):
        @dynamic_prompt
        def knowledge_prompt(request: ModelRequest) -> str:
            return build_prompt(request.runtime.context.today, anonymous, corpus_only)

        middleware: list = [knowledge_prompt, ToolCallLimitMiddleware(run_limit=KNOWLEDGE_TOOL_CALL_LIMIT)]
        if corpus_only:
            middleware.append(search_corpus_first)
        if not anonymous:
            # Last: its after_model hook runs first, so an escalation is never refused by the limit.
            middleware.append(stop_on_escalation)
        return create_agent(model, tools=tools, middleware=middleware, context_schema=KnowledgeContext)

    for_merchant, for_anonymous = agent(anonymous=False), agent(anonymous=True)

    def knowledge(state: GraphState) -> dict:
        runner = for_anonymous if state["user_id"] is None else for_merchant
        out = runner.invoke(
            {"messages": conversation_messages(state)},
            config={"recursion_limit": KNOWLEDGE_RECURSION_LIMIT},
            context=KnowledgeContext(today=state.get("today") or today()),
        )
        messages = out["messages"]
        return {
            "answer": messages[-1].text,
            "sources": dedup_sources(
                s for m in messages if isinstance(m, ToolMessage) and m.artifact for s in m.artifact
            ),
            **run_summary("knowledge", messages),
            **escalation_update(messages),
        }

    return knowledge
