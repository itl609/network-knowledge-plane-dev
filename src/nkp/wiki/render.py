"""Render the knowledge store into an Obsidian vault with OKF frontmatter.

Rendering is deterministic: the same entries always give the same bytes. A
run therefore only changes the lines of entries it actually touched, which is
what makes each pull request a small, reviewable update instead of a rewrite.

Vault layout (the wiki repo root):

    index.md               OKF index: domains, counts, open questions
    log.md                 OKF log: one dated line per run, newest first
    domains/<CODE>.md      one page per domain + SHARED
    sources.md             source systems and how their data is classed
    kb/*.jsonl             machine-readable twin (written by the store)
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path

import yaml

from nkp.domains import ALL_SCOPES, DOMAINS, SHARED, domain_title
from nkp.models import EntryStatus, KnowledgeEntry, RunReport
from nkp.store.kb import KnowledgeStore

SECTIONS: list[tuple[str, tuple[str, ...]]] = [
    ("Key facts and relationships", ("fact", "relationship")),
    ("Rules, thresholds and policies", ("rule",)),
    ("Work practices and procedures", ("practice",)),
    ("Decisions", ("decision",)),
    ("Data sources and definitions", ("definition",)),
    ("Incidents and lessons", ("lesson",)),
    ("Known issues and data quality", ("issue",)),
]

GENERATOR = "nkp/0.1"


def _iso(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ") if dt else ""


def _frontmatter(data: dict) -> str:
    return "---\n" + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=1000).strip() + "\n---\n"


def _link(entry_id: str, store: KnowledgeStore) -> str:
    e = store.entries.get(entry_id)
    page = e.domain if e else entry_id.split("-")[0]
    return f"[[{page}#^{entry_id}|{entry_id}]]"


def _quote(q: str, n: int = 220) -> str:
    q = " ".join(q.split())
    return q if len(q) <= n else q[: n - 1] + "…"


def render_entry(e: KnowledgeEntry, store: KnowledgeStore) -> list[str]:
    lines = [f"### {e.id} · {e.title}", "", f"{e.statement} ^{e.id}", ""]
    meta = [f"**Status:** {e.status.value}", f"**Confidence:** {e.confidence:.2f}", e.nature]
    if e.valid_from:
        meta.append(f"**Since:** {e.valid_from}")
    lines.append("- " + " · ".join(meta))
    if e.also_relevant_to:
        lines.append("- **Also relevant to:** " + ", ".join(f"[[{d}]]" for d in e.also_relevant_to))
    if e.keys:
        lines.append("- **Keys:** " + ", ".join(f"`{k}`" for k in e.keys))
    if e.tags:
        lines.append("- **Tags:** " + " ".join(f"#{t.replace(' ', '-')}" for t in e.tags))
    if e.supersedes:
        lines.append("- **Supersedes:** " + ", ".join(_link(i, store) for i in e.supersedes))
    if e.contradicts:
        lines.append("- **Contradicts:** " + ", ".join(_link(i, store) for i in e.contradicts))
    if e.authority_note:
        lines.append(f"- **Authority:** {e.authority_note}")
    if e.verified_by:
        lines.append("- **Verified by:** " + "; ".join(e.verified_by))
    lines.append("- **Sources:**")
    for ev in e.evidence[:6]:
        name = ev.title or ev.location.split("/")[-1]
        target = f"[{ev.source_system}: {name}]({ev.location})" if ev.location.startswith("http") \
            else f"{ev.source_system}: {name} (`{ev.location}`)"
        lines.append(f"    - {target}" + (f" — “{_quote(ev.quote)}”" if ev.quote else ""))
    if len(e.evidence) > 6:
        lines.append(f"    - and {len(e.evidence) - 6} more in `kb/{e.domain}.jsonl`")
    lines.append("")
    return lines


def render_domain(domain: str, store: KnowledgeStore) -> str:
    entries = [e for e in store.entries.values() if e.domain == domain]
    live = sorted([e for e in entries if e.status in (EntryStatus.PROPOSED, EntryStatus.APPROVED, EntryStatus.DISPUTED)],
                  key=lambda e: e.id)
    superseded = sorted([e for e in entries if e.status == EntryStatus.SUPERSEDED], key=lambda e: e.id)
    questions = sorted(store.open_questions(domain), key=lambda q: q.id)
    disputed = [e for e in live if e.status == EntryStatus.DISPUTED]
    last = max((e.updated_at for e in entries), default=None)

    fm = {
        "type": "domain",
        "title": domain_title(domain),
        "description": f"Reviewed knowledge for the {domain} domain: facts, rules, practices, decisions, issues.",
        "domain": domain,
        "tags": [f"domain/{domain}"],
        "status": "stable" if live and all(e.status == EntryStatus.APPROVED for e in live) else "draft",
        "entry_count": len(live),
        "open_questions": len(questions),
        "generated": {"by": GENERATOR, "at": _iso(last)},
        "sources": [{"resource": "kb/" + domain + ".jsonl", "title": "Machine-readable entries"}],
    }
    out = [_frontmatter(fm), f"# {domain} · {domain_title(domain)}", ""]
    meta = store.meta.get(domain)
    if meta and meta.summary:
        out += ["> [!summary]", *[f"> {line}" for line in meta.summary.splitlines()], ""]
    elif not live:
        out += ["> [!note]", "> No knowledge extracted for this domain yet. Entries appear here when sources about it arrive.", ""]

    by_type: dict[str, list[KnowledgeEntry]] = defaultdict(list)
    for e in live:
        by_type[e.type].append(e)
    for heading, types in SECTIONS:
        section = [e for t in types for e in by_type.get(t, [])]
        section.sort(key=lambda e: e.id)
        out += [f"## {heading}", ""]
        if not section:
            out += ["_None yet._", ""]
            continue
        for e in section:
            out += render_entry(e, store)

    out += ["## Contradictions under review", ""]
    if disputed:
        seen: set[frozenset] = set()
        for e in disputed:
            for other in e.contradicts or [""]:
                pair = frozenset((e.id, other))
                if pair in seen:
                    continue
                seen.add(pair)
                o = store.entries.get(other)
                line = f"- {_link(e.id, store)} conflicts with {_link(other, store) if o else 'another entry'}."
                for x in (e, o):
                    if x is not None and x.authority_note:
                        line += f" {x.id}: {x.authority_note}"
                out.append(line)
        out.append("")
    else:
        out += ["_None._", ""]

    out += ["## Open questions for reviewers", ""]
    if questions:
        for q in questions:
            refs = f" (about {', '.join(_link(i, store) for i in q.entry_ids)})" if q.entry_ids else ""
            out.append(f"- **{q.id}**: {q.question}{refs}")
        out.append("")
    else:
        out += ["_None._", ""]

    answered = sorted((q for q in store.questions.values() if q.domain == domain and q.status == "answered"),
                      key=lambda q: q.id)
    if answered:
        out += ["## Answered questions", ""]
        for q in answered:
            made = f" → {', '.join(_link(i, store) for i in q.knowledge_ids)}" if q.knowledge_ids else ""
            out += [f"- **{q.id}**: {q.question}",
                    f"    - **Answer** ({q.answered_by or 'reviewer'}): {q.answer or '_no text recorded_'}{made}"]
        out.append("")

    rejected = sorted((e for e in entries if e.status == EntryStatus.REJECTED), key=lambda e: e.id)
    if rejected:
        out += ["## Rejected by reviewers", "", "Kept so the agents do not propose them again.", ""]
        out += [f"- ~~{e.id} · {e.title}~~" + (f" ({'; '.join(e.verified_by)})" if e.verified_by else "")
                for e in rejected]
        out.append("")

    rulings = sorted((r for r in store.rulings.values() if r.scope == domain and not r.question_id),
                     key=lambda r: r.id)
    if rulings:
        out += ["## Reviewer rulings", "", "Rules the agents follow in every run.", ""]
        out += [f"- **{r.id}**: {r.text} _({r.source})_" for r in rulings]
        out.append("")

    if superseded:
        out += ["## Superseded", ""]
        for e in superseded:
            by = f" by {_link(e.superseded_by, store)}" if e.superseded_by else ""
            out.append(f"- ~~{e.id} · {e.title}~~ superseded{by}. ^{e.id}")
        out.append("")

    runs = sorted({r for e in entries for r in (e.first_run, e.last_run) if r}, reverse=True)[:15]
    out += ["## Change log", ""]
    if runs:
        for r in runs:
            added = sorted(e.id for e in entries if e.first_run == r)
            changed = sorted(e.id for e in entries if e.last_run == r and e.first_run != r)
            parts = []
            if added:
                parts.append(f"added {len(added)}")
            if changed:
                parts.append(f"updated {len(changed)}")
            out.append(f"- `{r}`: " + ", ".join(parts))
        out.append("")
    else:
        out += ["_No runs yet._", ""]
    return "\n".join(out).rstrip() + "\n"


def render_index(store: KnowledgeStore) -> str:
    rows = ["| Domain | Scope | Entries | Approved | Disputed | Open questions |",
            "| --- | --- | --- | --- | --- | --- |"]
    for d in ALL_SCOPES:
        live = store.active(d)
        rows.append(
            f"| [[{d}]] | {domain_title(d)} | {len(live)} | "
            f"{sum(e.status == EntryStatus.APPROVED for e in live)} | "
            f"{sum(e.status == EntryStatus.DISPUTED for e in live)} | {len(store.open_questions(d))} |"
        )
    total_q = len(store.open_questions())
    return "\n".join([
        "---", 'okf_version: "0.2"', "---",
        "# NDSS Network Knowledge Plane", "",
        "Knowledge extracted by the scheduled agent loop and reviewed through pull requests. "
        "Each domain page lists facts, rules, practices, decisions, data definitions, lessons and issues, "
        "each with sources, confidence and review status.", "",
        *rows, "",
        f"Open questions across all domains: **{total_q}**. Answer them in the open pull request.", "",
        "- [[log]]: what each run changed",
        "- [[sources]]: source systems the agents read",
        "- `kb/`: the same knowledge as JSON lines, for other agents",
        "",
    ])


def render_log(existing: str, report: RunReport) -> str:
    header = "# Run log\n"
    body = existing.split("\n", 1)[1] if existing.startswith("# Run log") else ""
    date = report.started_at.strftime("%Y-%m-%d")
    line = (f"- `{report.run_id}`: {report.items_changed} changed source items, {len(report.added)} added, "
            f"{len(report.updated)} updated, {len(report.merged)} merged duplicates, "
            f"{len(report.contradictions)} contradictions, {len(report.questions)} new questions, "
            f"{len(report.rulings_applied)} reviewer actions applied"
            + (f", PR {report.pr_url}" if report.pr_url else ""))
    blocks = body.strip().split("\n## ")
    blocks = [b if b.startswith("## ") else "## " + b for b in blocks if b.strip()]
    if blocks and blocks[0].startswith(f"## {date}"):
        first = blocks[0].split("\n", 1)
        blocks[0] = f"{first[0]}\n\n{line}\n" + (first[1].strip("\n") if len(first) > 1 else "")
    else:
        blocks.insert(0, f"## {date}\n\n{line}")
    return header + "\n" + "\n\n".join(b.strip() for b in blocks) + "\n"


def render_sources(sources_extra: dict, systems: dict[str, int]) -> str:
    lines = ["---", "type: reference", "title: Source systems", "description: Systems the agents read and how items are counted", "---",
             "# Source systems", "",
             "| System | Items seen in the last run |", "| --- | --- |"]
    for s, n in sorted(systems.items()):
        lines.append(f"| {s} | {n} |")
    lines += ["", "## Join keys", "", "Identifiers that link the same object across systems:", ""]
    for k, v in (sources_extra.get("join_keys") or {}).items():
        lines.append(f"- **{k}**: {v}")
    return "\n".join(lines) + "\n"


README = """# NDSS Network Knowledge Plane (wiki)

