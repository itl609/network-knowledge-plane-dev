"""CDN cache & aggregation sizing. SYNTHETIC."""
from usdp.common.config import load_thresholds

def required_cache_egress(viewers_peak, bitrate_mbps, offload=None):
    th = load_thresholds()["cdn"]
    offload = offload or th["offload_target"]          # 0.88
    egress = viewers_peak * bitrate_mbps / 1000        # Gbps
    origin = egress * (1 - offload)                    # spills to SuperCore / PNT
    return egress, origin

def drop_anomalies(df):
    """Days with offload < anomaly_offload_floor (0.65) are excluded from trend fitting
    (e.g. BLLON 2026-11-21..23, INC0874412)."""
    floor = load_thresholds()["cdn"]["anomaly_offload_floor"]
    return df[df.cache_hit_ratio >= floor]
