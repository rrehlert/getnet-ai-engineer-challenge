from datetime import date

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, SystemMessage, ToolMessage

from app.knowledge import make_knowledge, make_search_corpus, make_web_search
from app.rag import Chunk, Hit

TODAY = date(2026, 10, 30)


class ScriptedModel(GenericFakeChatModel):
    """Replays scripted AIMessages; records the tools bound and the messages seen on each call."""

    bound: tuple = ()
    seen: list = []
    tool_choices: list = []

    def bind_tools(self, tools, **kwargs):
        self.bound = tuple(t.name for t in tools)
        self.tool_choices.append(kwargs.get("tool_choice"))
        return self

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


def call(name, query, id="c1"):
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": {"query": query}, "id": id, "type": "tool_call"}],
        usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
    )


def final(text):
    return AIMessage(content=text, usage_metadata={"input_tokens": 20, "output_tokens": 5, "total_tokens": 25})


def scripted(*replies):
    return ScriptedModel(messages=iter(replies), seen=[], tool_choices=[])


class FakeIndex:
    def __init__(self, hits):
        self.hits = hits
        self.queries = []

    def search(self, query, k=4):
        self.queries.append((query, k))
        return self.hits[:k]


def hit(url, title, passage, similarity):
    return Hit(Chunk(text=f"{title}\n{passage}", url=url, title=title), similarity)


PIX_HITS = [
    hit("https://g/pix", "Pix", "O Pix cai na hora.", 0.76),
    hit("https://g/pix", "Pix", "Pix exige conta corrente.", 0.70),
    hit("https://g/taxas", "Taxas", "Consulte as taxas.", 0.45),
    hit("https://g/aluguel", "Aluguel", "Aluguel de maquininha.", 0.30),
]


def test_search_corpus_gives_all_chunks_to_the_model_but_only_relevant_pages_as_sources():
    index = FakeIndex(PIX_HITS)
    search = make_search_corpus(index, threshold=0.43)

    msg = search.invoke({"type": "tool_call", "id": "c1", "name": "search_corpus", "args": {"query": "pix"}})

    assert index.queries == [("pix", 6)]
    for h in PIX_HITS:
        assert h.chunk.text in msg.content
    assert msg.artifact == [
        {"url": "https://g/pix", "title": "Pix"},
        {"url": "https://g/taxas", "title": "Taxas"},
    ]


def test_web_search_falls_back_to_duckduckgo_when_tavily_reports_an_error():
    def tavily(query):
        return {"error": "quota exceeded"}

    def ddg(query):
        return [{"title": "Tempo em SP", "href": "https://w/sp", "body": "28 °C, ensolarado"}]

    search = make_web_search(tavily=tavily, ddg=ddg)
    msg = search.invoke({"type": "tool_call", "id": "c1", "name": "web_search", "args": {"query": "tempo sp"}})

    assert "28 °C" in msg.content
    assert msg.artifact == [{"url": "https://w/sp", "title": "Tempo em SP"}]


def test_web_search_uses_tavily_results_when_they_succeed():
    def tavily(query):
        return {"results": [{"title": "USD/BRL", "url": "https://w/fx", "content": "R$ 5,40"}]}

    def ddg(query):
        raise AssertionError("DuckDuckGo should not be called")

    search = make_web_search(tavily=tavily, ddg=ddg)
    msg = search.invoke({"type": "tool_call", "id": "c1", "name": "web_search", "args": {"query": "dólar"}})

    assert "R$ 5,40" in msg.content
    assert msg.artifact == [{"url": "https://w/fx", "title": "USD/BRL"}]


def test_web_search_reports_failure_without_sources_when_every_backend_fails():
    def broken(query):
        raise RuntimeError("down")

    search = make_web_search(tavily=None, ddg=broken)
    msg = search.invoke({"type": "tool_call", "id": "c1", "name": "web_search", "args": {"query": "x"}})

    assert msg.artifact == []
    assert "fail" in msg.content.lower()


def knowledge_with(model, hits=PIX_HITS, web=None):
    tools = [
        make_search_corpus(FakeIndex(hits), threshold=0.43),
        make_web_search(tavily=None, ddg=web or (lambda q: [])),
    ]
    return make_knowledge(model, tools, today=lambda: TODAY)


