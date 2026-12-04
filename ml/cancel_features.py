"""
Feature logic for cancellation prediction, shared by training (train_cancel.py)
and prediction (predictor.py) so both compute features exactly the same way.

Raw features come from the SQL view v_cancel_features (database/04_cancel_features.sql).
For a booking that is not in the database yet, queries.CANCEL_NEW_BOOKING returns
the same raw columns.
"""

import os
import sys

import numpy as np
import pandas as pd
from sqlalchemy import text

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate_data import period  # academic calendar phase (known to the admins)

PRIOR_WEIGHT = 5  # pseudo-observations for smoothing a user's cancel rate

CAT_COLS = ["Role", "CategoryID", "LocationID", "dow", "hour_bucket", "phase"]
NUM_COLS = ["log_days_since_register", "is_new_user", "start_hour", "duration_h",
            "log_prev_resolved", "smoothed_cancel_rate", "log_days_since_prev", "is_first_res",
            "res_last_30d"]


def load_view(engine, where="", params=None):
    """Rows of v_cancel_features, optionally filtered (where uses bind params)."""
    sql = "SELECT * FROM v_cancel_features" + (" WHERE " + where if where else "")
    df = pd.read_sql(text(sql), engine, params=params or {}, parse_dates=["StartTime"])
    return df.sort_values(["StartTime", "ReservationID"]).reset_index(drop=True)


def add_features(df, base_rate):
    """Model-side features. base_rate must come from training data only."""
    out = pd.DataFrame(df).copy()
    # Rows may come from PyMySQL (Decimal / int / None) or pandas
    for c in ["days_since_register", "start_hour", "duration_h", "prev_resolved",
              "prev_cancelled", "days_since_prev_res", "res_last_30d"]:
        out[c] = pd.to_numeric(out[c], errors="coerce").astype(float)
    out["StartTime"] = pd.to_datetime(out["StartTime"])
    out["log_days_since_register"] = np.log1p(out["days_since_register"].clip(lower=0))
    out["is_new_user"] = (out["days_since_register"] < 45).astype(int)
    out["log_prev_resolved"] = np.log1p(out["prev_resolved"].astype(float))
    # Bayesian-smoothed history: new users start at the population rate
    out["smoothed_cancel_rate"] = ((out["prev_cancelled"].astype(float) + PRIOR_WEIGHT * base_rate)
                                   / (out["prev_resolved"].astype(float) + PRIOR_WEIGHT))
    out["is_first_res"] = out["days_since_prev_res"].isna().astype(int)
    out["log_days_since_prev"] = np.log1p(out["days_since_prev_res"].astype(float).fillna(365))
    out["hour_bucket"] = pd.cut(out["start_hour"], [-1, 9, 17, 24],
                                labels=["morning", "day", "evening"]).astype(str)
    out["phase"] = pd.to_datetime(out["StartTime"]).dt.date.map(period)
    for c in ["CategoryID", "LocationID", "dow"]:
        out[c] = out[c].astype(str)
    return out


def risk_level(prob, base_rate):
    """Risk band relative to the average cancel rate."""
    if prob >= 1.5 * base_rate:
        return "High"
    return "Medium" if prob >= base_rate else "Low"