This repository is written by the knowledge-plane agents and reviewed by people.
Open it as an Obsidian vault, or read it on GitHub.

- `domains/<CODE>.md`: one page per domain (METRO, CDN, SC, POP, PNT, MOBILE) plus SHARED.
- `kb/*.jsonl`: the same entries as JSON lines, for other agents.
- `index.md`, `log.md`, `sources.md`: generated navigation.
- `.nkp/`: agent state and memory. Do not edit by hand.

## How to review a knowledge pull request

1. Read the contradictions and questions in the PR description first.
2. Answer a question in a PR comment that starts with its id, for example
   `Q-METRO-0002: 80% is correct, the Confluence page is stale.`
3. Approve or reject entries by id: `approve METRO-RULE-0003` or `reject CDN-FACT-0010: not true any more`.
4. State a general rule the agents should follow next time: `ruling: thresholds in thresholds.yaml win over Confluence.`
5. Merge the PR. Merged entries become `approved` on the next run, and your answers become rulings the agents remember.
"""


def write_vault(root: Path, store: KnowledgeStore, report: RunReport, sources_extra: dict,
                systems: dict[str, int]) -> list[str]:
    root = Path(root)
    (root / "domains").mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for d in ALL_SCOPES:
        p = root / "domains" / f"{d}.md"
        p.write_text(render_domain(d, store))
        written.append(str(p.relative_to(root)))
    (root / "index.md").write_text(render_index(store))
    log_path = root / "log.md"
    log_path.write_text(render_log(log_path.read_text() if log_path.exists() else "", report))
    (root / "sources.md").write_text(render_sources(sources_extra, systems))
    readme = root / "README.md"
    if not readme.exists() or readme.read_text().strip() in {"# network-knowledge-plane\nAgentic AI knowledge layer for network resources", ""} \
            or "written by the knowledge-plane agents" not in readme.read_text():
        readme.write_text(README)
    obsidian = root / ".obsidian" / "app.json"
    if not obsidian.exists():
        obsidian.parent.mkdir(parents=True, exist_ok=True)
        obsidian.write_text('{\n  "userIgnoreFilters": [".nkp/", "kb/"]\n}\n')
    return written


__all__ = ["write_vault", "render_domain", "render_index", "render_log", "DOMAINS", "SHARED"]
