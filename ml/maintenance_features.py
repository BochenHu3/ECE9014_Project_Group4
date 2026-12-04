"""
Feature logic for maintenance need prediction, shared by training
(train_maintenance.py) and prediction (predictor.py).

All features are computed in SQL by the view v_maintenance_features
(database/06_maintenance_features.sql): one row per (day, equipment), as of the
end of that day. Label: 1 if a maintenance starts in the next HORIZON days.
Training reads a date range; the backend reads WHERE CalDate = CURDATE().
"""

import pandas as pd

HORIZON = 7  # predict maintenance within the next 7 days

CAT_COLS = ["CategoryID", "LocationID"]
NUM_COLS = ["days_since_maint", "has_prior_maint", "usage_since_maint", "res_since_maint",
            "usage_7d", "usage_30d", "maint_count_180d", "prev_gap_days"]


def prepare(rows):
    """DataFrame from view rows (DataFrame or list of dicts), typed for the model."""
    df = pd.DataFrame(rows).copy()
    missing = [c for c in CAT_COLS + NUM_COLS + ["EquipmentID"] if c not in df.columns]
    if missing:
        raise ValueError("missing columns from v_maintenance_features: %s" % missing)
    for c in NUM_COLS:
        df[c] = df[c].astype(float)
    for c in CAT_COLS:
        df[c] = df[c].astype(int).astype(str)
    return df


def risk_level(prob, base_rate):
    if prob >= 2 * base_rate:
        return "High"
    return "Medium" if prob >= base_rate else "Low"
