"""
Prediction API for the backend: import these functions directly.

    from ml.predictor import (predict_cancel, predict_cancel_batch, predict_cancel_new,
                              forecast_demand, predict_maintenance, reload_models)

Run the backend from the project root so that `ml` is importable.
The database is configured with the same env vars as the backend (see ml/db.py).

All functions return plain dicts / lists (JSON-serializable, camelCase keys).
They only return predictions; joining names, filtering for pages, etc. is up to
the caller.

Models are loaded from ml/models/*.joblib on first use and cached in memory.
After retraining (ml/train_*.py) call reload_models() or restart the backend.

Errors:
    ModelNotTrainedError  model file missing -> run the matching ml/train_*.py
    ValueError            invalid arguments
"""

import os
import sys
import threading
from datetime import date, datetime, timedelta

import joblib
import pandas as pd

_ML_DIR = os.path.dirname(os.path.abspath(__file__))
if _ML_DIR not in sys.path:
    sys.path.insert(0, _ML_DIR)

import cancel_features  # noqa: E402
import demand_features  # noqa: E402
import maintenance_features  # noqa: E402
from db import get_engine  # noqa: E402

MODEL_NAMES = ("cancel", "demand", "maintenance")


class ModelNotTrainedError(FileNotFoundError):
    pass


_lock = threading.Lock()
_models = {}
_engine = None


def _get_engine():
    global _engine
    if _engine is None:
        with _lock:
            if _engine is None:
                _engine = get_engine()
    return _engine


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


def _to_datetime(value, name):
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError("%s must be a datetime or ISO string" % name) from None


# --------------------------------------------------------------------------
# Cancellation
# --------------------------------------------------------------------------

def _cancel_results(raw, new=False):
    b = _model("cancel")
    probs = b["model"].predict_proba(cancel_features.add_features(raw, b["base_rate"]))[:, 1]
    out = []
    for i, (_, row) in enumerate(raw.iterrows()):
        p = float(probs[i])
        item = {"cancelProb": round(p, 4),
                "riskLevel": cancel_features.risk_level(p, b["base_rate"])}
        if not new:
            item = {"reservationId": int(row["ReservationID"]), **item}
        out.append(item)
    return out


def predict_cancel(reservation_id):
    """Cancellation risk of an existing reservation, or None if it does not exist.
    -> {"reservationId", "cancelProb", "riskLevel"}"""
    raw = cancel_features.load_view(_get_engine(), "ReservationID = :rid",
                                    {"rid": int(reservation_id)})
    return _cancel_results(raw)[0] if len(raw) else None


def predict_cancel_batch(statuses=("Pending", "Confirmed")):
    """Cancellation risk of all reservations with the given statuses
    (default: not yet resolved), highest risk first."""
    params = {"s%d" % i: s for i, s in enumerate(statuses)}
    if not params:
        return []
    raw = cancel_features.load_view(
        _get_engine(), "ReservationStatus IN (%s)" % ", ".join(":" + k for k in params), params)
    if raw.empty:
        return []
    return sorted(_cancel_results(raw), key=lambda r: r["cancelProb"], reverse=True)


def predict_cancel_new(user_id, equipment_id, start_time, end_time):
    """Cancellation risk of a booking that is not saved yet (e.g. before
    POST /api/reservations). None if the user or equipment does not exist.
    -> {"cancelProb", "riskLevel"}"""
    start = _to_datetime(start_time, "start_time")
    end = _to_datetime(end_time, "end_time")
    if end <= start:
        raise ValueError("end_time must be after start_time")
    raw = cancel_features.new_booking_row(_get_engine(), int(user_id), int(equipment_id),
                                          start, end)
    return None if raw is None else _cancel_results(raw, new=True)[0]


# --------------------------------------------------------------------------
# Demand
# --------------------------------------------------------------------------

def forecast_demand(start=None, days=7, category_id=None):
    """Daily demand per equipment category for `days` (1-7) days from `start`
    (default today; not in the future), using only data before `start`.
    -> [{"date", "categoryId", "predictedHours", "capacityHours",
         "predictedUtilization"}] sorted by date, category."""
    b = _model("demand")
    today = date.today()
    start = start or today
    if isinstance(start, datetime):
        start = start.date()
    elif isinstance(start, str):
        start = date.fromisoformat(start)
    if start > today:
        raise ValueError("start cannot be in the future")
    feats = demand_features.forecast_frame(_get_engine(), start, int(days))
    if category_id is not None:
        feats = feats[feats["CategoryID"] == str(int(category_id))]
        if feats.empty:
            return []
    pred = demand_features.postprocess(b["model"].predict(feats), feats)
    out = []
    for (_, row), p in zip(feats.iterrows(), pred):
        cap = float(row["capacity_hours"])
        out.append({"date": row["CalDate"].date().isoformat(),
                    "categoryId": int(row["CategoryID"]),
                    "predictedHours": round(float(p), 2),
                    "capacityHours": cap,
                    "predictedUtilization": round(float(p) / cap, 4) if cap else 0.0})
    return sorted(out, key=lambda r: (r["date"], r["categoryId"]))


# --------------------------------------------------------------------------
# Maintenance
# --------------------------------------------------------------------------

def predict_maintenance(equipment_id=None):
    """Probability that each piece of equipment needs maintenance in the next
    7 days (tomorrow .. today+7), from a snapshot of today, highest first.
    Equipment currently under maintenance is not excluded - check that in the
    backend if needed.
    -> [{"equipmentId", "maintenanceProb", "riskLevel", "windowStart", "windowEnd"}]"""
    b = _model("maintenance")
    today = date.today()
    feats = maintenance_features.snapshot_frame(_get_engine(), today)
    if equipment_id is not None:
        feats = feats[feats["EquipmentID"] == int(equipment_id)]
    if feats.empty:
        return []
    probs = b["model"].predict_proba(feats)[:, 1]
    window = (today + timedelta(days=1)).isoformat(), \
        (today + timedelta(days=maintenance_features.HORIZON)).isoformat()
    out = [{"equipmentId": int(eid), "maintenanceProb": round(float(p), 4),
            "riskLevel": maintenance_features.risk_level(float(p), b["base_rate"]),
            "windowStart": window[0], "windowEnd": window[1]}
           for eid, p in zip(feats["EquipmentID"], probs)]
    return sorted(out, key=lambda r: r["maintenanceProb"], reverse=True)
