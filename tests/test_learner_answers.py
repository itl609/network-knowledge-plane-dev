"""The learner must keep the reviewer's answer text, even when the LLM leaves it out."""

from __future__ import annotations

import asyncio

from conftest import RULES_PDF
from test_learner import FakeGitHub

from nkp.agents.learner import _complete, answers_in
from nkp.agents.schemas import ReviewAction, ReviewInterpretation
from nkp.llm.replay import FakeLLM
from nkp.runner import run_once
from nkp.store.kb import KnowledgeStore

BODY = """Q-CDN-0002: split_ratio is the share of an ISP's traffic
delivered by that provider. Never sum it.
reject CDN-DEF-0006: duplicate of CDN-DEF-0001.
Q-CDN-0003: Month-to-date actuals.
ruling: The current month is partial."""


def test_answers_in_reads_multiline_answers_and_stops_at_commands():
    a = answers_in(BODY)
    assert a["Q-CDN-0002"] == "split_ratio is the share of an ISP's traffic delivered by that provider. Never sum it."
    assert a["Q-CDN-0003"] == "Month-to-date actuals."


def test_complete_fills_empty_answers_and_skipped_actions():
    llm_said = ReviewInterpretation(actions=[ReviewAction(kind="answer", question_id="Q-CDN-0002", answer=None)])
    out = _complete(llm_said, {"body": BODY}).actions
    by_q = {a.question_id: a.answer for a in out if a.kind == "answer"}
    assert by_q["Q-CDN-0002"].startswith("split_ratio is the share")
    assert by_q["Q-CDN-0003"] == "Month-to-date actuals."
    assert any(a.kind == "reject" and a.entry_ids == ["CDN-DEF-0006"] for a in out)
    assert any(a.kind == "ruling" and "partial" in a.ruling for a in out)


def _setup(mini_env, fake_llm):
    mini_env.exclude = [RULES_PDF]
    asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-1"))
    mini_env.exclude = []
    asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-2"))
    return next(q for q in KnowledgeStore.load(mini_env.wiki_path).open_questions("METRO") if "stale" in q.question)


def test_llm_answer_without_text_still_records_answer_and_ruling(mini_env, fake_llm):
    q = _setup(mini_env, fake_llm)
    silent = FakeLLM({**fake_llm.handlers, "learner": lambda p, s, t: {"actions": [
        {"kind": "answer", "question_id": q.id, "answer": None}]}})
    comment = {"id": "ic-9", "author": "ismail", "at": "2026-12-18T15:00:00Z",
               "body": f"{q.id}: 80% is correct; the Confluence page is stale."}
    asyncio.run(run_once(mini_env, llm=silent, github=FakeGitHub("main", [comment]), run_id="run-3"))
    store = KnowledgeStore.load(mini_env.wiki_path)
    assert store.questions[q.id].answer == "80% is correct; the Confluence page is stale."
    assert any(r.question_id == q.id for r in store.rulings.values())


def test_seen_comments_are_replayed_for_missed_actions(mini_env, fake_llm):
    q = _setup(mini_env, fake_llm)
    store = KnowledgeStore.load(mini_env.wiki_path)
    store.questions[q.id].status = "answered"  # what the buggy learner left behind
    store.questions[q.id].answer = None
    other = next(x for x in store.open_questions() if x.id != q.id)  # skipped entirely by the LLM
    proposed = next(e for e in store.entries.values() if e.status.value == "proposed")
    store.state["seen_comments"] = ["ic-9"]
    store.save()
    comment = {"id": "ic-9", "author": "ismail", "at": "2026-12-18T15:00:00Z",
               "body": f"{q.id}: 80% is correct; the Confluence page is stale.\n"
                       f"{other.id}: Yes, it was updated.\n"
                       f"reject {proposed.id}: duplicate of {q.entry_ids[0]}\n"
                       "ruling: Metro uses 80%."}
    r = asyncio.run(run_once(mini_env, llm=fake_llm, github=FakeGitHub("main", [comment]), run_id="run-3"))
    store = KnowledgeStore.load(mini_env.wiki_path)
    assert store.questions[q.id].answer == "80% is correct; the Confluence page is stale."
    assert any(q.id in x for x in r.rulings_applied)
    memory = (mini_env.wiki_path / ".nkp" / "memory" / "reviewer-rulings.jsonl").read_text()
    assert "Confluence page is stale" in memory
    assert store.questions[other.id].status == "answered"
    assert store.entries[proposed.id].status.value == "rejected"
    assert any(x.text == "Metro uses 80%." for x in store.rulings.values())
    # a second run changes nothing more
    r4 = asyncio.run(run_once(mini_env, llm=fake_llm, github=FakeGitHub("main", [comment]), run_id="run-4"))
    assert not r4.rulings_applied


def test_answers_become_wiki_knowledge(mini_env, fake_llm):
    q = _setup(mini_env, fake_llm)
    store = KnowledgeStore.load(mini_env.wiki_path)
    target = next(e for e in store.entries.values() if e.status.value == "proposed")
    other = next(x for x in store.open_questions() if x.id != q.id)
    other.entry_ids = [target.id]
    store.save()
    comment = {"id": "ic-20", "author": "ismail", "at": "2026-12-18T16:00:00Z",
               "body": f"{q.id}: Greylisted exchanges need Planning Forum review before any upgrade is ordered.\n"
                       f"{other.id}: Confirmed, this is correct.\n"
                       "ruling: Metro GEA upgrades trigger at 80%."}
    r = asyncio.run(run_once(mini_env, llm=fake_llm, github=FakeGitHub("main", [comment]), run_id="run-3"))
    store = KnowledgeStore.load(mini_env.wiki_path)
    new_ids = store.questions[q.id].knowledge_ids
    assert new_ids and store.entries[new_ids[0]].status.value == "approved"
    assert store.entries[new_ids[0]].evidence[0].source_system == "reviewer"
    assert store.entries[target.id].status.value == "approved"
    assert store.questions[other.id].distilled
    page = (mini_env.wiki_path / "domains" / "METRO.md").read_text()
    assert "## Answered questions" in page and f"→ [[METRO#^{new_ids[0]}" in page
    assert "## Reviewer rulings" not in page or "80%" in page
    assert "scribe" in r.notes[-1]
    # nothing is distilled twice
    r4 = asyncio.run(run_once(mini_env, llm=fake_llm, github=FakeGitHub("main", [comment]), run_id="run-4"))
    assert not r4.added
