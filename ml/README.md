# ML Module – Setup & Prediction API

Three prediction models, used by the backend through a plain Python import
(`ml/predictor.py`) – no separate service to run. The predictor never touches
the database: the backend runs the SQL in `ml/queries.py` with its own
connection and passes the rows in.

| Model | Predicts | Chosen algorithm | Test result |
|---|---|---|---|
| Cancellation | probability a reservation gets cancelled | Logistic Regression | ROC-AUC 0.78 |
| Demand | completed hours per equipment category per day, next 7 days | XGBoost | MAE 3.26 h (27% better than last-week baseline) |
| Maintenance | probability a piece of equipment needs maintenance in the next 7 days | XGBoost | ROC-AUC 0.94, PR-AUC 0.80 |

Full metrics: `ml/results/*_metrics.json`.

```
ml/
  predictor.py            <- import this from the backend (no DB access)
  queries.py              <- SQL the backend runs to get the predictor's inputs
  db.py                   DB connection for training (same env vars as the backend)
  generate_data.py        synthetic data generator (writes data/synthetic_data.sql)
  data/synthetic_data.sql generated dataset (already in the repo)
  cancel_features.py      \
  demand_features.py       > feature logic shared by training and prediction
  maintenance_features.py /
  train_cancel.py         \
  train_demand.py          > train a model -> models/<name>_model.joblib
  train_maintenance.py    /
  results/                evaluation metrics (JSON) for the report
  requirements.txt        Python dependencies
```

## Setup

Prerequisites: MySQL 8.x with `makerspace` created from `database/01_schema.sql`,
Python 3.10+, and on macOS `brew install libomp` (required by XGBoost).

### 1. Load the data and the feature views

From the project root. **`synthetic_data.sql` replaces all rows in every table.**

```bash
mysql -u root -p < ml/data/synthetic_data.sql
mysql -u root -p < database/04_cancel_features.sql
mysql -u root -p < database/05_demand_features.sql
mysql -u root -p < database/06_maintenance_features.sql
```

(MySQL Workbench: open each file and execute it, in this order.)

### 2. Install dependencies

Use the same `.venv` as the backend:

```bash
python3 -m venv .venv                              # skip if it already exists
.venv/bin/pip install -r backend/requirements.txt -r ml/requirements.txt
```

Windows: `python -m venv .venv` and `.venv\Scripts\pip install -r backend\requirements.txt -r ml\requirements.txt`.

### 3. Database connection (training only)

Same environment variables and defaults as the backend: `DB_HOST` (127.0.0.1),
`DB_PORT` (3306), `DB_USER` (root), `DB_PASSWORD` (empty), `DB_NAME` (makerspace).
For example, if your MySQL root password is `root`:

```bash
export DB_PASSWORD=root          # Windows PowerShell: $env:DB_PASSWORD = "root"
```

`DB_URL` (an SQLAlchemy URL) overrides all of them if set.

### 4. Train the models

Trained models are **not** in git; every machine trains them once (a few seconds each):

```bash
.venv/bin/python ml/train_cancel.py
.venv/bin/python ml/train_demand.py
.venv/bin/python ml/train_maintenance.py
```

Each prints an evaluation table and writes `ml/models/<name>_model.joblib` and
`ml/results/<name>_metrics.json`.

## Using the predictions in the backend

Run the backend from the project root (as `backend/README.md` already does) so
`ml` is importable. The flow is always: **run a query from `ml/queries.py` with the
backend's own connection → pass the rows to a predictor function**.

```python
from ml import queries
from ml.predictor import (predict_cancel, predict_cancel_batch, forecast_demand,
                          predict_maintenance, reload_models, ModelNotTrainedError)
```

The feature views behind the queries (`database/04-06_*.sql`) are the same ones
the models were trained on, so the backend never has to compute features itself.
Outputs are plain dicts / lists with camelCase keys, ready for `jsonify`. They
only contain predictions – joining names, filtering for a page, etc. is up to the
backend.

### Cancellation

