"""Metro (GEA access/backhaul) upgrade rules. SYNTHETIC."""
from dataclasses import dataclass
from datetime import timedelta
import pandas as pd
from usdp.common.config import load_thresholds

RULE_ID = "MET-GEA-UTIL-80"

@dataclass
class UpgradeProposal:
    cablelink_reference: str
    exchange_code: str
    trigger_week: "date"
    trigger_utilisation: float
    action: str
    required_by: "date"
    rule_id: str = RULE_ID

def cablelink_utilisation(subs: pd.DataFrame, pa: pd.DataFrame, cl: pd.DataFrame) -> pd.DataFrame:
    """traffic = subs x peak_average (Mbps); utilisation = traffic / capacity_mbps.
    Mirrors the Sauron view uk_metro_forecast_gea_cablelink_utilisation_weekly_v."""
    t = subs.merge(pa, on=["_run_id", "btswitch_code", "_cablelink_id", "date_start"])
    t["traffic"] = t["subs"] * t["pa"]
    t = t.merge(cl[["_cablelink_id", "cablelink_reference", "exchange_code", "capacity_mbps"]], on="_cablelink_id")
    t["utilisation"] = t["traffic"] / t["capacity_mbps"]
    return t

def propose_upgrades(util: pd.DataFrame) -> list[UpgradeProposal]:
    th = load_thresholds()["metro"]
    out = []
    for ref, g in util.sort_values("date_start").groupby("cablelink_reference"):
        breach = g[g["utilisation"] >= th["gea_cablelink_util"]]   # 0.80 since v2.3 (was 0.70)
        if breach.empty:
            continue
        r = breach.iloc[0]
        # 20G+ links cannot be upgraded further -> add a new cablelink
        action = "ADD_GEA_CABLELINK" if r["capacity_mbps"] >= 20000 else "UPGRADE_10G_TO_20G"
        out.append(UpgradeProposal(ref, r["exchange_code"], r["date_start"], round(float(r["utilisation"]), 4), action,
                                   r["date_start"] - timedelta(weeks=th["lead_time_weeks"])))
    return out

def apply_migrations(util: pd.DataFrame, migrations: pd.DataFrame) -> pd.DataFrame:
    """Move in-flight customer migrations (uk_broadband_gea_customer_migrations, status != completed)
    from source to target cablelink before evaluating the rule."""
    pending = migrations[migrations["status"] != "completed"]
    delta = pending.groupby("to_gea_cablelink")["contribution_to_util"].sum()
    util = util.copy()
    util["utilisation"] += util["cablelink_reference"].map(delta).fillna(0)
    return util