def test_sources_come_from_tool_artifacts_never_from_model_text():
    model = scripted(
        call("search_corpus", "Pix precisa de conta bancária"),
        final("Sim, o Pix exige conta. Fonte: https://invented.example/pix"),
    )

    update = knowledge_with(model)({"message": "Does Pix need a bank account?", "user_id": "cliente1988"})

    assert update["answer"].startswith("Sim, o Pix exige conta.")
    assert update["sources"] == [
        {"url": "https://g/pix", "title": "Pix"},
        {"url": "https://g/taxas", "title": "Taxas"},
    ]
    assert update["steps"] == ["knowledge", "search_corpus"]
    assert update["tokens"] == 37


def test_sources_from_both_tools_are_merged_in_call_order_and_deduplicated():
    web = lambda q: [  # noqa: E731
        {"title": "Pix", "href": "https://g/pix", "body": "dup"},
        {"title": "Clima", "href": "https://w/clima", "body": "28 °C"},
    ]
    model = scripted(call("search_corpus", "pix", "c1"), call("web_search", "clima", "c2"), final("ok"))

    update = knowledge_with(model, web=web)({"message": "pix e clima", "user_id": "u"})

    assert update["steps"] == ["knowledge", "search_corpus", "web_search"]
    assert update["sources"] == [
        {"url": "https://g/pix", "title": "Pix"},
        {"url": "https://g/taxas", "title": "Taxas"},
        {"url": "https://w/clima", "title": "Clima"},
    ]


def test_tool_call_limit_stops_executing_tools_after_four_calls():
    calls = [call("search_corpus", f"q{i}", f"c{i}") for i in range(6)]
    model = scripted(*calls, final("Com o que encontrei: ..."))

    update = knowledge_with(model)({"message": "pix", "user_id": "u"})

    assert update["answer"] == "Com o que encontrei: ..."
    executed = [m for m in model.seen[-1] if isinstance(m, ToolMessage) and m.status != "error"]
    assert len(executed) == 4
    assert len(update["evidence"]) == 4  # calls refused by the limit are not Evidence


def test_prompt_includes_todays_date():
    model = scripted(final("Não encontrei essa informação."))

    update = knowledge_with(model)({"message": "qual a taxa do plano X?", "user_id": "u"})

    system = model.seen[0][0]
    assert isinstance(system, SystemMessage)
    assert "2026-10-30" in system.content
    assert update["sources"] == []
    assert update["steps"] == ["knowledge"]


def test_the_request_date_in_the_state_wins_over_the_clock():
    model = scripted(final("ok"))

    knowledge_with(model)({"message": "x", "user_id": "u", "today": date(2026, 12, 24)})

    system = model.seen[0][0].content
    assert "2026-12-24 (Thursday)" in system and "2026-10-30" not in system


def test_evidence_records_every_tool_output_in_order_including_chunks_below_threshold():
    web = lambda q: [{"title": "Clima", "href": "https://w/clima", "body": "28 °C"}]  # noqa: E731
    model = scripted(call("search_corpus", "pix", "c1"), call("web_search", "clima", "c2"), final("ok"))

    update = knowledge_with(model, web=web)({"message": "pix e clima", "user_id": "u"})

    corpus, weather = update["evidence"]
    assert corpus["tool"] == "search_corpus"
    assert "Aluguel de maquininha." in corpus["content"]  # similarity 0.30, below the threshold
    assert weather["tool"] == "web_search"
    assert "28 °C" in weather["content"]


def test_no_evidence_when_no_tool_was_called():
    update = knowledge_with(scripted(final("Não encontrei.")))({"message": "x", "user_id": "u"})

    assert update["evidence"] == []


def test_prior_turns_reach_the_model_as_messages_before_the_current_message():
    from langchain_core.messages import HumanMessage

    model = scripted(final("Sim, a Smart aceita aproximação."))
    history = [
        {"role": "user", "content": "Does Get Smart take Pix?"},
        {"role": "assistant", "content": "Yes."},
    ]

    update = knowledge_with(model)({"message": "and contactless?", "user_id": "u", "history": history})

    [system, *rest] = model.seen[0]
    assert isinstance(system, SystemMessage)
    assert [(type(m), m.content) for m in rest] == [
        (HumanMessage, "Does Get Smart take Pix?"),
        (AIMessage, "Yes."),
        (HumanMessage, "and contactless?"),
    ]
    assert update["answer"] == "Sim, a Smart aceita aproximação."
    assert update["evidence"] == []


