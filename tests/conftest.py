from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from nkp.config import Settings
from nkp.llm.replay import FakeLLM

REPO = Path(__file__).resolve().parents[1]
PACK = REPO / "sample_data" / "ndss_kp_sample_pack"

MINI_FILES = [
    "06_confluence/GNDSAS-BB-DOC-MET Planning Rules - GEA Cablelink Upgrades-141226-101500.pdf",
    "06_confluence/GNDSAS-BB-DOC-GOV Planning Forum Decisions Log-141226-101500.pdf",
    "06_confluence/_space_index.json",
    "07_repos/usdp/config/thresholds.yaml",
    "02_sauron/uk_metro_forecast_gea_cablelink_upgrade.csv",
    "02_sauron/_metadata_catalogue/uk_metro_forecast_gea_cablelink_upgrade.json",
]

RULES_PDF = "06_confluence/GNDSAS-BB-DOC-MET Planning Rules - GEA Cablelink Upgrades-141226-101500.pdf"


@pytest.fixture()
def mini_env(tmp_path: Path) -> Settings:
    pack = tmp_path / "pack"
    for rel in MINI_FILES:
        dst = pack / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(PACK / rel, dst)
    src = (REPO / "sources.yaml").read_text().replace("root: sample_data/ndss_kp_sample_pack", f"root: {pack}")
    (tmp_path / "sources.yaml").write_text(src)
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(wiki)], check=True)
    (wiki / "README.md").write_text("# wiki\n")
    subprocess.run(["git", "-C", str(wiki), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(wiki), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"], check=True)
    return Settings(sources_file=tmp_path / "sources.yaml", wiki_path=wiki, work_dir=tmp_path / "work",
                    publish=False, llm_provider="fake")


def _extractor(prompt: str, schema, tools):
    def entry(**kw):
        base = dict(also_relevant_to=[], nature="explicit", confidence=0.85, keys=[], tags=[], valid_from=None)
        base.update(kw)
        return base

    if "thresholds.yaml" in prompt:
        return {"entries": [entry(type="rule", title="Metro GEA cablelink upgrade threshold",
                                  statement="Metro GEA cablelinks are upgraded when forecast utilisation reaches 80%.",
                                  domain_hint="METRO", evidence_quote="gea_cablelink_util: 0.80",
                                  keys=["MET-GEA-UTIL-80"])], "questions": []}
    if "Planning Rules - GEA" in prompt:
        return {"entries": [entry(type="rule", title="Metro GEA cablelink upgrade threshold",
                                  statement="Metro GEA cablelinks are upgraded when forecast utilisation reaches 70%.",
                                  domain_hint="METRO", evidence_quote="MET-GEA-UTIL-70 ... 70%",
                                  keys=["MET-GEA-UTIL-70"], confidence=0.7)],
                "questions": []}
    if "Decisions Log" in prompt:
        return {"entries": [entry(type="decision", title="PF-2026-031 raised Metro threshold to 80%",
                                  statement="Planning Forum decision PF-2026-031 (2026-09-10) raised the Metro GEA upgrade threshold from 70% to 80%.",
                                  domain_hint="METRO", evidence_quote="PF-2026-031", keys=["PF-2026-031"])],
                "questions": ["Has the Confluence planning-rules page been updated after PF-2026-031?"]}
    if "cablelink_upgrade" in prompt:
        return {"entries": [entry(type="fact", title="Earliest Metro cablelink breach in run 412",
                                  statement="In approved run 412, GEA-CL-CLBER-003 is the first Metro cablelink to breach 80%, in week 2027-06-14.",
                                  domain_hint="METRO", nature="implicit", evidence_quote="SELECT ... ORDER BY trigger_week",
                                  keys=["GEA-CL-CLBER-003"])], "questions": []}
    return {"entries": [], "questions": []}


def _classifier(prompt: str, schema, tools):
    idx = [int(m) for m in re.findall(r"^\[(\d+)\]", prompt, re.M)]
    return {"items": [{"index": i, "domain": "METRO", "also_relevant_to": [], "team_tags": [], "reason": "metro"} for i in idx]}


def _reconciler(prompt: str, schema, tools):
    decisions = []
    for block in prompt.split("### Candidate ")[1:]:
        idx = int(block.split(" ", 1)[0])
        neighbours = re.findall(r"^- ((?:METRO)-[A-Z]+-\d{4}) \[", block, re.M)
        stmt = re.search(r"Statement: (.*)", block).group(1)
        if neighbours and "NUMBERS DIFFER" in block and "upgraded when" in stmt:
            decisions.append({"candidate_index": idx, "action": "contradiction", "target_id": neighbours[0],
                              "winner": "existing" if "70%" in stmt else "candidate",
                              "authority_note": "Code and PF-2026-031 outrank an older Confluence page.",
                              "question": "Is the 70% threshold on the Confluence page stale?"})
        elif neighbours and "upgraded when" in stmt:
            decisions.append({"candidate_index": idx, "action": "duplicate", "target_id": neighbours[0]})
        else:
            decisions.append({"candidate_index": idx, "action": "new"})
    return {"decisions": decisions}


def _learner(prompt: str, schema, tools):
    m = re.search(r"(Q-METRO-\d{4})", prompt)
    win = re.search(r"80% entry is (METRO-RULE-\d{4})", prompt)
    return {"actions": [{"kind": "answer", "question_id": m.group(1) if m else None,
                         "answer": "80% is authoritative; the Confluence page is stale.",
                         "winner_entry_id": win.group(1) if win else None, "entry_ids": [],
                         "ruling": "For Metro GEA upgrades the 80% threshold in thresholds.yaml is authoritative.",
                         "ruling_scope": "METRO"}]}


def _distiller(prompt: str, schema, tools):
    items = []
    for block in prompt.split("### ")[1:]:
        qid = block.split(" ", 1)[0]
        answer = re.search(r"Answer by [^:]*: (.*)", block).group(1)
        if answer.lower().startswith("confirmed"):
            items.append({"question_id": qid, "action": "confirm"})
        elif answer.lower().startswith("duplicate"):
            items.append({"question_id": qid, "action": "none"})
        else:
            items.append({"question_id": qid, "action": "add", "type": "rule", "title": "Reviewer answer",
                          "statement": answer})
    return {"items": items}


@pytest.fixture()
def fake_llm() -> FakeLLM:
    return FakeLLM({
        "extractor": _extractor,
        "classifier": _classifier,
        "reconciler": _reconciler,
        "scribe": lambda p, s, t: {"summary": "Metro planning upgrades GEA cablelinks at 80% utilisation."},
        "publisher": lambda p, s, t: {"headline": "Metro thresholds", "highlights": ["One contradiction"]},
        "learner": _learner,
        "distiller": _distiller,
    })
