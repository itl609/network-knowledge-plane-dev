# NDSS Network Knowledge Plane (agents)

A scheduled, multi-agent loop that reads network and business sources, extracts
knowledge (facts, relationships, rules, work practices, decisions, definitions,
lessons, issues), classifies it by domain, reconciles it with what is already
known, and proposes every change as **one pull request** on the wiki repo
[`network-knowledge-plane`](https://github.com/ismailtacine11/network-knowledge-plane)
for human review. Reviewer answers on that PR are learned by the next run.

It is not a chatbot. It runs on a schedule (GitHub Actions) and only changes what
new data justifies.

> All data in `sample_data/` is synthetic (the NDSS Knowledge Plane sample pack).

## How it fits together

```mermaid
flowchart LR
  subgraph Sources
    S1[Confluence] & S2[PlanNet] & S3[Sauron / BigQuery] & S4[Jira, ITSM, logs, repos, business files]
  end
  Sources -->|connectors| ING[Ingestion layer<br/>parsers, DuckDB catalogue, full-text index]
  ING --> LOOP
  subgraph LOOP[Agentic loop - LangGraph]
    L[Learner] --> SC[Scout] --> P[Profiler] --> E[Extractor] --> C[Classifier] --> R[Reconciler] --> W[Scribe] --> PUB[Publisher]
  end
  LOOP <-->|Copilot SDK| LLM[(Copilot)]
  LOOP <--> MEM[(Memory banks<br/>git files or Hindsight)]
  PUB -->|branch + PR| WIKI[Wiki repo<br/>Obsidian vault + kb/*.jsonl]
  WIKI -->|reviewer comments, merges| L
  WIKI -->|nkp mcp| CONSUMERS[Other agents]
```

| Agent | Job | LLM |
| --- | --- | --- |
| Learner | Reads the knowledge PRs: merged entries become `approved`; reviewer comments become answers, approvals, rejections, corrections and rulings | heavy |
| Scout | Runs every connector, hashes items, passes on only new or changed ones | none |
| Profiler | Registers tables in DuckDB and profiles them; indexes documents, code and logs | none |
| Extractor | Drafts entries with evidence from each changed item; can query tables and search other sources | heavy |
| Classifier | One primary domain per entry, related domains, team tags (`team:NPA`, `team:FCST`) | light |
| Reconciler | New, duplicate, update, contradiction, supersede or reject, using the authority order and reviewer rulings; raises questions | heavy |
| Scribe | Refreshes changed domain summaries and renders the vault deterministically | light |
| Publisher | Saves state, commits, opens or updates the single knowledge PR | light |

Agent prompts and roles are profile files in [`src/nkp/agents/profiles/`](src/nkp/agents/profiles/),
the equivalent of Hermes profiles: versioned and reviewed like code.

### Domains

`METRO`, `CDN`, `SC` (SuperCore), `POP`, `PNT` (Peering and Transit), `MOBILE`, plus
`SHARED` for knowledge that applies to every domain. NPA and Demand Forecast are teams,
not domains: their knowledge goes to the domain it affects, tagged `team:NPA` or `team:FCST`.
`MOBILE` has a page even though the sample pack has no Mobile data yet.

### What the wiki repo contains

| Path | What |
| --- | --- |
| `domains/<CODE>.md` | One page per domain. OKF frontmatter, Obsidian block ids (`^METRO-RULE-0007`), fixed sections: facts and relationships, rules, practices, decisions, data sources and definitions, incidents and lessons, known issues, contradictions, open questions, superseded, change log |
| `kb/<CODE>.jsonl` | The same entries as JSON lines, for other agents |
| `kb/questions.jsonl`, `kb/rulings.jsonl` | Reviewer questions and the rulings learned from answers |
| `index.md`, `log.md`, `sources.md` | Generated navigation (OKF reserved `index.md` and `log.md`) |
| `.nkp/state/`, `.nkp/memory/` | Source hashes, run history, agent memory banks |

Everything the agents know lives in git, so a stateless Actions runner continues exactly
where the last run stopped, and reviewers can see what the agents remember.

### Authority order (how contradictions are judged)

1. Reviewer rulings
2. Code and configuration in company repos
3. Decision logs and dated forum decisions
4. The most recently modified Confluence page or business document
5. Inference from data, metrics or logs

Both sides of a contradiction stay on the page, marked `disputed`, with the agent's view
and a question for the reviewer, until a reviewer settles it.

## Running it

### On GitHub Actions (the schedule)

[`.github/workflows/knowledge-run.yml`](.github/workflows/knowledge-run.yml) runs weekly
(Mondays 06:00 UTC) and on demand. Secrets in this repo:

| Secret | What it is |
| --- | --- |
| `NKP_WIKI_TOKEN` (required) | A fine-grained token with **Contents** and **Pull requests** read/write on `network-knowledge-plane` (the wiki repo). |
| `COPILOT_GITHUB_TOKEN` (recommended) | A token from your Copilot-licensed account for the Copilot SDK. Without it the workflow tries the built-in Actions token with `copilot-requests: write`, which GitHub documents for organization repos; a personal repo may need this secret. |

Optional repository variables `NKP_MODEL_HEAVY` and `NKP_MODEL_LIGHT` pick Copilot models
(default `auto`). Each run uploads its logs, run report and evaluation as an artifact.

### Locally

```bash
pip install -e ".[dev]"
git clone https://github.com/ismailtacine11/network-knowledge-plane ../network-knowledge-plane
# sign in to Copilot once (Copilot CLI) or export COPILOT_GITHUB_TOKEN
export NKP_GITHUB_TOKEN=...            # only needed to push and open the PR
nkp run                                 # one loop
nkp run --no-publish                    # write and commit locally, no push or PR
nkp ingest                              # preview what the ingestion layer sees (no LLM)
nkp eval                                # score the wiki against the pack's ground truth
nkp eval --no-llm                       # fact coverage only
nkp mcp                                 # serve the knowledge base over MCP
nkp graph                               # print the agent graph (Mermaid)
pytest -q                               # offline tests with a fake LLM
```

Settings are in [`nkp.yaml`](nkp.yaml); environment variables `NKP_*` override them.

## Demo script

1. **Run 1 (cold start).** Actions → knowledge-run → Run workflow with
   `exclude` = `06_confluence/GNDSAS-BB-DOC-MET Planning Rules*`.
   The PR creates the domain pages and asks its first questions.
2. **Review.** Answer a question in a PR comment (`Q-METRO-0001: ...`), approve or reject an
   entry by id, then merge.
3. **Run 2 (new data arrives).** Run the workflow with `exclude` empty. Only the held-back
   page is processed. The PR shows the 70% (Confluence) versus 80% (code and PF-2026-031)
   contradiction with evidence from both sides, and your earlier answers are now rulings.
4. **Score.** The run artifact holds `eval.md`; `nkp eval` (with Copilot) also answers the
   pack's 14 evaluation questions from the wiki only.

## Moving from sample data to real connectors

The agents never see a source system, only `SourceItem`s. [`sources.yaml`](sources.yaml)
maps each sample-pack folder to the system it imitates. To connect a real system, add a
connector class and swap its entry; see [docs/connectors.md](docs/connectors.md).

## Memory

The default memory backend writes per-agent banks to `.nkp/memory/*.jsonl` in the wiki repo
(works on stateless runners). Set `memory_backend: hindsight` and `hindsight_url` to use a
[Hindsight](https://github.com/vectorize-io/hindsight) server with
`HINDSIGHT_API_LLM_PROVIDER=github-copilot`, so memory extraction also stays on Copilot.
Git files are always kept as a mirror.

## Layout

```
src/nkp/
  connectors/   connector contract + file-drop connector (sample pack)
  ingestion/    parsers by format, DuckDB catalogue, full-text index
  llm/          Copilot SDK provider, replay and fake providers
  memory/       git-file and Hindsight memory banks
  store/        knowledge store (kb/*.jsonl in the wiki repo)
  agents/       the eight agents, their schemas, tools and profiles
  wiki/         vault renderer and PR description
  github/       REST client and git operations
  eval/         scoring against the sample pack ground truth
  graph.py      LangGraph flow
  runner.py     one scheduled run
  mcp_server.py knowledge over MCP for other agents
```
