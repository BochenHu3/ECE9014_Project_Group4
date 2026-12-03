"""
ML prediction service (HTTP / JSON) for the makerspace system.

Start (from the project root, inside the venv):
    .venv/bin/python ml/service/app.py              # http://127.0.0.1:8001
Interactive API docs: http://127.0.0.1:8001/docs

Env vars: DB_URL (default mysql+pymysql://root:root@127.0.0.1:3306/makerspace),
          ML_HOST (default 127.0.0.1), ML_PORT (default 8001)

The model file is produced by ml/train_cancel.py. After retraining, call
POST /admin/reload to switch to the new model without restarting.
"""

import os
import sys
import threading
from datetime import datetime
from typing import List, Optional

import joblib
import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, model_validator
from sqlalchemy import create_engine

ML_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ML_DIR)
from cancel_features import (DEFAULT_DB_URL, add_features, load_view, new_booking_row,
                             risk_level)

DB_URL = os.environ.get("DB_URL", DEFAULT_DB_URL)
CANCEL_MODEL_PATH = os.path.join(ML_DIR, "models", "cancel_model.joblib")

engine = create_engine(DB_URL, pool_pre_ping=True)
app = FastAPI(title="Makerspace ML Service", version="1.0")
# Local development: allow the frontend to call the service directly from a browser
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
                   allow_headers=["*"])


# --------------------------------------------------------------------------
# Model holder (hot-swappable)
# --------------------------------------------------------------------------

class ModelStore:
    def __init__(self, path):
        self.path = path
        self.bundle = None
        self.lock = threading.Lock()

    def load(self):
        if not os.path.exists(self.path):
            raise FileNotFoundError("%s not found - run ml/train_cancel.py first" % self.path)
        bundle = joblib.load(self.path)
        with self.lock:  # swap the reference atomically; in-flight requests keep the old one
            self.bundle = bundle
        return bundle

    def get(self):
        if self.bundle is None:
            raise HTTPException(503, "Cancellation model not loaded; train it, then "
                                     "POST /admin/reload")
        return self.bundle


cancel_store = ModelStore(CANCEL_MODEL_PATH)


@app.on_event("startup")
def startup():
    try:
        cancel_store.load()
    except FileNotFoundError as e:
        print("WARNING:", e)


# --------------------------------------------------------------------------
# Schemas
# --------------------------------------------------------------------------

class ModelInfo(BaseModel):
    algorithm: str
    trained_at: str


class CancelPrediction(BaseModel):
    reservation_id: Optional[int] = None
    user_id: int
    equipment_id: int
    start_time: str
    status: Optional[str] = None      # current ReservationStatus (None for a new booking)
    cancel_prob: float
    risk_level: str                   # Low / Medium / High
    model: ModelInfo


class NewBooking(BaseModel):
    user_id: int
    equipment_id: int
    start_time: datetime
    end_time: datetime

    @model_validator(mode="after")
    def check_times(self):
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def score(raw, bundle):
    X = add_features(raw, bundle["base_rate"])
    return bundle["model"].predict_proba(X)[:, 1]


def to_predictions(raw, probs, bundle, new=False):
    info = ModelInfo(algorithm=bundle["algorithm"], trained_at=str(bundle["trained_at"]))
    out = []
    for i, (_, row) in enumerate(raw.iterrows()):
        p = float(probs[i])
        out.append(CancelPrediction(
            reservation_id=None if new else int(row["ReservationID"]),
            user_id=int(row["UserID"]), equipment_id=int(row["EquipmentID"]),
            start_time=pd.Timestamp(row["StartTime"]).isoformat(sep=" "),
            status=None if new else row["ReservationStatus"],
            cancel_prob=round(p, 4), risk_level=risk_level(p, bundle["base_rate"]),
            model=info))
    return out


# --------------------------------------------------------------------------
# Endpoints
# --------------------------------------------------------------------------

@app.get("/health")
def health():
    b = cancel_store.bundle
    return {"status": "ok",
            "models": {"cancel": None if b is None else
                       {"algorithm": b["algorithm"], "trained_at": str(b["trained_at"])}}}


@app.get("/predict/cancel/{reservation_id}", response_model=CancelPrediction)
def predict_cancel_one(reservation_id: int):
    """Cancellation risk of an existing reservation."""
    bundle = cancel_store.get()
    raw = load_view(engine, "ReservationID = :rid", {"rid": reservation_id})
    if raw.empty:
        raise HTTPException(404, "Reservation %d not found" % reservation_id)
    return to_predictions(raw, score(raw, bundle), bundle)[0]


@app.get("/predict/cancel", response_model=List[CancelPrediction])
def predict_cancel_batch(
        status: List[str] = Query(["Pending", "Confirmed"],
                                  description="Reservation statuses to score"),
        risk: Optional[str] = Query(None, description="Only return Low / Medium / High"),
        limit: int = Query(500, ge=1, le=5000)):
    """Cancellation risk for many reservations (default: all unresolved), highest first."""
    bundle = cancel_store.get()
    names = {"s%d" % i: s for i, s in enumerate(status)}
    raw = load_view(engine, "ReservationStatus IN (%s)" % ", ".join(":" + k for k in names),
                    names)
    if raw.empty:
        return []
    preds = to_predictions(raw, score(raw, bundle), bundle)
    if risk:
        preds = [p for p in preds if p.risk_level.lower() == risk.lower()]
    preds.sort(key=lambda p: p.cancel_prob, reverse=True)
    return preds[:limit]


@app.post("/predict/cancel", response_model=CancelPrediction)
def predict_cancel_new(booking: NewBooking):
    """Cancellation risk of a booking that has not been saved yet (e.g. before submit)."""
    bundle = cancel_store.get()
    raw = new_booking_row(engine, booking.user_id, booking.equipment_id,
                          booking.start_time, booking.end_time)
    if raw is None:
        raise HTTPException(404, "User or equipment not found")
    raw["UserID"], raw["EquipmentID"] = booking.user_id, booking.equipment_id
    return to_predictions(raw, score(raw, bundle), bundle, new=True)[0]


@app.post("/admin/reload")
def reload_models():
    """Reload model files from disk after retraining (hot swap, no restart)."""
    try:
        b = cancel_store.load()
    except FileNotFoundError as e:
        raise HTTPException(500, str(e))
    return {"reloaded": ["cancel"], "cancel": {"algorithm": b["algorithm"],
                                                "trained_at": str(b["trained_at"])}}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=os.environ.get("ML_HOST", "127.0.0.1"),
                port=int(os.environ.get("ML_PORT", "8001")))
