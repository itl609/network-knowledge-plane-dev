# Adding a real connector

Every connector produces the same thing: `ItemRef`s it can list, and `RawItem`s (bytes plus
metadata) it can fetch. Parsing, profiling, extraction and the wiki do not change.

## 1. Write the connector

```python
# src/nkp/connectors/confluence.py
import os
from datetime import datetime
import httpx
from nkp.connectors.base import register
from nkp.models import ItemRef, RawItem

@register("confluence")
class ConfluenceConnector:
    def __init__(self, spec, base_dir):
        self.name = spec["name"]
        self.base = spec["base_url"]
        self.space = spec["space"]
        self.http = httpx.Client(headers={"Authorization": f"Bearer {os.environ[spec['token_env']]}"})

    def discover(self, since: datetime | None = None):
        cql = f'space="{self.space}" and type=page' + (f' and lastmodified > "{since:%Y-%m-%d}"' if since else "")
        for page in self.http.get(f"{self.base}/rest/api/content/search", params={"cql": cql}).json()["results"]:
            yield ItemRef(connector=self.name, item_id=page["id"], source_system="Confluence",
                          data_class="document", format="md", location=f"{self.base}{page['_links']['webui']}",
                          metadata={"index": {"title": page["title"], "last_modified": page["version"]["when"]}})

    def fetch(self, ref: ItemRef) -> RawItem:
        body = self.http.get(f"{self.base}/rest/api/content/{ref.item_id}",
                             params={"expand": "body.storage"}).json()["body"]["storage"]["value"]
        return RawItem(ref=ref, content=body.encode())
```

Import it in `build_connectors` (or anywhere before it runs) so it registers.

## 2. Swap it in `sources.yaml`

```yaml
connectors:
  - name: confluence
    type: confluence
    base_url: https://<your-site>.atlassian.net/wiki
    space: GNDSAS
    token_env: CONFLUENCE_TOKEN      # secret comes from the environment
  - name: sample_pack
    type: filedrop
    ...
    mappings:
      # delete the 06_confluence mapping: the real connector owns Confluence now
```

## Notes per system

| System | Data class | Tip |
| --- | --- | --- |
| Confluence | document | Use `lastmodified` in CQL for incremental discovery; keep `title`, `last_modified`, `version` in `metadata.index` so the Reconciler can judge freshness. |
| PlanNet | table | Page through `/dcim/...` and emit one item per endpoint as JSON; the parser picks the `results` list. |
| Sauron / BigQuery | table | Emit one item per table with a bounded `SELECT` (or aggregated view) as CSV, and put the table's catalogue entry in `metadata.catalogue`. For very large tables, register the remote table in the catalogue instead of copying rows (Trino/BigQuery `Catalog` implementation). |
| Jira | table | JQL `updated >= -7d`; one item per project as CSV with summary and description columns. |
| GitHub repos | code | One item per file of interest (configs, DAGs, planning code); `git log` as a `txt` item. |
| Logs | log | One item per source and time window; the parser keeps templates and warnings, not every line. |
| Tacit knowledge | n/a | Comes in through reviewer answers on PRs, which become rulings. |

The change detector hashes the fetched bytes, so a connector only has to return the same
bytes for unchanged content to avoid reprocessing.
