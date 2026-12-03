"""
Daily demand forecasting per equipment category (completed reservation hours).

Pipeline
  1. Read the daily panel from the SQL view v_demand_daily
     (database/05_demand_features.sql), up to yesterday.
  2. Add lag features (all >= 7 days old) and calendar features.
  3. Time-based split:
        train_core  date <  VAL_START
        validation  VAL_START <= date < TEST_START   (pick the model)
        test        date >= TEST_START               (final evaluation)
  4. Compare two naive baselines with Ridge regression and XGBoost.
  5. Save metrics to ml/results/demand_metrics.json; refit the chosen model on
     all data and save it to ml/models/demand_model.joblib for the service.

Run (inside the venv):
    .venv/bin/python ml/train_demand.py
"""

import json
import os
import sys
from datetime import date, datetime, timedelta

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sqlalchemy import create_engine
from xgboost import XGBRegressor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cancel_features import DEFAULT_DB_URL
from demand_features import CAT_COLS, NUM_COLS, add_features, load_daily, postprocess

DB_URL = os.environ.get("DB_URL", DEFAULT_DB_URL)
DATA_START = date(2025, 9, 1)
VAL_START = pd.Timestamp("2026-03-01")
TEST_START = pd.Timestamp("2026-09-01")
HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, "models")
RESULT_DIR = os.path.join(HERE, "results")


def make_models():
    def prep(scale):
        return ColumnTransformer([
            ("cat", OneHotEncoder(handle_unknown="ignore"), CAT_COLS),
            ("num", StandardScaler() if scale else "passthrough", NUM_COLS),
        ])
    return {
        "ridge": Pipeline([("prep", prep(True)), ("reg", Ridge(alpha=1.0))]),
        "xgboost": Pipeline([("prep", prep(False)),
                             ("reg", XGBRegressor(n_estimators=400, max_depth=4,
                                                  learning_rate=0.05, subsample=0.8,
                                                  colsample_bytree=0.8, min_child_weight=3,
                                                  random_state=42))]),
    }


def metrics(y, pred):
    y, pred = np.asarray(y, float), np.asarray(pred, float)
    return dict(mae=mean_absolute_error(y, pred),
                rmse=float(np.sqrt(mean_squared_error(y, pred))),
                wape=float(np.abs(y - pred).sum() / max(y.sum(), 1e-9)))


def top_features(model, n=10):
    names = [x.split("__", 1)[1] for x in model.named_steps["prep"].get_feature_names_out()]
    reg = model.named_steps["reg"]
    vals = reg.coef_ if hasattr(reg, "coef_") else reg.feature_importances_
    s = pd.Series(vals, index=names)
    return s.reindex(s.abs().sort_values(ascending=False).index).head(n)


def main():
    engine = create_engine(DB_URL)
    cutoff = date.today()  # today is incomplete -> train on days before it
    daily = load_daily(engine, DATA_START, cutoff - timedelta(days=1))
    data = add_features(daily).dropna(subset=["roll28"]).reset_index(drop=True)
    y = data["used_hours"]

    core = data["CalDate"] < VAL_START
    val = (data["CalDate"] >= VAL_START) & (data["CalDate"] < TEST_START)
    test = data["CalDate"] >= TEST_START
    print("rows  train_core=%d  val=%d  test=%d  (days x %d categories)"
          % (core.sum(), val.sum(), test.sum(), data["CategoryID"].nunique()))

    results = {}
    # Baselines: no training
    for name, col in [("naive_last_week", "lag7"), ("same_weekday_mean4", "same_weekday_mean")]:
        res = {}
        for split, mask in [("val", val), ("test", test)]:
            pred = postprocess(data.loc[mask, col].to_numpy(), data[mask])
            res[split] = metrics(y[mask], pred)
        results[name] = res

    fitted = {}
    for name in make_models():
        m = make_models()[name].fit(data[core], y[core])
        val_pred = postprocess(m.predict(data[val]), data[val])
        m = make_models()[name].fit(data[core | val], y[core | val])
        test_pred = postprocess(m.predict(data[test]), data[test])
        results[name] = dict(val=metrics(y[val], val_pred), test=metrics(y[test], test_pred))
        fitted[name] = (m, test_pred)

    print("\n%-20s %8s %8s %8s   %8s" % ("model", "MAE", "RMSE", "WAPE", "val MAE"))
    for name, r in results.items():
        t = r["test"]
        print("%-20s %8.2f %8.2f %7.1f%%   %8.2f"
              % (name, t["mae"], t["rmse"], t["wape"] * 100, r["val"]["mae"]))
    print("(test mean daily hours per category = %.2f)" % y[test].mean())

    chosen = min(fitted, key=lambda k: results[k]["val"]["mae"])
    print("\nChosen model (best validation MAE): %s" % chosen)

    m, test_pred = fitted[chosen]
    per_cat = (data[test].assign(err=np.abs(y[test].to_numpy() - test_pred))
               .groupby("CategoryName").agg(mae=("err", "mean"),
                                            mean_hours=("used_hours", "mean")).round(2))
    print("\nTest MAE by category (%s):" % chosen)
    print(per_cat.to_string())
    print("\nTop features (%s):" % chosen)
    print(top_features(m).round(3).to_string())

    # Final model on all data
    final = make_models()[chosen].fit(data, y)
    now = datetime.now().replace(microsecond=0)

    os.makedirs(RESULT_DIR, exist_ok=True)
    summary = dict(trained_at=now.isoformat(), chosen=chosen, target="completed hours per "
                   "category per day", split=dict(val_start=str(VAL_START.date()),
                                                  test_start=str(TEST_START.date()),
                                                  data_end=str(cutoff - timedelta(days=1))),
                   test_mean_hours=round(float(y[test].mean()), 3),
                   models={n: {s: {k: round(v, 4) for k, v in mm.items()} for s, mm in r.items()}
                           for n, r in results.items()},
                   test_mae_by_category=per_cat.to_dict(orient="index"),
                   top_features=top_features(m).round(4).to_dict())
    with open(os.path.join(RESULT_DIR, "demand_metrics.json"), "w") as f:
        json.dump(summary, f, indent=2)

    os.makedirs(MODEL_DIR, exist_ok=True)
    joblib.dump(dict(model=final, algorithm=chosen, trained_at=now,
                     data_end=cutoff - timedelta(days=1)),
                os.path.join(MODEL_DIR, "demand_model.joblib"))
    print("\nSaved ml/models/demand_model.joblib (%s) and ml/results/demand_metrics.json"
          % chosen)


if __name__ == "__main__":
    main()
