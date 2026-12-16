"""Thin client for Sauron (Django REST). SYNTHETIC - no real endpoint."""
import os, requests
BASE = os.getenv("SAURON_URL", "https://sauron.example-test.local/api")
def get_table(name, **filters):
    r = requests.get(f"{BASE}/{name}/", params=filters, headers={"Authorization": f"Token {os.getenv('SAURON_TOKEN','')}"}, timeout=60)
    r.raise_for_status(); return r.json()["results"]
