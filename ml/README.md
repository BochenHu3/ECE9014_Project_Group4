# ML Module – Setup & Prediction Service

This folder contains the synthetic data generator, the reservation
**cancellation prediction** model, and an HTTP prediction service (FastAPI)
that the backend / frontend can call.

```
ml/
  generate_data.py        synthetic data generator (writes data/synthetic_data.sql)
  data/synthetic_data.sql generated dataset (already in the repo)
  cancel_features.py      feature logic shared by training and the service
  train_cancel.py         trains the model -> models/cancel_model.joblib
  results/                evaluation metrics (JSON) for the report
  service/app.py          FastAPI prediction service
  requirements.txt        Python dependencies
```

## Prerequisites

- MySQL 8.x with the `makerspace` database created from `database/01_schema.sql`
- Python **3.10+**
- macOS only: `brew install libomp` (required by XGBoost)

## 1. Load the data and the feature view

Run from the project root. **This replaces all rows in every table.**

```bash
mysql -u root -p < ml/data/synthetic_data.sql
mysql -u root -p < database/04_cancel_features.sql
```

(MySQL Workbench: open each file and execute it, in this order.)

## 2. Create the virtual environment

macOS / Linux:

```bash
python3 -m venv .venv
.venv/bin/pip install -r ml/requirements.txt
```

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\pip install -r ml\requirements.txt
```

## 3. Database connection

Default: `mysql+pymysql://root:root@127.0.0.1:3306/makerspace`.
If your user/password differ, set `DB_URL` before steps 4 and 5:

```bash
export DB_URL="mysql+pymysql://root:YOUR_PASSWORD@127.0.0.1:3306/makerspace"   # macOS / Linux
```

```powershell
$env:DB_URL = "mysql+pymysql://root:YOUR_PASSWORD@127.0.0.1:3306/makerspace"  # Windows
```

## 4. Train the model

The trained model is **not** in git; every machine trains it once (a few seconds):

```bash
.venv/bin/python ml/train_cancel.py        # Windows: .venv\Scripts\python ml\train_cancel.py
```

It prints the evaluation table and writes `ml/models/cancel_model.joblib`
and `ml/results/cancel_metrics.json`.

## 5. Start the prediction service

```bash
.venv/bin/python ml/service/app.py         # Windows: .venv\Scripts\python ml\service\app.py
```

- Service: <http://127.0.0.1:8001>
- Interactive API docs (try requests in the browser): <http://127.0.0.1:8001/docs>
- Change host/port with env vars `ML_HOST` / `ML_PORT`.

## API

| Method | Path | Description |
|---|---|---|
| GET | `/health` | Service status and loaded model |
| GET | `/predict/cancel/{reservation_id}` | Cancellation risk of an existing reservation |
| GET | `/predict/cancel?risk=High&limit=20` | Batch: all Pending/Confirmed reservations, highest risk first. Optional `status` (repeatable), `risk` (Low/Medium/High), `limit` |
| POST | `/predict/cancel` | Risk of a booking **not saved yet**. Body: `{"user_id": 7, "equipment_id": 3, "start_time": "2026-12-11 19:00", "end_time": "2026-12-11 22:00"}` |
| POST | `/admin/reload` | Reload the model file after retraining (no restart) |

Example response:

```json
{
  "reservation_id": 8393,
  "user_id": 23,
  "equipment_id": 3,
  "start_time": "2026-12-03 15:00:00",
  "status": "Pending",
  "cancel_prob": 0.1533,
  "risk_level": "Low",
  "model": {"algorithm": "logreg", "trained_at": "2026-12-03 15:09:46"}
}
```

- `cancel_prob`: probability (0–1) that the reservation will be cancelled.
- `risk_level`: relative to the average cancel rate (~18.5%):
  Low < 18.5% ≤ Medium < 28% ≤ High.
- Errors: `404` unknown reservation / user / equipment, `422` invalid input,
  `503` model not trained yet.

Quick test:

```bash
curl http://127.0.0.1:8001/predict/cancel/8393
curl "http://127.0.0.1:8001/predict/cancel?risk=High&limit=5"
```

## Retraining

After the data changes, retrain and hot-swap the model:

```bash
.venv/bin/python ml/train_cancel.py
curl -X POST http://127.0.0.1:8001/admin/reload
```

## Regenerating the synthetic data (optional)

Reproducible (fixed seed); only needed if the generator changes:

```bash
python3 ml/generate_data.py      # -> ml/data/synthetic_data.sql
```

Then repeat steps 1, 4 and `/admin/reload`.

## Troubleshooting

| Problem | Fix |
|---|---|
| `XGBoost Library could not be loaded` (macOS) | `brew install libomp` |
| `Access denied for user 'root'` | Set `DB_URL` with your password (step 3) |
| `Table 'makerspace.v_cancel_features' doesn't exist` | Run `database/04_cancel_features.sql` |
| `503 Cancellation model not loaded` | Run step 4, then `POST /admin/reload` |
| Port 8001 in use | `ML_PORT=8002 .venv/bin/python ml/service/app.py` |
