"""Git operations on the local clone of the wiki repo."""

from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(RuntimeError):
    pass


class WikiRepo:
    def __init__(self, path: Path):
        self.path = Path(path)

    def git(self, *args: str, check: bool = True) -> str:
        proc = subprocess.run(["git", "-C", str(self.path), *args], capture_output=True, text=True)
        if check and proc.returncode != 0:
            raise GitError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
        return proc.stdout.strip()

    @property
    def is_repo(self) -> bool:
        return (self.path / ".git").exists()

    def current_branch(self) -> str:
        return self.git("symbolic-ref", "--short", "HEAD")  # works on a repo with no commits yet

    def checkout_pr_branch(self, branch: str) -> None:
        """Continue on an open PR's branch so the next run builds on unmerged work."""
        self.git("fetch", "origin", branch, check=False)
        if self.git("rev-parse", "--verify", f"origin/{branch}", check=False):
            self.git("checkout", "-B", branch, f"origin/{branch}")
        else:
            self.git("checkout", "-B", branch)

    def new_branch(self, branch: str, base: str) -> None:
        self.git("fetch", "origin", base, check=False)
        start = f"origin/{base}" if self.git("rev-parse", "--verify", f"origin/{base}", check=False) else "HEAD"
        self.git("checkout", "-B", branch, start)

    def commit_all(self, message: str) -> bool:
        self.git("add", "-A")
        if not self.git("status", "--porcelain"):
            return False
        self.git("-c", "user.name=nkp-bot", "-c", "user.email=nkp-bot@users.noreply.github.com",
                 "commit", "-m", message)
        return True

    def push(self, branch: str) -> None:
        self.git("push", "-u", "origin", branch)

    def changed_files(self, base: str) -> list[str]:
        out = self.git("diff", "--name-only", f"origin/{base}...HEAD", check=False)
        return [x for x in out.splitlines() if x]