def both_tools():
    return [make_search_corpus(FakeIndex(PIX_HITS), threshold=0.43), make_web_search(None, lambda q: [])]


def test_a_corpus_only_agent_has_no_web_search_tool_nor_prompt_line():
    # A dependent Knowledge Step (ADR 0007): account data must never reach the web.
    model = scripted(final("ok"))

    make_knowledge(model, both_tools(), today=lambda: TODAY, corpus_only=True)({"message": "wifi", "user_id": "u"})

    assert set(model.bound) == {"search_corpus", "escalate_to_human"}
    system = model.seen[0][0]
    assert "web_search" not in system.content
    assert "search_corpus" in system.content


def test_the_regular_agent_still_has_web_search():
    model = scripted(final("ok"))

    knowledge_with(model)({"message": "wifi", "user_id": "u"})

    assert "web_search" in model.bound
    assert "web_search" in model.seen[0][0].content


def test_an_anonymous_corpus_only_agent_has_only_search_corpus():
    model = scripted(final("ok"))

    make_knowledge(model, both_tools(), today=lambda: TODAY, corpus_only=True)({"message": "wifi", "user_id": None})

    assert model.bound == ("search_corpus",)
    assert "web_search" not in model.seen[0][0].content


def test_a_corpus_only_agent_keeps_only_search_corpus_whatever_other_tools_are_called():
    # An allowlist, not a denylist: a web tool under another name never reaches the corpus-only agent.
    other_web = make_web_search(None, lambda q: [])
    other_web.name = "internet_lookup"
    model = scripted(final("ok"))

    make_knowledge(model, [make_search_corpus(FakeIndex(PIX_HITS), threshold=0.43), other_web],
                   today=lambda: TODAY, corpus_only=True)({"message": "wifi", "user_id": None})

    assert model.bound == ("search_corpus",)


def test_a_corpus_only_agent_must_search_the_corpus_on_its_first_call_then_chooses_freely():
    # A dependent Step gets account findings; without a forced first search it answers from them
    # alone and never reaches the Corpus (live check, ticket 07).
    model = scripted(call("search_corpus", "recusada saldo insuficiente"), final("ok"))

    out = make_knowledge(model, both_tools(), today=lambda: TODAY, corpus_only=True)(
        {"message": "how do I fix it?", "user_id": "u"}
    )

    assert model.tool_choices == ["search_corpus", None]
    assert out["answer"] == "ok"


def test_the_regular_agent_is_never_forced_to_search():
    model = scripted(final("ok"))

    knowledge_with(model)({"message": "wifi", "user_id": "u"})

    assert model.tool_choices == [None]


def test_a_corpus_only_prompt_says_findings_are_account_facts_and_to_search_before_answering():
    from app.knowledge import build_prompt

    prompt = build_prompt(TODAY, corpus_only=True)

    assert "findings" in prompt and "always search the Corpus" in prompt
    assert "findings" not in build_prompt(TODAY)


# Grounding rules (ticket 08). A scripted fake can't judge quality: these check the rules reach the model.


def test_the_prompt_says_to_give_every_value_with_its_source_when_search_results_disagree():
    from app.knowledge import build_prompt

    for prompt in (build_prompt(TODAY), build_prompt(TODAY, anonymous=True), build_prompt(TODAY, corpus_only=True)):
        assert "disagree on a figure" in prompt
        assert "say that they differ" in prompt


def test_the_prompt_says_to_give_only_procedure_steps_from_the_tools_and_never_generic_ones():
    from app.knowledge import build_prompt

    for prompt in (build_prompt(TODAY), build_prompt(TODAY, anonymous=True), build_prompt(TODAY, corpus_only=True)):
        assert "only steps and menu paths that appear in the tool results" in prompt
        assert "no procedure" in prompt and "point the Merchant to the page" in prompt
        assert "never write generic steps" in prompt


def test_the_prompt_says_yes_or_no_only_when_the_tools_state_it_and_comparisons_need_both_sides():
    from app.knowledge import build_prompt

    for prompt in (build_prompt(TODAY), build_prompt(TODAY, anonymous=True), build_prompt(TODAY, corpus_only=True)):
        assert "yes or no only when the tool results state it" in prompt
        assert "otherwise say what they do state" in prompt
        assert "A comparison needs results for both sides" in prompt
