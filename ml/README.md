# ML Module – Setup & Prediction Service

This folder contains the synthetic data generator, two prediction models –
reservation **cancellation** risk and daily **demand** per equipment category –
and an HTTP prediction service (FastAPI) that the backend / frontend can call.

```
ml/
  generate_data.py        synthetic data generator (writes data/synthetic_data.sql)
  data/synthetic_data.sql generated dataset (already in the repo)
  cancel_features.py      cancellation features (shared by training and the service)
  train_cancel.py         trains the model -> models/cancel_model.joblib
  demand_features.py      demand features (shared by training and the service)
  train_demand.py         trains the model -> models/demand_model.joblib
  results/                evaluation metrics (JSON) for the report
  service/app.py          FastAPI prediction service
  requirements.txt        Python dependencies
```

## Prerequisites

- MySQL 8.x with the `makerspace` database created from `database/01_schema.sql`
- Python **3.10+**
- macOS only: `brew install libomp` (required by XGBoost)

## 1. Load the data and the feature views

Run from the project root. **This replaces all rows in every table.**

```bash
mysql -u root -p < ml/data/synthetic_data.sql
mysql -u root -p < database/04_cancel_features.sql
mysql -u root -p < database/05_demand_features.sql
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

## 4. Train the models

Trained models are **not** in git; every machine trains them once (a few seconds each):

```bash
.venv/bin/python ml/train_cancel.py        # Windows: .venv\Scripts\python ml\train_cancel.py
.venv/bin/python ml/train_demand.py        # Windows: .venv\Scripts\python ml\train_demand.py
```

Each prints an evaluation table and writes `ml/models/<name>_model.joblib`
and `ml/results/<name>_metrics.json`.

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
| GET | `/predict/demand?days=7&category_id=1` | Daily demand forecast per category for up to 7 days. Optional `start` (default today, not in the future), `days` (1–7), `category_id` |
| POST | `/admin/reload` | Reload all model files after retraining (no restart) |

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

Demand forecast response (one item per day and category):

```json
{
  "date": "2026-12-03",
  "category_id": 1,
  "category_name": "3D Printing",
  "predicted_hours": 32.24,
  "capacity_hours": 84.0,
  "predicted_utilization": 0.3838,
  "model": {"algorithm": "xgboost", "trained_at": "2026-12-03 18:48:42"}
}
```

- `predicted_hours`: expected completed reservation hours for that category that day.
- `capacity_hours`: opening hours × number of machines (weekday 14 h, weekend 8 h,
  0 during the winter break).
- `predicted_utilization`: `predicted_hours / capacity_hours`. Low days are good
  candidates for scheduling maintenance.

Quick test:

```bash
curl http://127.0.0.1:8001/predict/cancel/8393
curl "http://127.0.0.1:8001/predict/cancel?risk=High&limit=5"
curl "http://127.0.0.1:8001/predict/demand?category_id=1"
```

## Retraining

After the data changes, retrain and hot-swap the model:

```bash
.venv/bin/python ml/train_cancel.py
.venv/bin/python ml/train_demand.py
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
| `Table 'makerspace.v_demand_daily' doesn't exist` | Run `database/05_demand_features.sql` |
| `503 ... model not loaded` | Run step 4, then `POST /admin/reload` |
| Port 8001 in use | `ML_PORT=8002 .venv/bin/python ml/service/app.py` |
