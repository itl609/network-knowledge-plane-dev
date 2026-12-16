from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from conftest import PACK, REPO, RULES_PDF

from nkp.connectors.base import build_connectors
from nkp.models import EntryStatus
from nkp.runner import run_once
from nkp.store.kb import KnowledgeStore
from nkp.wiki.render import render_domain


def test_sample_pack_discovery_excludes_ground_truth():
    conns, extra = build_connectors(REPO / "sources.yaml")
    refs = [r for c in conns for r in c.discover()]
    ids = {r.item_id for r in refs}
    assert not any(i.startswith("10_ground_truth") for i in ids)
    assert "06_confluence/_space_index.json" not in ids
    systems = {r.source_system for r in refs}
    assert {"PlanNet", "Sauron", "Confluence", "Jira", "Logs"} <= systems
    pdf = next(r for r in refs if r.item_id.endswith(".pdf"))
    assert pdf.location.startswith("https://")  # Confluence URL from the space index
    assert extra["join_keys"]["incident"]


def _git_log(wiki: Path) -> list[str]:
    return subprocess.run(["git", "-C", str(wiki), "log", "--format=%s"], capture_output=True, text=True).stdout.splitlines()


def test_two_runs_flag_the_planted_contradiction(mini_env, fake_llm):
    # Run 1: the stale Confluence page is held back
    mini_env.exclude = [RULES_PDF]
    r1 = asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-1"))
    assert r1.items_changed == 3 and len(r1.added) == 3 and not r1.contradictions
    store = KnowledgeStore.load(mini_env.wiki_path)
    rule80 = next(e for e in store.entries.values() if "80%" in e.statement and e.type == "rule")
    assert rule80.id == "METRO-RULE-0001" and rule80.domain == "METRO"
    page = (mini_env.wiki_path / "domains" / "METRO.md").read_text()
    assert "^METRO-RULE-0001" in page and page.startswith("---\ntype: domain")
    assert len(_git_log(mini_env.wiki_path)) == 2  # init + run-1

    # Run 2: the page arrives; only it is processed and the conflict is flagged
    mini_env.exclude = []
    r2 = asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-2"))
    assert r2.items_changed == 1
    assert r2.contradictions == ["METRO-RULE-0002 vs METRO-RULE-0001"]
    store = KnowledgeStore.load(mini_env.wiki_path)
    assert store.entries["METRO-RULE-0002"].status == EntryStatus.DISPUTED
    assert "Likely authoritative" in store.entries["METRO-RULE-0001"].authority_note
    assert any("stale" in q.question for q in store.open_questions("METRO"))
    page = (mini_env.wiki_path / "domains" / "METRO.md").read_text()
    assert "## Contradictions under review" in page and "conflicts with" in page

    # Run 3: nothing changed, nothing to do
    r3 = asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-3"))
    assert r3.items_changed == 0 and not r3.added
    assert len(_git_log(mini_env.wiki_path)) == 3


def test_rendering_is_deterministic(mini_env, fake_llm):
    asyncio.run(run_once(mini_env, llm=fake_llm, run_id="run-1"))
    store = KnowledgeStore.load(mini_env.wiki_path)
    assert render_domain("METRO", store) == render_domain("METRO", KnowledgeStore.load(mini_env.wiki_path))
    assert "No knowledge extracted for this domain yet" in render_domain("MOBILE", store)


def test_pack_is_present():
    assert (PACK / "MANIFEST.json").exists()