```python
# existing reservation
cursor.execute(queries.CANCEL_BY_ID, (reservation_id,))
predict_cancel(cursor.fetchone())
# {'reservationId': 8393, 'cancelProb': 0.1533, 'riskLevel': 'Low'}   (None if not found)

# all Pending / Confirmed reservations, highest risk first
cursor.execute(queries.CANCEL_UNRESOLVED)
predict_cancel_batch(cursor.fetchall())

# a booking not saved yet (e.g. before INSERT in POST /api/reservations)
cursor.execute(queries.CANCEL_NEW_BOOKING,
               {"user_id": 7, "equipment_id": 3, "start": start_at, "end": end_at})
predict_cancel(cursor.fetchone())
# {'cancelProb': 0.6957, 'riskLevel': 'High'}   (None if user / equipment not found)
```

`cancelProb`: probability (0–1) the reservation will be cancelled. `riskLevel`
vs. the average cancel rate (~18.5%): Low < 18.5% ≤ Medium < 28% ≤ High.

### Demand (one category at a time)

```python
first_day, last_day = queries.demand_history_range()        # 34 days before today
cursor.execute(queries.CATEGORY_EQUIPMENT_COUNT, (category_id,))
n_equipment = cursor.fetchone()["nEquipment"]
cursor.execute(queries.DEMAND_HISTORY, (category_id, first_day, last_day))
forecast_demand(category_id, n_equipment, cursor.fetchall(), days=7)
# [{'date': '2026-12-03', 'categoryId': 1, 'predictedHours': 32.24,
#   'capacityHours': 84.0, 'predictedUtilization': 0.3838}, ...]
```

- `history` = `[{"date", "usedHours"}]` for the 34 days before `start`
  (default today); days missing from it count as 0 hours. `days` is 1–7.
- `predictedHours`: expected completed reservation hours for the category that day.
  `capacityHours` = opening hours × number of machines (weekday 14 h, weekend 8 h,
  0 during the winter break). `predictedUtilization` = predicted / capacity; low
  days are good for scheduling maintenance.
- For all categories, call it once per category.

### Maintenance

```python
cursor.execute(queries.MAINTENANCE_TODAY)                   # or MAINTENANCE_TODAY_ONE, (id,)
predict_maintenance(cursor.fetchall())
# [{'equipmentId': 2, 'maintenanceProb': 0.4652, 'riskLevel': 'High',
#   'windowStart': '2026-12-04', 'windowEnd': '2026-12-10'}, ...]   highest first
```

`maintenanceProb`: probability that a maintenance starts between `windowStart`
(tomorrow) and `windowEnd` (today + 7). `riskLevel` vs. the average rate (~11%):
Low < 11% ≤ Medium < 22% ≤ High. Equipment under maintenance today is still
scored; the query rows have an `in_maintenance` column if you want to skip it.

### Example Flask route

```python
@app.get("/api/predictions/maintenance")
def maintenance_predictions():
    try:
        with connect_database() as connection, connection.cursor() as cursor:
            cursor.execute(queries.MAINTENANCE_TODAY)
            return jsonify(predict_maintenance(cursor.fetchall()))
    except ModelNotTrainedError as e:
        return error_response("model_not_trained", str(e), 503)
```

### Errors and reloading

- `ModelNotTrainedError`: the model file is missing – run the matching `ml/train_*.py`.
- `ValueError`: invalid input (e.g. `days` not 1–7, a row missing columns – use the
  queries in `ml/queries.py`).
- Models load on first use and stay cached. After retraining, call
  `reload_models()` (or restart the backend).

## Regenerating the synthetic data (optional)

Reproducible (fixed seed); only needed if the generator changes:

```bash
python3 ml/generate_data.py      # -> ml/data/synthetic_data.sql
```

Then reload it (step 1), retrain (step 4) and call `reload_models()`.

## Troubleshooting

| Problem | Fix |
|---|---|
| `XGBoost Library could not be loaded` (macOS) | `brew install libomp` |
| `Access denied for user 'root'` | Set `DB_PASSWORD` (step 3) |
| `Table 'makerspace.v_cancel_features' doesn't exist` | Run `database/04_cancel_features.sql` |
| `Table 'makerspace.v_demand_daily' doesn't exist` | Run `database/05_demand_features.sql` |
| `Table 'makerspace.v_maintenance_features' doesn't exist` | Run `database/06_maintenance_features.sql` |
| `ModelNotTrainedError` | Run step 4 |
| `ModuleNotFoundError: No module named 'ml'` | Start the backend from the project root |
