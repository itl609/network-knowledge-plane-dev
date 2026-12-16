# usdp - Unified Strategic Domain Planning (SYNTHETIC TEST REPO)

Weekly pipeline (Cloud Composer DAG `usdp_uk_weekly`) that turns the uChronia forecast into
per-domain capacity requirements and an upgrade plan.

```
extract_plannet -> uchronia_forecast -> metro_gea_planning -> pop_planning
                                     -> supercore_planning (Fluent) -> cdn_planning -> pnt_planning
                                     -> dorset_port_allocation -> publish (Sauron + PlanNet wrapper)
```

| Domain | Module | Main rule ids |
|---|---|---|
| Metro | `usdp/domains/metro/upgrade_rules.py` | MET-GEA-UTIL-80, MET-MA-UPLINK-75 |
| PoP | `usdp/domains/pop/planning.py` | POP-LINK-75, POP-BNG-85, POP-N1 |
| SuperCore | `usdp/domains/supercore/fluent_adapter.py` | SC-LINK-70, SC-SRLG-N1 |
| CDN | `usdp/domains/cdn/cache_sizing.py` | CDN-OFFLOAD-088, CDN-AGG-75 |
| P&T | `usdp/domains/pnt/failover_matrix.py` | PNT-PORT-70, PNT-SPILL-90 |

Thresholds are loaded from `config/thresholds.yaml`, which must match `planning_policy_2026.json`.
