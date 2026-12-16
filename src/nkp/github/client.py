"""Minimal GitHub REST client for the review loop (PRs, comments, reviews)."""

from __future__ import annotations

from typing import Any

import httpx

BOT_MARKER = "<!-- nkp-bot -->"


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
            r.raise_for_status()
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

    def create_pr(self, head: str, base: str, title: str, body: str) -> dict:
        r = self.http.post(self._r("/pulls"), json={"head": head, "base": base, "title": title, "body": body})
        r.raise_for_status()
        return r.json()

    def update_pr(self, number: int, title: str, body: str) -> dict:
        r = self.http.patch(self._r(f"/pulls/{number}"), json={"title": title, "body": body})
        r.raise_for_status()
        return r.json()

    def add_labels(self, number: int, labels: list[str]) -> None:
        self.http.post(self._r(f"/issues/{number}/labels"), json={"labels": labels})

    def request_reviewers(self, number: int, reviewers: list[str]) -> None:
        if reviewers:
            self.http.post(self._r(f"/pulls/{number}/requested_reviewers"), json={"reviewers": reviewers})

    def comment(self, number: int, body: str) -> None:
        r = self.http.post(self._r(f"/issues/{number}/comments"), json={"body": f"{body}\n\n{BOT_MARKER}"})
        r.raise_for_status()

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
