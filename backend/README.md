# Makerspace backend

## Run locally

From the project root, initialize `makerspace` on a local MySQL 8 server with the scripts in `database/`, in this order: `01_schema.sql`, `02_seed_data.sql`, `03_verify.sql`. Use a fresh development database for initialization. Steps 1 and 2 create tables and insert the sample rows.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
.venv/bin/python -m flask --app backend.app run --port 5001
```

Set `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, and `DB_NAME` in the environment as needed. The defaults are `127.0.0.1`, `3306`, `root`, an empty password, and `makerspace`. For a dedicated database account, grant `SELECT` on the schema, `INSERT` on `Reservation`, and `UPDATE` on `Equipment` for the row lock used during booking. To connect a page served from a different local origin, set `FRONTEND_ORIGIN` to its exact origin, for example `http://localhost:8000`.

## API contract

| Endpoint | Request | Successful response |
|---|---|---|
| `GET /api/equipment` | Optional `name`, `categoryId`, `locationId`, and paired `startTime`/`endTime` | `200` with a JSON array of equipment records. Each record includes `equipmentId`, `equipmentName`, `equipmentStatus`, `categoryId`, `categoryName`, `locationId`, `buildingName`, and `roomNumber`. Supplying a time range returns equipment available for that interval. |
| `GET /api/reservations` | Optional `userId` | `200` with a JSON array of reservations, sorted by start time. Each includes `reservationId`, `userId`, `equipmentId`, `equipmentName`, `startTime`, `endTime`, and `reservationStatus`. |
| `GET /api/reservations/<reservationId>` | Existing reservation ID | `200` with the reservation fields from the list endpoint. A signed-in administrator also receives `cancellationRisk` with `reservationId`, `cancelProb` (0–1), and `riskLevel` (`Low`, `Medium`, or `High`). |
| `GET /api/reservations/<reservationId>/cancellation-risk` | Existing reservation ID and administrator session | `200` with `reservationId`, `cancelProb`, and `riskLevel`. |
| `POST /api/reservations` | JSON body with `userId`, `equipmentId`, `startTime`, and `endTime` | `201` with the saved reservation fields, including `reservationId` and `reservationStatus`. |

```sh
curl 'http://127.0.0.1:5001/api/equipment?name=Printer'
curl 'http://127.0.0.1:5001/api/reservations?userId=1'
curl -X POST 'http://127.0.0.1:5001/api/reservations' \
  -H 'Content-Type: application/json' \
  -d '{"userId":1,"equipmentId":1,"startTime":"2026-12-04T15:00:00","endTime":"2026-12-04T16:00:00"}'
```

Use London, Ontario local wall time in `YYYY-MM-DDTHH:MM:SS` format. Times are stored in MySQL `DATETIME`. One interval may start when another ends. New bookings start as `Confirmed`. `Pending` and `Confirmed` bookings block overlapping requests. Maintenance records with a status other than `Completed` block their time window. An empty maintenance end time leaves that window open. Booking also requires the equipment to have status `Available`.

Errors contain `error.code` and `error.message`. Examples include `invalid_request` (`400`), `user_not_found` or `equipment_not_found` (`404`), and `reservation_conflict`, `maintenance_conflict`, or `equipment_unavailable` (`409`). The reservation list and basic details are available in the local demo. Login, reservation ownership checks, and reservation changes are later milestones.

## Enable cancellation predictions

Use a virtual environment created with Python 3.10+ for the ML dependencies. Install both requirements files in that environment. Follow the [ML setup](../ml/README.md) on a separate development database if you need to load the synthetic training dataset. For this endpoint, apply `database/04_cancel_features.sql` and train only the cancellation model. The SQL setup scripts select the `makerspace` schema, so use a separate MySQL instance if you need to keep your current `makerspace` data. On macOS, the training script requires `libomp` for XGBoost.

```sh
.venv/bin/python -m pip install -r backend/requirements.txt -r ml/requirements.txt
.venv/bin/python ml/train_cancel.py
```

Start the backend with the same database configuration. Use the detail endpoint with an ID from the reservation list. Non-admin responses omit `cancellationRisk`. If the model, feature view, or ML dependencies are unavailable, the admin detail still loads with `cancellationRisk: null`.

```sh
curl 'http://127.0.0.1:5001/api/reservations/8393'
```

For login integration, set `FLASK_SECRET_KEY` to a random server-side secret. The login handler must set `session["user_id"]` to the verified integer user ID after authentication. Flask reads that signed session and checks the current `User.Role` in MySQL for `Admin` or `Administrator`. The current demo has no login handler, so real administrator access waits for that integration. If the frontend runs on a different local port, use the same hostname for both services, set `FRONTEND_ORIGIN` to the frontend's exact origin, and use `credentials: "include"` when fetching with the session cookie.

The standalone risk endpoint returns `403 admin_required` to guests and ordinary users. For administrators, an unknown reservation returns `404 reservation_not_found`, an untrained model returns `503 model_not_trained`, and missing ML dependencies or feature view return `503 prediction_unavailable`. Restart Flask after retraining to load the new model.
