"""Publishing at scale: PR body size, GitHub errors, PR reuse, unpublished branches, question budget."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from nkp.github.client import GitHubAPIError, GitHubClient
from nkp.models import Evidence, KnowledgeEntry, OpenQuestion, RunReport
from nkp.runner import run_once
from nkp.store.kb import KnowledgeStore
from nkp.wiki.pr import MAX_BODY, MAX_QUESTIONS, build_pr_body


def _big_store(tmp_path, n_entries=400, n_questions=250) -> KnowledgeStore:
    store = KnowledgeStore(tmp_path)
    domains = ["METRO", "CDN", "SC", "POP", "PNT"]
    for i in range(n_entries):
        d = domains[i % len(domains)]
        eid = f"{d}-FACT-{i:04d}"
        store.entries[eid] = KnowledgeEntry(
            id=eid, type="fact", domain=d, title=f"Fact number {i} about {d}",
            statement=("A long statement about network planning behaviour. " * 8).strip(),
            evidence=[Evidence(source_id=f"s{i}", source_system="confluence", location=f"/x/{i}")])
    for i in range(n_questions):
        d = domains[i % len(domains)]
        qid = f"Q-{d}-{i:04d}"
        store.questions[qid] = OpenQuestion(id=qid, domain=d, question=("Could a reviewer confirm this point? " * 4).strip(),
                                            entry_ids=[f"{d}-FACT-{i:04d}"])
    return store


def test_pr_body_stays_under_github_limit(tmp_path):
    store = _big_store(tmp_path)
    reports = [RunReport(run_id="run-1", added=list(store.entries), questions=list(store.questions))]
    body = build_pr_body(store, list(store.entries), reports, "Knowledge update", ["x"],
                         wiki_url="https://github.com/o/w/blob/nkp/update-1")
    assert len(body) <= MAX_BODY < 65_536
    assert f"and {250 - MAX_QUESTIONS} more" in body
    assert "](https://github.com/o/w/blob/nkp/update-1/domains/METRO.md)" in body
    assert "### Runs in this PR" in body


def test_pr_body_hard_cut_when_sections_still_too_long(tmp_path):
    store = _big_store(tmp_path)
    body = build_pr_body(store, list(store.entries), [], "h", [], max_body=5_000)
    assert len(body) <= 5_000
    assert "cut to fit GitHub's size limit" in body


def _client(handler) -> GitHubClient:
    gh = GitHubClient("o/w", "t")
    gh.http = httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))
    return gh


def test_github_errors_carry_githubs_reason():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"message": "Validation Failed",
                                         "errors": [{"resource": "Issue", "code": "custom",
                                                     "message": "body is too long (maximum is 65536 characters)"}]})

    with pytest.raises(GitHubAPIError) as err:
        _client(handler).create_pr("nkp/update-1", "main", "t", "b")
    assert err.value.status == 422
    assert "body is too long" in str(err.value)


def test_create_pr_updates_existing_pr_for_branch():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        if request.method == "POST":
            return httpx.Response(422, json={"message": "Validation Failed", "errors": [
                {"code": "custom", "message": "A pull request already exists for o:nkp/update-1."}]})
        if request.method == "GET":
            assert request.url.params["head"] == "o:nkp/update-1"
            return httpx.Response(200, json=[{"number": 9}])
        return httpx.Response(200, json={"number": 9, "html_url": "https://github.com/o/w/pull/9",
                                         **json.loads(request.content)})

    pr = _client(handler).create_pr("nkp/update-1", "main", "t", "b")
    assert pr["number"] == 9 and ("PATCH", "/repos/o/w/pulls/9") in calls


def test_unpublished_branch_is_newest_without_pr():
    def handler(request: httpx.Request) -> httpx.Response:
        if "matching-refs" in request.url.path:
            return httpx.Response(200, json=[{"ref": "refs/heads/nkp/update-20261217-0900"},
                                             {"ref": "refs/heads/nkp/update-20261218-1204"}])
        head = request.url.params["head"]
        return httpx.Response(200, json=[] if head.endswith("20261218-1204") else [{"number": 1}])

    assert _client(handler).unpublished_branch() == "nkp/update-20261218-1204"


def test_question_budget_keeps_contradiction_questions(mini_env, fake_llm):
    mini_env.max_new_questions_per_run = 0
    report = asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-1"))
    store = KnowledgeStore.load(mini_env.wiki_path)
    assert report.contradictions, "the planted 70% vs 80% conflict should still be found"
    # only the contradiction question survives a zero budget
    assert len(report.questions) == len(report.contradictions)
    assert all(len(store.questions[q].entry_ids) == 2 for q in report.questions)
    assert report.questions_dropped >= 1


class _GitHubWithUnpublishedBranch:
    def open_pr(self, head_prefix="nkp/"):
        return None

    def list_prs(self, state="all", head_prefix="nkp/"):
        return []

    def unpublished_branch(self, prefix="nkp/"):
        return "main"  # the local test wiki has no remote; stands in for nkp/update-<ts>

    def feedback(self, number):
        return []


def test_rerun_without_changes_still_publishes_unpublished_branch(mini_env, fake_llm):
    asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-1"))
    r2 = asyncio.run(run_once(mini_env, llm=fake_llm, github=_GitHubWithUnpublishedBranch(), run_id="run-2"))
    assert r2.items_changed == 0
    assert "publisher" in r2.notes[-1]  # agents trace goes scout -> publisher
