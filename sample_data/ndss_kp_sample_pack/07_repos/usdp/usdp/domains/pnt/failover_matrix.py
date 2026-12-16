"""P&T: peer port forecasts and failover spill. SYNTHETIC."""
FAILOVER = {
    # if PNI lost -> traffic spills to these transit ports in order
    "Netflix": ["Telia Carrier", "Lumen"],
    "Google": ["Lumen", "Telia Carrier"],
    "Meta": ["Telia Carrier", "Vodafone Transit"],
    "Amazon": ["Lumen", "Vodafone Transit"],
    "SkyCDN-origin": ["Telia Carrier"],   # origin fetch when cache offload drops
}

def spill_check(peer_ports, lost, extra_gbps, max_util=0.90):
    """PNT-SPILL-90: after spill, receiving transit port util must be <= 0.90."""
    ...

def overage(p95_billing_gbps, commit_gbps, price_per_mbps):
    return max(0.0, p95_billing_gbps - commit_gbps) * 1000 * price_per_mbps
