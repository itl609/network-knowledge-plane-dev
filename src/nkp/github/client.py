"""Minimal GitHub REST client for the review loop (PRs, comments, reviews)."""

from __future__ import annotations

import json
from typing import Any

import httpx

BOT_MARKER = "<!-- nkp-bot -->"


class GitHubAPIError(RuntimeError):
    """A GitHub API call failed. Carries GitHub's own error text, which says why."""

    def __init__(self, method: str, url: str, status: int, detail: str):
        self.status = status
        self.detail = detail
        super().__init__(f"GitHub {method} {url} -> {status}: {detail}")


def _check(r: httpx.Response) -> httpx.Response:
    if r.is_success:
        return r
    try:
        data = r.json()
        msg = data.get("message", "")
        errs = "; ".join(e.get("message") or json.dumps(e) for e in data.get("errors", []) if isinstance(e, dict))
        detail = f"{msg} ({errs})" if errs else msg
    except Exception:
        detail = r.text[:500]
    raise GitHubAPIError(r.request.method, str(r.request.url), r.status_code, detail or r.reason_phrase)


class GitHubClient:
    def __init__(self, repo: str, token: str, api: str = "https://api.github.com"):
        self.owner, self.name = repo.split("/", 1)
        self.http = httpx.Client(
            base_url=api,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30.0,
        )

    def _r(self, path: str) -> str:
        return f"/repos/{self.owner}/{self.name}{path}"

    def _get_all(self, path: str, **params: Any) -> list[dict]:
        out: list[dict] = []
        page = 1
        while True:
            r = self.http.get(self._r(path), params={**params, "per_page": 100, "page": page})
            _check(r)
            batch = r.json()
            out.extend(batch)
            if len(batch) < 100:
                return out
            page += 1

    # ---------------------------------------------------------------- PRs
    def list_prs(self, state: str = "all", head_prefix: str = "nkp/") -> list[dict]:
        prs = self._get_all("/pulls", state=state, sort="updated", direction="desc")
        return [p for p in prs if p["head"]["ref"].startswith(head_prefix)
                and p["head"]["repo"] and p["head"]["repo"]["full_name"] == f"{self.owner}/{self.name}"]

    def open_pr(self, head_prefix: str = "nkp/") -> dict | None:
        prs = self.list_prs("open", head_prefix)
        return prs[0] if prs else None

    def pr_for_branch(self, branch: str, state: str = "open") -> dict | None:
        r = _check(self.http.get(self._r("/pulls"), params={"head": f"{self.owner}:{branch}", "state": state}))
        prs = r.json()
        return prs[0] if prs else None

    def unpublished_branch(self, prefix: str = "nkp/") -> str | None:
        """Newest pushed knowledge branch that never got a PR (e.g. a run failed while opening it)."""
        r = self.http.get(self._r(f"/git/matching-refs/heads/{prefix}"))
        if not r.is_success:
            return None
        names = sorted((ref["ref"].removeprefix("refs/heads/") for ref in r.json()), reverse=True)
        for name in names:  # nkp/update-<timestamp>: newest first
            if self.pr_for_branch(name, state="all") is None:
                return name
        return None

    def create_pr(self, head: str, base: str, title: str, body: str) -> dict:
        r = self.http.post(self._r("/pulls"), json={"head": head, "base": base, "title": title, "body": body})
        if r.status_code == 422 and "already exists" in r.text:
            existing = self.pr_for_branch(head)
            if existing:
                return self.update_pr(existing["number"], title, body)
        return _check(r).json()

    def update_pr(self, number: int, title: str, body: str) -> dict:
        return _check(self.http.patch(self._r(f"/pulls/{number}"), json={"title": title, "body": body})).json()

    def add_labels(self, number: int, labels: list[str]) -> None:
        self.http.post(self._r(f"/issues/{number}/labels"), json={"labels": labels})

    def request_reviewers(self, number: int, reviewers: list[str]) -> None:
        if reviewers:
            self.http.post(self._r(f"/pulls/{number}/requested_reviewers"), json={"reviewers": reviewers})

    def comment(self, number: int, body: str) -> None:
        r = self.http.post(self._r(f"/issues/{number}/comments"), json={"body": f"{body}\n\n{BOT_MARKER}"})
        _check(r)

    # ---------------------------------------------------------------- feedback
    def feedback(self, number: int) -> list[dict]:
        """Every human comment on a PR: conversation, inline review comments and review bodies."""
        items: list[dict] = []
        for c in self._get_all(f"/issues/{number}/comments"):
            items.append({"id": f"ic-{c['id']}", "author": c["user"]["login"], "body": c["body"] or "",
                          "path": None, "at": c["created_at"]})
        for c in self._get_all(f"/pulls/{number}/comments"):
            items.append({"id": f"rc-{c['id']}", "author": c["user"]["login"], "body": c["body"] or "",
                          "path": c.get("path"), "line_text": c.get("diff_hunk", "")[-600:], "at": c["created_at"]})
        for rv in self._get_all(f"/pulls/{number}/reviews"):
            if rv.get("body"):
                items.append({"id": f"rv-{rv['id']}", "author": rv["user"]["login"], "body": rv["body"],
                              "path": None, "state": rv.get("state"), "at": rv.get("submitted_at") or ""})
        items = [i for i in items if BOT_MARKER not in i["body"] and i["body"].strip()]
        return sorted(items, key=lambda i: i["at"])
