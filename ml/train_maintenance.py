"""
Maintenance need prediction: will a piece of equipment need maintenance in the
next 7 days? (binary, imbalanced)

Pipeline
  1. Read one snapshot per (equipment, day) from the SQL view
     v_maintenance_features (database/06_maintenance_features.sql), which
     computes all features and the label.
  2. Drop days the equipment is already under maintenance, a warm-up period,
     and days whose 7-day label window is not over yet.
  3. Time-based split (train_core / validation / test), as in the other models.
  4. Compare a rule baseline (usage since last maintenance) with Logistic
     Regression, Random Forest and XGBoost.
  5. Save metrics to ml/results/maintenance_metrics.json; refit the chosen model
     on all data and save it to ml/models/maintenance_model.joblib.

Run (inside the venv):
    .venv/bin/python ml/train_maintenance.py
"""

import json
import os
import sys
from datetime import date, datetime, timedelta

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBClassifier

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import get_engine
from maintenance_features import CAT_COLS, HORIZON, NUM_COLS, prepare
from sqlalchemy import text

DATA_START = date(2025, 9, 1)
WARMUP_DAYS = 60
VAL_START = pd.Timestamp("2026-06-01")  # later than other models: maintenance cycles are long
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
        "logreg": Pipeline([("prep", prep(True)),
                            ("clf", LogisticRegression(max_iter=3000))]),
        "random_forest": Pipeline([("prep", prep(False)),
                                   ("clf", RandomForestClassifier(
                                       n_estimators=300, min_samples_leaf=10,
                                       random_state=42, n_jobs=-1))]),
        "xgboost": Pipeline([("prep", prep(False)),
                             ("clf", XGBClassifier(n_estimators=300, max_depth=3,
                                                   learning_rate=0.05, subsample=0.8,
                                                   colsample_bytree=0.8, min_child_weight=5,
                                                   eval_metric="logloss", random_state=42))]),
    }


def best_f1_threshold(y, p):
    prec, rec, thr = precision_recall_curve(y, p)
    f1 = 2 * prec[:-1] * rec[:-1] / np.clip(prec[:-1] + rec[:-1], 1e-9, None)
    return float(thr[int(np.argmax(f1))])


def metrics(y, p, thr):
    pred = (p >= thr).astype(int)
    return dict(roc_auc=roc_auc_score(y, p), pr_auc=average_precision_score(y, p),
                precision=precision_score(y, pred, zero_division=0),
                recall=recall_score(y, pred), f1=f1_score(y, pred), threshold=float(thr))


def top_features(model, n=10):
    names = [x.split("__", 1)[1] for x in model.named_steps["prep"].get_feature_names_out()]
    clf = model.named_steps["clf"]
    vals = clf.coef_[0] if hasattr(clf, "coef_") else clf.feature_importances_
    s = pd.Series(vals, index=names)
    return s.reindex(s.abs().sort_values(ascending=False).index).head(n)


def main():
    engine = get_engine()
    data_end = date.today() - timedelta(days=1)
    first = DATA_START + timedelta(days=WARMUP_DAYS)
    last = data_end - timedelta(days=HORIZON)  # label needs the next 7 days to be known
    raw = pd.read_sql(text("SELECT * FROM v_maintenance_features "
                           "WHERE CalDate BETWEEN :s AND :e AND in_maintenance = 0"),
                      engine, params=dict(s=first, e=last), parse_dates=["CalDate"])
    data = prepare(raw).sort_values(["CalDate", "EquipmentID"]).reset_index(drop=True)
    y = data["label"].astype(int)

    core = data["CalDate"] < VAL_START
    val = (data["CalDate"] >= VAL_START) & (data["CalDate"] < TEST_START)
    test = data["CalDate"] >= TEST_START
    print("snapshots  train_core=%d  val=%d  test=%d  positive_rate=%.3f"
          % (core.sum(), val.sum(), test.sum(), y.mean()))

    results, fitted = {}, {}

    # Rule baseline: more usage since the last maintenance -> higher risk
    score = data["usage_since_maint"].to_numpy()
    thr = best_f1_threshold(y[val], score[val])
    results["rule_usage_since_maint"] = metrics(y[test], score[test], thr)
    results["rule_usage_since_maint"]["val_pr_auc"] = average_precision_score(y[val], score[val])

    for name in make_models():
        m = make_models()[name].fit(data[core], y[core])
        p_val = m.predict_proba(data[val])[:, 1]
        thr = best_f1_threshold(y[val], p_val)
        m = make_models()[name].fit(data[core | val], y[core | val])
        p_test = m.predict_proba(data[test])[:, 1]
        results[name] = metrics(y[test], p_test, thr)
        results[name]["val_pr_auc"] = average_precision_score(y[val], p_val)
        fitted[name] = m

    print("\n%-24s %8s %8s %9s %8s %8s %8s" % ("model", "ROC-AUC", "PR-AUC", "Precision",
                                              "Recall", "F1", "valPRAUC"))
    for name, r in results.items():
        print("%-24s %8.3f %8.3f %9.3f %8.3f %8.3f %8.3f"
              % (name, r["roc_auc"], r["pr_auc"], r["precision"], r["recall"], r["f1"],
                 r["val_pr_auc"]))
    print("(random baseline PR-AUC = test positive rate = %.3f)" % y[test].mean())

    chosen = max(fitted, key=lambda k: results[k]["val_pr_auc"])
    print("\nChosen model (best validation PR-AUC): %s" % chosen)
    print("\nTop features (%s):" % chosen)
    print(top_features(fitted[chosen]).round(3).to_string())

    final = make_models()[chosen].fit(data, y)
    base = float(y.mean())
    now = datetime.now().replace(microsecond=0)

    os.makedirs(RESULT_DIR, exist_ok=True)
    summary = dict(trained_at=now.isoformat(), chosen=chosen,
                   target="maintenance starts within the next 7 days (equipment x day)",
                   split=dict(val_start=str(VAL_START.date()), test_start=str(TEST_START.date()),
                              data_end=str(data_end)),
                   positive_rate=round(base, 4),
                   test_positive_rate=round(float(y[test].mean()), 4),
                   models={n: {k: round(float(v), 4) for k, v in r.items()}
                           for n, r in results.items()},
                   top_features=top_features(fitted[chosen]).round(4).to_dict())
    with open(os.path.join(RESULT_DIR, "maintenance_metrics.json"), "w") as f:
        json.dump(summary, f, indent=2)

    os.makedirs(MODEL_DIR, exist_ok=True)
    joblib.dump(dict(model=final, algorithm=chosen, trained_at=now, base_rate=base,
                     threshold=results[chosen]["threshold"]),
                os.path.join(MODEL_DIR, "maintenance_model.joblib"))
    print("\nSaved ml/models/maintenance_model.joblib (%s) and "
          "ml/results/maintenance_metrics.json" % chosen)


if __name__ == "__main__":
    main()
