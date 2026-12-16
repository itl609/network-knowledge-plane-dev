from __future__ import annotations

import asyncio

from conftest import RULES_PDF

from nkp.models import EntryStatus
from nkp.runner import run_once
from nkp.store.kb import KnowledgeStore


class FakeGitHub:
    """Stands in for the GitHub REST client: one PR with one reviewer comment."""

    def __init__(self, branch: str, comments: list[dict], merged: bool = False):
        self.pr = {"number": 7, "state": "closed" if merged else "open", "merged_at": "2026-12-17T09:00:00Z" if merged else None,
                   "head": {"ref": branch, "repo": {"full_name": "o/w"}}, "html_url": "https://github.com/o/w/pull/7"}
        self.comments = comments

    def list_prs(self, state="all", head_prefix="nkp/"):
        return [self.pr]

    def open_pr(self, head_prefix="nkp/"):
        return None  # keep the test on the local branch

    def feedback(self, number):
        return self.comments


def test_reviewer_answer_resolves_contradiction_and_becomes_a_ruling(mini_env, fake_llm):
    mini_env.exclude = [RULES_PDF]
    asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-1"))
    mini_env.exclude = []
    asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-2"))
    store = KnowledgeStore.load(mini_env.wiki_path)
    q = next(q for q in store.open_questions("METRO") if "stale" in q.question)

    comment = {"id": "ic-1", "author": "ismail", "at": "2026-12-17T08:00:00Z",
               "body": f"{q.id}: yes, the 80% entry is METRO-RULE-0001; the Confluence page is stale."}
    gh = FakeGitHub("main", [comment])
    r3 = asyncio.run(run_once(mini_env, llm=fake_llm, github=gh, run_id="run-3"))
    assert r3.rulings_applied and "METRO-RULE-0001 wins" in r3.rulings_applied[0]

    store = KnowledgeStore.load(mini_env.wiki_path)
    assert store.questions[q.id].status == "answered"
    assert store.entries["METRO-RULE-0001"].status == EntryStatus.APPROVED
    assert store.entries["METRO-RULE-0002"].status == EntryStatus.SUPERSEDED
    assert any("80%" in r.text for r in store.rulings.values())
    memory = (mini_env.wiki_path / ".nkp" / "memory" / "reviewer-rulings.jsonl").read_text()
    assert "80%" in memory
    page = (mini_env.wiki_path / "domains" / "METRO.md").read_text()
    assert "## Superseded" in page and "Verified by" in page

    # the same comment is not applied twice
    r4 = asyncio.run(run_once(mini_env, llm=fake_llm, github=gh, run_id="run-4"))
    assert not r4.rulings_applied


def test_merge_approves_branch_entries(mini_env, fake_llm):
    asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-1"))
    gh = FakeGitHub("main", [], merged=True)  # local runs write to branch "main"
    r = asyncio.run(run_once(mini_env, llm=fake_llm, github=gh, run_id="run-2"))
    assert r.approved_on_merge
    store = KnowledgeStore.load(mini_env.wiki_path)
    assert all(store.entries[i].status == EntryStatus.APPROVED for i in r.approved_on_merge)
