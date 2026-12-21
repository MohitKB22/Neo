"""Questions about the world are answered from the web, with real sources."""

from __future__ import annotations

import pytest

from privia_llm.providers.heuristic import compose_response
from privia_llm.rules import build_plan, classify, is_web_lookup, news_topic, web_query
from privia_llm.web import (
    SOURCES_HEADING,
    answer_without_model,
    cite,
    collect_sources,
    speakable,
)
from privia_shared.enums import Intent


def plan_for(text: str):
    return build_plan(text, classify(text))


@pytest.mark.parametrize(
    ("text", "query"),
    [
        ("Who is the CEO of Infosys?", "Who is the CEO of Infosys"),
        ("bitcoin price today", "bitcoin price today"),
        ("how tall is mount everest", "how tall is mount everest"),
        ("Can you tell me who won the IPL in 2024?", "who won the IPL in 2024"),
        ("search the web for best biryani in Pune", "best biryani in Pune"),
        ("google rust async book", "rust async book"),
        ("look up the population of Japan online", "population of Japan"),
    ],
)
def test_questions_about_the_world_are_looked_up(text: str, query: str) -> None:
    assert classify(text).intent is Intent.WEB_SEARCH
    plan = plan_for(text)
    assert plan.steps[0].tool_name == "browser.search"
    assert plan.steps[0].arguments["query"] == query
    assert web_query(text) == query


@pytest.mark.parametrize(
    "text",
    [
        "how are you",
        "what can you do",
        "who are you",
        "what is privia",
        "what is my name",
        "what is in my notes about rust",
        "what time is it",
        "what's the date",
        "hello",
        "thanks",
        "what is in /Users/me/secret.txt",
        "who is ravi@example.com",
    ],
)
def test_questions_about_the_person_or_privia_never_reach_a_search_engine(text: str) -> None:
    assert not is_web_lookup(text)
    tools = [s.tool_name for s in plan_for(text).steps]
    assert "browser.search" not in tools


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        ("what's the latest in tech news today?", "technology"),
        ("show me the headlines", "all"),
        ("What's the world news", "world"),
        ("any india news?", "india"),
    ],
)
def test_news_reads_the_headline_feeds(text: str, topic: str) -> None:
    step = plan_for(text).steps[0]
    assert step.tool_name == "news.headlines"
    assert step.arguments["topic"] == topic == news_topic(text)


def test_news_about_notes_stays_with_notes() -> None:
    assert classify("find my news notes").intent is Intent.NOTE_SEARCH
    assert classify("create a note called news ideas").intent is Intent.NOTE_CREATE


SEARCH = {
    "tool_name": "browser.search",
    "success": True,
    "data": {
        "query": "who is the ceo of example corp",
        "results": [
            {
                "title": "Example Corp - Wikipedia",
                "url": "https://en.wikipedia.org/wiki/Ex",
                "snippet": "Example Corp is a company founded in 1999.",
            },
            {
                "title": "Leadership | Example Corp",
                "url": "https://www.example.com/leadership",
                "snippet": "Asha Rao is the CEO of Example Corp since 2021.",
            },
            {"title": "Duplicate", "url": "https://www.example.com/leadership", "snippet": "x"},
            {"title": "Not a web page", "url": "javascript:alert(1)", "snippet": "x"},
            {"title": "Local file", "url": "file:///etc/passwd", "snippet": "x"},
        ],
    },
}


def test_sources_are_numbered_from_the_results_and_only_web_links_count() -> None:
    sources = collect_sources([SEARCH])
    assert [(s.number, s.host) for s in sources] == [(1, "en.wikipedia.org"), (2, "example.com")]


def test_failed_or_other_tools_give_no_sources() -> None:
    assert collect_sources([{**SEARCH, "success": False}]) == []
    assert collect_sources([{**SEARCH, "tool_name": "files.search"}]) == []


def test_invented_citations_are_removed_and_only_real_sources_are_listed() -> None:
    sources = collect_sources([SEARCH])
    answer = cite("Asha Rao runs it [2], since 2021 [7].", sources)
    body, listed = answer.split(SOURCES_HEADING)
    assert "[7]" not in body and "[2]" in body
    assert "example.com/leadership" in listed and "wikipedia" not in listed


def test_a_source_list_written_by_the_model_is_replaced() -> None:
    sources = collect_sources([SEARCH])
    answer = cite("Asha Rao [2].\nSources:\n1. https://made-up.example/", sources)
    assert "made-up" not in answer
    assert answer.count(SOURCES_HEADING) == 1


def test_an_answer_that_cites_nothing_still_shows_where_it_came_from() -> None:
    answer = cite("Asha Rao.", collect_sources([SEARCH]))
    assert "en.wikipedia.org" in answer and "example.com" in answer


def test_without_a_model_the_best_matching_snippet_leads() -> None:
    sources = collect_sources([SEARCH])
    answer = answer_without_model("who is the ceo of example corp", sources, news=False)
    assert answer.startswith("From the web: Asha Rao is the CEO of Example Corp since 2021. [2]")
    assert SOURCES_HEADING in answer


def test_the_offline_planner_answers_a_search_like_a_search_engine() -> None:
    answer = compose_response("who is the ceo of example corp", {"tool_results": [SEARCH]})
    assert "Asha Rao" in answer
    assert "(https://www.example.com/leadership)" in answer


def test_headlines_are_listed_with_their_source_and_link() -> None:
    news = {
        "tool_name": "news.headlines",
        "success": True,
        "data": {
            "headlines": [
                {
                    "title": "Chips race ahead",
                    "url": "https://news.example/chips",
                    "source": "Example News",
                    "published": None,
                    "summary": "",
                },
            ]
        },
    }
    answer = compose_response("tech news", {"tool_results": [news]})
    assert "[Chips race ahead](https://news.example/chips) · Example News" in answer


def test_spoken_replies_leave_out_sources_links_and_citations() -> None:
    text = cite("Asha Rao is the CEO [2].", collect_sources([SEARCH]))
    spoken = speakable(text)
    assert spoken == "Asha Rao is the CEO."


def test_the_time_is_answered_on_the_device() -> None:
    answer = compose_response("what time is it", {"tool_results": []})
    assert answer.startswith("It is ")


@pytest.mark.parametrize(
    "path",
    [
        "/Users/me/Documents/notes.txt",
        "~/Documents/notes.txt",
        r"C:\Users\me\Documents\notes.txt",
        "C:/Users/me/Documents/notes.txt",
        r"C:\Users\RUNNER~1\Temp\Documents/notes.txt",
    ],
)
def test_file_paths_are_read_on_macos_and_windows(path: str) -> None:
    classification = classify(f"Delete the file {path}")
    assert classification.intent is Intent.FILE_DELETE
    assert [e.value for e in classification.entities if e.type == "path"] == [path]
    assert plan_for(f"Delete the file {path}").steps[0].arguments["path"] == path


def test_a_web_address_is_not_read_as_a_windows_drive() -> None:
    entities = classify("Read https://example.com/page").entities
    assert not any(e.type == "path" and e.value.startswith("s:") for e in entities)
