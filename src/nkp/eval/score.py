"""Score the wiki against the sample pack's ground truth.

Two measures:
* Question answering: each eval question is answered from the knowledge base
  only (retrieved entries), then judged against the expected answer by the LLM.
* Fact coverage (no LLM): for each planted storyline fact, the share of its
  identifiers and numbers that appear anywhere in the knowledge base.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from rapidfuzz import fuzz

from nkp.agents.schemas import EvalAnswer, EvalJudgement
from nkp.context import profile
from nkp.llm.base import LLM
from nkp.store.kb import KnowledgeStore

_TOKEN = re.compile(r"\b(?:[A-Z]{2,}[A-Z0-9-]*\d[A-Z0-9-]*|[a-z]+\d\.[a-z]{5}|\d{4}-\d{2}-\d{2}|\d+(?:\.\d+)?%?)\b")


def _kb_text(store: KnowledgeStore) -> str:
    parts = []
    for e in store.active():
        parts.append(f"{e.title} {e.statement} {' '.join(e.keys)} " + " ".join(ev.quote for ev in e.evidence))
    return "\n".join(parts)


def fact_coverage(store: KnowledgeStore, storylines: list[dict]) -> list[dict]:
    text = _kb_text(store)
    out = []
    for s in storylines:
        tokens = sorted({t for f in s["facts"] for t in _TOKEN.findall(f) if len(t) > 2})
        found = [t for t in tokens if t in text]
        out.append({"id": s["id"], "title": s["title"], "tokens": len(tokens), "found": len(found),
                    "coverage": round(len(found) / len(tokens), 2) if tokens else 0.0,
                    "missing": [t for t in tokens if t not in found][:15]})
    return out


def retrieve(store: KnowledgeStore, question: str, k: int = 15) -> list:
    keys = _TOKEN.findall(question)
    scored = []
    for e in store.active():
        s = fuzz.token_set_ratio(question, f"{e.title} {e.statement}") + 15 * len(set(keys) & set(e.keys))
        scored.append((s, e))
    scored.sort(key=lambda t: -t[0])
    return [e for _, e in scored[:k]]


async def evaluate(store: KnowledgeStore, llm: LLM | None, pack_dir: Path, out_dir: Path) -> dict:
    gt = pack_dir / "10_ground_truth"
    storylines = json.loads((gt / "storylines.json").read_text())["storylines"]
    questions = [json.loads(x) for x in (gt / "eval_questions.jsonl").read_text().splitlines() if x.strip()]
    coverage = fact_coverage(store, storylines)
    results = []
    if llm is not None:
        prof = profile("evaluator")
        for q in questions:
            ctx_entries = retrieve(store, q["question"])
            listing = "\n".join(f"- {e.id}: {e.title}. {e.statement}" for e in ctx_entries)
            try:
                ans = await llm.structured(agent="evaluator", system=prof["system"], schema=EvalAnswer,
                                           prompt=f"Question: {q['question']}\n\nKnowledge entries:\n{listing}")
                judge = await llm.structured(
                    agent="evaluator-judge", system=prof["judge_system"], schema=EvalJudgement,
                    prompt=f"Question: {q['question']}\nExpected: {q['expected_answer']}\nAnswer: {ans.answer}")
                results.append({**q, "answer": ans.answer, "cited": ans.cited_entry_ids,
                                "verdict": judge.verdict, "reason": judge.reason})
            except Exception as exc:
                results.append({**q, "answer": "", "cited": [], "verdict": "wrong", "reason": f"error: {exc}"})
    score = sum({"correct": 1.0, "partial": 0.5}.get(r["verdict"], 0.0) for r in results)
    summary = {
        "entries": len(store.active()),
        "qa_score": f"{score:g}/{len(results)}" if results else "not run (no LLM)",
        "fact_coverage": round(sum(c["coverage"] for c in coverage) / len(coverage), 2) if coverage else 0.0,
        "coverage": coverage,
        "questions": results,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "eval.json").write_text(json.dumps(summary, indent=1))
    (out_dir / "eval.md").write_text(to_markdown(summary))
    return summary


def to_markdown(s: dict) -> str:
    lines = ["# Knowledge plane evaluation", "",
             f"- Entries in the knowledge base: {s['entries']}",
             f"- Question answering: {s['qa_score']}",
             f"- Average storyline fact coverage: {s['fact_coverage']:.0%}", "",
             "| Storyline | Coverage | Missing identifiers |", "| --- | --- | --- |"]
    for c in s["coverage"]:
        lines.append(f"| {c['id']} {c['title']} | {c['coverage']:.0%} ({c['found']}/{c['tokens']}) | {', '.join(c['missing'][:8])} |")
    if s["questions"]:
        lines += ["", "| Q | Verdict | Question | Answer |", "| --- | --- | --- | --- |"]
        for r in s["questions"]:
            lines.append(f"| {r['qid']} | {r['verdict']} | {r['question']} | {r['answer'][:200]} |")
    return "\n".join(lines) + "\n"
