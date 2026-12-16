"""PoP planning: TA/BNG/PR. SYNTHETIC."""
import networkx as nx
from usdp.common.config import load_thresholds

def aggregate_metro_to_ta(metro_traffic, topology_edges):
    """Each MA homes dual to ta0/ta1 at its parent PoP (group_metro_topology_edge).
    Demand is split 50/50 in normal state."""
    ...

def bng_requirement(sessions_forecast):
    th = load_thresholds()["pop"]["bng_session_util"]          # 0.85
    return sessions_forecast[sessions_forecast.session_util >= th]  # -> ADD_BNG_OR_LICENCE

def n_minus_1(graph: nx.Graph, site: str) -> dict:
    """Fail each TA at `site`; all load moves to the surviving TA->PR path.
    Post-failure util must stay <= 1.0 (rule POP-N1)."""
    results = {}
    for failed in [n for n in graph if n.startswith("ta") and n.endswith(site)]:
        g = graph.copy(); g.remove_node(failed)
        for u, v, d in g.edges(data=True):
            if u.startswith("ta") and v.startswith("pr"):
                results[(failed, u, v)] = (d["load"] + graph.nodes[failed]["load"]) / d["capacity"]
    return results
