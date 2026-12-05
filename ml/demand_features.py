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

# Also support direct execution of ml/train_demand.py from the project root.
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
from common.opening_hours import opening_hours

HORIZON = 7          # max days ahead; all lags >= HORIZON

CAT_COLS = ["CategoryID", "dow", "phase"]
NUM_COLS = ["lag7", "lag14", "lag21", "lag28", "same_weekday_mean", "roll7", "roll28",
            "n_equipment", "is_weekend", "capacity_hours"]


CATEGORIES_SQL = text("""
    SELECT c.CategoryID, c.CategoryName, COUNT(e.EquipmentID) AS n_equipment
    FROM EquipmentCategory c LEFT JOIN Equipment e ON e.CategoryID = c.CategoryID
    GROUP BY c.CategoryID, c.CategoryName""")


def load_daily(engine, start, end):
    """Complete (day x category) panel for start <= CalDate <= end (training).
    v_demand_daily only has days with usage; every other day is filled with 0."""
    usage = pd.read_sql(text("SELECT * FROM v_demand_daily WHERE CalDate BETWEEN :s AND :e"),
                        engine, params=dict(s=start, e=end), parse_dates=["CalDate"])
    cats = pd.read_sql(CATEGORIES_SQL, engine)
    days = pd.DataFrame({"CalDate": pd.date_range(start, end, freq="D")})
    df = days.merge(cats, how="cross").merge(usage, on=["CalDate", "CategoryID"], how="left")
    for c in ["used_hours", "res_count", "n_equipment"]:
        df[c] = df[c].astype(float).fillna(0.0)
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


LOOKBACK_DAYS = 34  # oldest feature: 28-day mean ending 7 days before the target


def frame_from_history(category_id, n_equipment, history, start, days):
    """Feature rows for one category for start .. start+days-1, built only from
    `history`: [{"date", "usedHours"}] for days before start. Days missing from
    history count as 0 hours."""
    if not 1 <= days <= HORIZON:
        raise ValueError("days must be between 1 and %d" % HORIZON)
    hours = {}
    for h in history:
        d = pd.Timestamp(h["date"]).date()
        if d < start:
            hours[d] = float(h["usedHours"])
    dates = pd.date_range(start - timedelta(days=LOOKBACK_DAYS),
                          start + timedelta(days=days - 1), freq="D")
    daily = pd.DataFrame({
        "CalDate": dates,
        "CategoryID": int(category_id),
        "n_equipment": float(n_equipment),
        "used_hours": [hours.get(d.date(), 0.0) if d.date() < start else np.nan
                       for d in dates],
    })
    feats = add_features(daily)
    return feats[feats["CalDate"] >= pd.Timestamp(start)].reset_index(drop=True)
