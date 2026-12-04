"""
Feature logic for maintenance need prediction, shared by training
(train_maintenance.py) and prediction (predictor.py).

Unit: one snapshot per (equipment, day d), taken at the end of day d.
Label: 1 if a maintenance record starts within the next HORIZON days
       (d+1 .. d+HORIZON), else 0.
Daily inputs come from the SQL view v_maintenance_daily
(database/06_maintenance_features.sql); the "since last maintenance" and
rolling features are computed here.
"""

from datetime import timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

HORIZON = 7           # predict maintenance within the next 7 days
HISTORY_DAYS = 400    # history loaded to compute features for one snapshot day
NO_HISTORY_DAYS = 365 # value used when no earlier maintenance is in the history

CAT_COLS = ["CategoryID", "LocationID"]
NUM_COLS = ["days_since_maint", "has_prior_maint", "usage_since_maint", "res_since_maint",
            "usage_7d", "usage_30d", "maint_count_180d", "prev_gap_days"]


def load_daily(engine, start, end):
    """Rows of v_maintenance_daily for start <= CalDate <= end."""
    df = pd.read_sql(text("SELECT * FROM v_maintenance_daily "
                          "WHERE CalDate BETWEEN :s AND :e"),
                     engine, params=dict(s=start, e=end), parse_dates=["CalDate"])
    for c in ["used_hours", "res_count"]:
        df[c] = df[c].astype(float)
    for c in ["maint_start", "in_maintenance"]:
        df[c] = df[c].astype(int)
    return df.sort_values(["EquipmentID", "CalDate"]).reset_index(drop=True)


def _per_equipment(g):
    g = g.copy()
    day_no = (g["CalDate"] - g["CalDate"].iloc[0]).dt.days

    # Days since the equipment was last under maintenance (any day of it)
    last_maint = day_no.where(g["in_maintenance"] == 1).ffill()
    g["has_prior_maint"] = last_maint.notna().astype(int)
    g["days_since_maint"] = (day_no - last_maint).fillna(NO_HISTORY_DAYS)

    # Usage accumulated since the last maintenance started
    segment = g["maint_start"].cumsum()
    g["usage_since_maint"] = g.groupby(segment)["used_hours"].cumsum()
    g["res_since_maint"] = g.groupby(segment)["res_count"].cumsum()

    g["usage_7d"] = g["used_hours"].rolling(7, min_periods=1).sum()
    g["usage_30d"] = g["used_hours"].rolling(30, min_periods=1).sum()
    g["maint_count_180d"] = g["maint_start"].rolling(180, min_periods=1).sum()

    # Gap (days) between the two most recent maintenance starts so far
    starts = day_no.where(g["maint_start"] == 1)
    prev_start = starts.ffill()
    prev_prev = starts.shift(1).ffill().where(g["maint_start"] == 1).ffill()
    g["prev_gap_days"] = (prev_start - prev_prev).fillna(NO_HISTORY_DAYS)

    # Label: does a maintenance start in the next HORIZON days?
    future = g["maint_start"][::-1].rolling(HORIZON, min_periods=HORIZON).max()[::-1]
    g["label"] = future.shift(-1)   # days d+1 .. d+HORIZON
    return g


def add_features(daily, label_end=None):
    """daily: complete panel sorted by EquipmentID, CalDate.
    label_end: last day whose maintenance starts are known; labels needing
    later days become NaN."""
    out = pd.concat([_per_equipment(g) for _, g in daily.groupby("EquipmentID")],
                    ignore_index=True)
    if label_end is not None:
        too_late = out["CalDate"] + pd.Timedelta(days=HORIZON) > pd.Timestamp(label_end)
        out.loc[too_late, "label"] = np.nan
    for c in CAT_COLS:
        out[c] = out[c].astype(str)
    return out


def snapshot_frame(engine, as_of):
    """Feature rows (one per equipment) as of the end of day as_of."""
    daily = load_daily(engine, as_of - timedelta(days=HISTORY_DAYS), as_of)
    feats = add_features(daily)
    return feats[feats["CalDate"] == pd.Timestamp(as_of)].reset_index(drop=True)


def risk_level(prob, base_rate):
    if prob >= 2 * base_rate:
        return "High"
    return "Medium" if prob >= base_rate else "Low"
