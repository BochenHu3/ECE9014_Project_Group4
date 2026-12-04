"""
Prediction API for the backend. Pure computation: it never connects to the
database. The backend runs the SQL in ml/queries.py and passes the rows in.

    from ml import queries
    from ml.predictor import predict_cancel, forecast_demand, predict_maintenance

    cursor.execute(queries.CANCEL_BY_ID, (reservation_id,))
    predict_cancel(cursor.fetchone())

Run the backend from the project root so that `ml` is importable.
Inputs are PyMySQL DictCursor rows (or plain dicts with the same keys).
Outputs are JSON-serializable dicts / lists with camelCase keys.

Models are loaded from ml/models/*.joblib on first use and cached in memory.
After retraining (ml/train_*.py) call reload_models() or restart the backend.

Errors:
    ModelNotTrainedError  model file missing -> run the matching ml/train_*.py
    ValueError            invalid or incomplete input
"""

import os
import sys
import threading
from datetime import date, datetime, timedelta

import joblib

_ML_DIR = os.path.dirname(os.path.abspath(__file__))
if _ML_DIR not in sys.path:
    sys.path.insert(0, _ML_DIR)

import cancel_features  # noqa: E402
import demand_features  # noqa: E402
import maintenance_features  # noqa: E402

MODEL_NAMES = ("cancel", "demand", "maintenance")


class ModelNotTrainedError(FileNotFoundError):
    pass


_lock = threading.Lock()
_models = {}


def _model(name):
    bundle = _models.get(name)
    if bundle is None:
        path = os.path.join(_ML_DIR, "models", "%s_model.joblib" % name)
        if not os.path.exists(path):
            raise ModelNotTrainedError("%s not found - run ml/train_%s.py first" % (path, name))
        bundle = joblib.load(path)
        with _lock:
            _models[name] = bundle
    return bundle


def reload_models():
    """Reload all trained model files from disk (after retraining).
    Returns {name: {"algorithm", "trainedAt"}} or {"error": ...} per model."""
    out = {}
    for name in MODEL_NAMES:
        with _lock:
            _models.pop(name, None)
        try:
            b = _model(name)
            out[name] = {"algorithm": b["algorithm"], "trainedAt": str(b["trained_at"])}
        except ModelNotTrainedError as e:
            out[name] = {"error": str(e)}
    return out


def _to_date(value, name):
    if value is None:
        return date.today()
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        raise ValueError("%s must be a date or YYYY-MM-DD" % name) from None


# --------------------------------------------------------------------------
# Cancellation
# --------------------------------------------------------------------------

def predict_cancel_batch(rows):
    """Cancellation risk for rows of v_cancel_features (queries.CANCEL_BY_ID,
    CANCEL_UNRESOLVED or CANCEL_NEW_BOOKING), highest risk first.
    -> [{"reservationId", "cancelProb", "riskLevel"}]
       (no "reservationId" for a booking that is not saved yet)"""
    rows = [r for r in rows if r]
    if not rows:
        return []
    b = _model("cancel")
    try:
        feats = cancel_features.add_features(rows, b["base_rate"])
    except KeyError as e:
        raise ValueError("row is missing column %s (use ml/queries.py)" % e) from None
    probs = b["model"].predict_proba(feats)[:, 1]
    out = []
    for row, p in zip(rows, probs):
        item = {"cancelProb": round(float(p), 4),
                "riskLevel": cancel_features.risk_level(float(p), b["base_rate"])}
        if row.get("ReservationID") is not None:
            item = {"reservationId": int(row["ReservationID"]), **item}
        out.append(item)
    return sorted(out, key=lambda r: r["cancelProb"], reverse=True)


def predict_cancel(row):
    """Cancellation risk of one reservation / new booking, or None if row is None
    (e.g. cursor.fetchone() found nothing).
    -> {"reservationId", "cancelProb", "riskLevel"}"""
    return predict_cancel_batch([row])[0] if row else None


# --------------------------------------------------------------------------
# Demand
# --------------------------------------------------------------------------

def forecast_demand(category_id, n_equipment, history, start=None, days=7):
    """Daily demand forecast for one equipment category.

    category_id  equipment category
    n_equipment  number of machines in it (queries.CATEGORY_EQUIPMENT_COUNT)
    history      [{"date", "usedHours"}] for the 34 days before `start`
                 (queries.DEMAND_HISTORY); missing days count as 0 hours
    start        first forecast day (date / 'YYYY-MM-DD'), default today
    days         1-7

    -> [{"date", "categoryId", "predictedHours", "capacityHours",
         "predictedUtilization"}] sorted by date"""
    b = _model("demand")
    start = _to_date(start, "start")
    feats = demand_features.frame_from_history(category_id, n_equipment, history, start,
                                               int(days))
    pred = demand_features.postprocess(b["model"].predict(feats), feats)
    out = []
    for (_, row), p in zip(feats.iterrows(), pred):
        cap = float(row["capacity_hours"])
        out.append({"date": row["CalDate"].date().isoformat(),
                    "categoryId": int(category_id),
                    "predictedHours": round(float(p), 2),
                    "capacityHours": cap,
                    "predictedUtilization": round(float(p) / cap, 4) if cap else 0.0})
    return out


# --------------------------------------------------------------------------
# Maintenance
# --------------------------------------------------------------------------

def predict_maintenance(rows):
    """Probability that each piece of equipment needs maintenance in the 7 days
    after the snapshot day, for rows of v_maintenance_features
    (queries.MAINTENANCE_TODAY / MAINTENANCE_TODAY_ONE), highest first.
    Equipment under maintenance on that day is still scored (see the row's
    in_maintenance column if you want to skip it).
    -> [{"equipmentId", "maintenanceProb", "riskLevel", "windowStart", "windowEnd"}]"""
    rows = [r for r in rows if r]
    if not rows:
        return []
    b = _model("maintenance")
    feats = maintenance_features.prepare(rows)
    probs = b["model"].predict_proba(feats)[:, 1]
    out = []
    for row, p in zip(rows, probs):
        day = _to_date(row.get("CalDate"), "CalDate")
        out.append({
            "equipmentId": int(row["EquipmentID"]),
            "maintenanceProb": round(float(p), 4),
            "riskLevel": maintenance_features.risk_level(float(p), b["base_rate"]),
            "windowStart": (day + timedelta(days=1)).isoformat(),
            "windowEnd": (day + timedelta(days=maintenance_features.HORIZON)).isoformat()})
    return sorted(out, key=lambda r: r["maintenanceProb"], reverse=True)
