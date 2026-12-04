"""
Feature logic for daily demand forecasting, shared by training (train_demand.py)
and prediction (predictor.py).

Target: completed reservation hours per (day, equipment category), from the SQL
view v_demand_daily (database/05_demand_features.sql).

Every history feature is lagged by at least HORIZON (7) days, so one model can
forecast any of the next 7 days using only data before the forecast start date.
"""

import os
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import text

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from generate_data import period  # academic calendar phase (known in advance)

HORIZON = 7          # max days ahead; all lags >= HORIZON
HISTORY_DAYS = 45    # history needed to build features for one forecast window

CAT_COLS = ["CategoryID", "dow", "phase"]
NUM_COLS = ["lag7", "lag14", "lag21", "lag28", "same_weekday_mean", "roll7", "roll28",
            "n_equipment", "is_weekend", "capacity_hours"]


def opening_hours(d):
    """Makerspace opening hours per day (closed over winter break)."""
    if period(d) == "closed":
        return 0
    return 8 if d.weekday() >= 5 else 14  # weekend 10-18, weekday 08-22


def load_daily(engine, start, end):
    """Rows of v_demand_daily for start <= CalDate <= end."""
    df = pd.read_sql(text("SELECT * FROM v_demand_daily WHERE CalDate BETWEEN :s AND :e"),
                     engine, params=dict(s=start, e=end), parse_dates=["CalDate"])
    for c in ["used_hours", "res_count", "n_equipment"]:
        df[c] = df[c].astype(float)
    return df.sort_values(["CategoryID", "CalDate"]).reset_index(drop=True)


def add_features(daily):
    """Add lag / calendar features. daily must be a complete panel
    (every day for every category, sorted by CategoryID, CalDate)."""
    out = daily.copy()
    g = out.groupby("CategoryID")["used_hours"]
    for k in (7, 14, 21, 28):
        out["lag%d" % k] = g.shift(k)
    out["same_weekday_mean"] = out[["lag7", "lag14", "lag21", "lag28"]].mean(axis=1)
    # Rolling means over windows that end HORIZON days before the target day
    out["roll7"] = g.transform(lambda s: s.shift(HORIZON).rolling(7).mean())
    out["roll28"] = g.transform(lambda s: s.shift(HORIZON).rolling(28).mean())

    d = out["CalDate"].dt.date
    out["dow"] = out["CalDate"].dt.dayofweek.astype(str)   # 0 = Monday
    out["is_weekend"] = (out["CalDate"].dt.dayofweek >= 5).astype(int)
    out["phase"] = d.map(period)
    out["capacity_hours"] = d.map(opening_hours) * out["n_equipment"]
    out["CategoryID"] = out["CategoryID"].astype(str)
    return out


def postprocess(pred, feats):
    """Demand cannot be negative or exceed capacity; closed days are 0."""
    return np.clip(pred, 0, feats["capacity_hours"].to_numpy())


def forecast_frame(engine, start, days):
    """Feature rows for start .. start+days-1, built only from data before start."""
    if not 1 <= days <= HORIZON:
        raise ValueError("days must be between 1 and %d" % HORIZON)
    end = start + timedelta(days=days - 1)
    daily = load_daily(engine, start - timedelta(days=HISTORY_DAYS), end)
    daily.loc[daily["CalDate"] >= pd.Timestamp(start), ["used_hours", "res_count"]] = np.nan
    feats = add_features(daily)
    return feats[feats["CalDate"] >= pd.Timestamp(start)].reset_index(drop=True)
