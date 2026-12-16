"""SuperCore: builds the Fluent plan file from PlanNet snapshot + scenario table. SYNTHETIC."""
SCENARIO_TABLE = "05_models/fluent/fluent_scenario_table_run412.csv"

def build_plan(plannet_snapshot, scenario):
    """Planned devices (status=planned, e.g. sc2.thlon) are only added from their TG date.
    SR-TE colouring v2 steers SkyCDN IPv6 to selected exits (see Confluence SC-ROUTING page)."""
    ...

def srlg_n_minus_1(plan):
    """Fail each SRLG; post-failure util <= 1.0 and steady-state <= 0.70 (SC-LINK-70)."""
    ...
