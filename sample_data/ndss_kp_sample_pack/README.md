# NDSS Knowledge Plane: Synthetic Multi-Source Test Pack (v1.0)

> **All content is synthetic.** Device names, numbers, people, contracts and decisions are made up.
> The pack copies the *format* of NDSS sources (PlanNet REST JSON, Sauron tables, Confluence PDF exports, Composer logs, and so on)
> so you can build and test ingestion against it before you connect to real systems.

## Domains → wiki pages
Metro · PoP · SuperCore · CDN · P&T · plus the cross-cutting pages Demand Forecast and NPA.
Mobile is out of scope (NSDS).

## Folder layout
| Folder | Source system it imitates | Data class |
|---|---|---|
| `01_plannet/` | PlanNet API (`/dcim/sites/`, `/dcim/nes/`, `/dcim/interfaces/`, `/dcim/interface-links/`, `/circuits/circuits/`, `/dcim/tgs/`) | Inventory |
| `02_sauron/` | Sauron tables (`group_sem_*`, `group_metro_topology_*`, `uk_metro_*`, `uk_cdn_*`, `group_run_id_mapping`) plus `_metadata_catalogue/` | Topology, actuals, forecasts |
| `03_metrics/` | SNMP daily peaks and 5-min samples, Netflow peer ports, BNG sessions, Kamara QoE, Grafana dashboard JSON | Metrics |
| `04_logs/` | Device syslog, Composer/Airflow uSDP task logs, Concourse CI, Night's Watch alerts, Spark incidents/changes | Logs & events |
| `05_models/` | uChronia forecast, uSDP requirements and upgrade plan, Dorset input/output, Fluent scenario table | Models |
| `06_confluence/` | Confluence page exports as PDF (21 pages) + `_space_index.json` | Knowledge |
| `07_repos/` | `usdp` planning code, thresholds, DAG, CI, git log; `dorset/templates.json` | Network logic |
| `08_business_logic/` | Finance subscriber forecast, unit costs and capex (xlsx), assumptions register, planning policy, contracts | Business logic |
| `09_work_tracking/` | Jira export | Work |
| `10_ground_truth/` | Storylines + eval questions. **Do not ingest.** Use these to score the agent | Evaluation |

`MANIFEST.json` lists every file with its source system, domains, size and row count, plus the **join keys** that link sources together.

## Planted cross-source storylines (for testing)
- **S1** CLBER Metro breach, plus a stale Confluence threshold (70%) that conflicts with the code and the decision log (80%).
- **S2** THLON PoP: TA uplift is late against its TG, the BNG is near its licence limit, and the N-1 test fails.
- **S3** INC0874412: BLLON CDN offload drop → Telia transit congestion → London QoE impact and a transit overage.
- **S4** SuperCore: the date a link is needed is earlier than the date of the refresh TG; Dorset needs a new line card.
- **S5** Forecast run versioning (412/413 approved; older runs superseded).
- **S6** PlanNet data-quality defects (NE without a site, duplicate interface-link).

## Regenerate
The generator scripts in `_generator/` are deterministic (seed 20261214). Run `common.py` first, then
`gen_data.py → gen_ops.py → gen_repos.py → gen_confluence.py → gen_docs.py`.
