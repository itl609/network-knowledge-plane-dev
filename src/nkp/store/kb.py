"""Knowledge store, persisted as plain files inside the wiki repo.

Layout (wiki repo root is an Obsidian vault):

    kb/<SCOPE>.jsonl         entries per domain (METRO, CDN, SC, POP, PNT, MOBILE, SHARED)
    kb/questions.jsonl       open and answered reviewer questions
    kb/rulings.jsonl         reviewer rulings the agents must respect
    kb/meta.json             domain summaries
    .nkp/state/sources.json  content hash per source item (change detection)
    .nkp/state/runs.jsonl    one line per run

Files are written sorted by id with stable formatting so pull-request diffs only
show what changed. Git is the system of record; nothing lives only on the
runner, so a stateless GitHub Actions job can pick up where the last run ended.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from rapidfuzz import fuzz

from nkp.domains import ALL_SCOPES, TYPE_CODES
from nkp.models import DomainMeta, EntryStatus, KnowledgeEntry, OpenQuestion, RunReport, Ruling

_ID_NUM = re.compile(r"-(\d{4})$")


def _read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "\n".join(json.dumps(r, sort_keys=True, ensure_ascii=False) for r in rows)
    path.write_text(text + ("\n" if text else ""))


class KnowledgeStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.entries: dict[str, KnowledgeEntry] = {}
        self.questions: dict[str, OpenQuestion] = {}
        self.rulings: dict[str, Ruling] = {}
        self.meta: dict[str, DomainMeta] = {}
        self.source_hashes: dict[str, str] = {}
        self.state: dict = {}

    # ------------------------------------------------------------------ io
    @classmethod
    def load(cls, root: Path) -> "KnowledgeStore":
        s = cls(root)
        kb = s.root / "kb"
        for scope in ALL_SCOPES:
            for row in _read_jsonl(kb / f"{scope}.jsonl"):
                e = KnowledgeEntry.model_validate(row)
                s.entries[e.id] = e
        for row in _read_jsonl(kb / "questions.jsonl"):
            q = OpenQuestion.model_validate(row)
            s.questions[q.id] = q
        for row in _read_jsonl(kb / "rulings.jsonl"):
            r = Ruling.model_validate(row)
            s.rulings[r.id] = r
        meta_path = kb / "meta.json"
        if meta_path.exists():
            for d, m in json.loads(meta_path.read_text()).items():
                s.meta[d] = DomainMeta.model_validate(m)
        state_path = s.root / ".nkp" / "state" / "sources.json"
        if state_path.exists():
            s.source_hashes = json.loads(state_path.read_text())
        st = s.root / ".nkp" / "state" / "state.json"
        if st.exists():
            s.state = json.loads(st.read_text())
        return s

    def save(self) -> None:
        kb = self.root / "kb"
        for scope in ALL_SCOPES:
            rows = [e.model_dump(mode="json") for e in sorted(self.entries.values(), key=lambda e: e.id)
                    if e.domain == scope]
            _write_jsonl(kb / f"{scope}.jsonl", rows)
        _write_jsonl(kb / "questions.jsonl",
                     [q.model_dump(mode="json") for q in sorted(self.questions.values(), key=lambda q: q.id)])
        _write_jsonl(kb / "rulings.jsonl",
                     [r.model_dump(mode="json") for r in sorted(self.rulings.values(), key=lambda r: r.id)])
        (kb / "meta.json").write_text(json.dumps(
            {d: m.model_dump(mode="json") for d, m in sorted(self.meta.items())}, indent=1, sort_keys=True) + "\n")
        state_dir = self.root / ".nkp" / "state"
        state_dir.mkdir(parents=True, exist_ok=True)
        (state_dir / "sources.json").write_text(json.dumps(self.source_hashes, indent=1, sort_keys=True) + "\n")
        (state_dir / "state.json").write_text(json.dumps(self.state, indent=1, sort_keys=True) + "\n")

    def append_run(self, report: RunReport) -> None:
        path = self.root / ".nkp" / "state" / "runs.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as fh:
            fh.write(report.model_dump_json() + "\n")

    # ------------------------------------------------------------------ ids
    def _next(self, prefix: str, existing: Iterable[str]) -> str:
        nums = [int(m.group(1)) for i in existing if i.startswith(prefix) and (m := _ID_NUM.search(i))]
        return f"{prefix}{(max(nums) + 1 if nums else 1):04d}"

    def next_entry_id(self, domain: str, entry_type: str) -> str:
        return self._next(f"{domain}-{TYPE_CODES[entry_type]}-", self.entries)

    def next_question_id(self, domain: str) -> str:
        return self._next(f"Q-{domain}-", self.questions)

    def next_ruling_id(self) -> str:
        return self._next("R-", self.rulings)

    # ------------------------------------------------------------------ queries
    def active(self, domain: str | None = None) -> list[KnowledgeEntry]:
        live = {EntryStatus.PROPOSED, EntryStatus.APPROVED, EntryStatus.DISPUTED}
        return [e for e in self.entries.values() if e.status in live and (domain is None or e.domain == domain)]

    def similar(self, title: str, statement: str, keys: list[str] | None = None,
                k: int = 6, min_score: float = 45.0) -> list[tuple[KnowledgeEntry, float]]:
        """Lexical similarity plus shared canonical keys. Cheap pre-filter for the Reconciler."""
        probe = f"{title}. {statement}"
        keyset = {x.lower() for x in (keys or [])}
        scored: list[tuple[KnowledgeEntry, float]] = []
        for e in self.entries.values():
            if e.status == EntryStatus.REJECTED and fuzz.token_set_ratio(probe, e.statement) < 85:
                continue
            score = fuzz.token_set_ratio(probe, f"{e.title}. {e.statement}") * 0.8
            shared = keyset & {x.lower() for x in e.keys}
            score += min(len(shared), 3) * 12
            if score >= min_score:
                scored.append((e, score))
        scored.sort(key=lambda t: -t[1])
        return scored[:k]

    def rulings_for(self, scope: str | None = None) -> list[Ruling]:
        return [r for r in self.rulings.values() if scope is None or r.scope in (scope, "SHARED")]

    def open_questions(self, domain: str | None = None) -> list[OpenQuestion]:
        return [q for q in self.questions.values() if q.status == "open" and (domain is None or q.domain == domain)]
