"""
Reservation cancellation prediction.

Pipeline
  1. Read features from the SQL view v_cancel_features (database/04_cancel_features.sql).
  2. Add model-side features (smoothed user cancel rate, calendar phase, ...).
  3. Time-based split:
        train_core  StartTime <  VAL_START
        validation  VAL_START <= StartTime < TEST_START  (choose threshold, pick model)
        test        StartTime >= TEST_START              (final, untouched evaluation)
  4. Compare Logistic Regression (baseline) and XGBoost.
  5. Save metrics to ml/results/cancel_metrics.json; refit the chosen model on
     all labeled rows and save it to ml/models/cancel_model.joblib, which the
     prediction service (ml/service/app.py) loads. Nothing is written to the DB.

Run (inside the venv):
    .venv/bin/python ml/train_cancel.py
DB connection: env var DB_URL, default mysql+pymysql://root:root@127.0.0.1:3306/makerspace
"""

import json
import os
import sys
from datetime import datetime

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, f1_score, precision_recall_curve,
                             precision_score, recall_score, roc_auc_score)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sqlalchemy import create_engine
from xgboost import XGBClassifier

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cancel_features import CAT_COLS, DEFAULT_DB_URL, NUM_COLS, add_features, load_view

DB_URL = os.environ.get("DB_URL", DEFAULT_DB_URL)
VAL_START = pd.Timestamp("2026-05-01")
TEST_START = pd.Timestamp("2026-09-01")
HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, "models")
RESULT_DIR = os.path.join(HERE, "results")


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------

def preprocessor(scale):
    num = StandardScaler() if scale else "passthrough"
    return ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore"), CAT_COLS),
        ("num", num, NUM_COLS),
    ])


def make_models():
    return {
        "logreg": Pipeline([("prep", preprocessor(scale=True)),
                            ("clf", LogisticRegression(max_iter=2000, C=1.0))]),
        "xgboost": Pipeline([("prep", preprocessor(scale=False)),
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
                recall=recall_score(y, pred), f1=f1_score(y, pred), threshold=thr)


def top_features(model, n=10):
    names = model.named_steps["prep"].get_feature_names_out()
    clf = model.named_steps["clf"]
    vals = clf.coef_[0] if hasattr(clf, "coef_") else clf.feature_importances_
    s = pd.Series(vals, index=[x.split("__", 1)[1] for x in names])
    return s.reindex(s.abs().sort_values(ascending=False).index).head(n)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    engine = create_engine(DB_URL)
    labeled = load_view(engine, "label IS NOT NULL")
    labeled["label"] = labeled["label"].astype(int)

    core_mask = labeled["StartTime"] < VAL_START
    val_mask = (labeled["StartTime"] >= VAL_START) & (labeled["StartTime"] < TEST_START)
    test_mask = labeled["StartTime"] >= TEST_START
    print("rows  train_core=%d  val=%d  test=%d  cancel_rate=%.3f"
          % (core_mask.sum(), val_mask.sum(), test_mask.sum(), labeled["label"].mean()))

    results = {}
    for name in make_models():
        # Stage 1: fit on train_core, pick threshold on validation
        base = labeled.loc[core_mask, "label"].mean()
        X = add_features(labeled, base)
        m = make_models()[name].fit(X[core_mask], X.loc[core_mask, "label"])
        p_val = m.predict_proba(X[val_mask])[:, 1]
        thr = best_f1_threshold(X.loc[val_mask, "label"], p_val)
        val_pr_auc = average_precision_score(X.loc[val_mask, "label"], p_val)

        # Stage 2: refit on train_core + val, evaluate once on test
        train_mask = core_mask | val_mask
        base = labeled.loc[train_mask, "label"].mean()
        X = add_features(labeled, base)
        m = make_models()[name].fit(X[train_mask], X.loc[train_mask, "label"])
        p_test = m.predict_proba(X[test_mask])[:, 1]
        res = metrics(X.loc[test_mask, "label"], p_test, thr)
        res.update(val_pr_auc=val_pr_auc, train_rows=int(train_mask.sum()),
                   test_rows=int(test_mask.sum()), model=m)
        results[name] = res

    print("\n%-8s %8s %8s %9s %8s %8s %8s %8s" % ("model", "ROC-AUC", "PR-AUC", "Precision",
                                                 "Recall", "F1", "thresh", "valPRAUC"))
    for name, r in results.items():
        print("%-8s %8.3f %8.3f %9.3f %8.3f %8.3f %8.3f %8.3f"
              % (name, r["roc_auc"], r["pr_auc"], r["precision"], r["recall"], r["f1"],
                 r["threshold"], r["val_pr_auc"]))
    print("(random baseline PR-AUC = test cancel rate = %.3f)"
          % labeled.loc[test_mask, "label"].mean())

    for name, r in results.items():
        print("\nTop features - %s (%s):" % (name, "coefficient" if name == "logreg"
                                             else "importance"))
        print(top_features(r["model"]).round(3).to_string())

    # Model selection on validation (never on test)
    chosen = max(results, key=lambda k: results[k]["val_pr_auc"])
    print("\nChosen model (best validation PR-AUC): %s" % chosen)

    # Final fit on all labeled data -> the model the service will use
    base = labeled["label"].mean()
    X_all = add_features(labeled, base)
    final = make_models()[chosen].fit(X_all, X_all["label"])
    thr = results[chosen]["threshold"]
    now = datetime.now().replace(microsecond=0)

    # Metrics for the report go to a JSON file, not the database
    os.makedirs(RESULT_DIR, exist_ok=True)
    summary = dict(trained_at=now.isoformat(), chosen=chosen,
                   split=dict(val_start=str(VAL_START.date()), test_start=str(TEST_START.date())),
                   test_cancel_rate=float(labeled.loc[test_mask, "label"].mean()),
                   models={name: {k: (round(float(v), 4) if isinstance(v, float) else v)
                                  for k, v in r.items() if k != "model"}
                           for name, r in results.items()},
                   top_features={name: top_features(r["model"]).round(4).to_dict()
                                 for name, r in results.items()})
    with open(os.path.join(RESULT_DIR, "cancel_metrics.json"), "w") as f:
        json.dump(summary, f, indent=2)

    os.makedirs(MODEL_DIR, exist_ok=True)
    joblib.dump(dict(model=final, threshold=thr, base_rate=base, algorithm=chosen,
                     trained_at=now),
                os.path.join(MODEL_DIR, "cancel_model.joblib"))

    print("Saved ml/models/cancel_model.joblib (%s) and ml/results/cancel_metrics.json"
          % chosen)

if __name__ == "__main__":
    main()
