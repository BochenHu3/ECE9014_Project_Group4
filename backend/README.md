# Makerspace backend

## Run locally

Follow the [project setup guide](../README.md) to initialize MySQL, configure Flask, and create login credentials. Start Flask from the repository root after setup:

```sh
.venv/bin/python -m flask --app backend.extended_api:app run --port 5001
```

The older `backend.app` command loads the same Flask application, including login and authorization.

## API contract

| Endpoint | Request | Successful response |
|---|---|---|
| `GET /api/equipment` | Optional `name`, `categoryId`, `locationId`, and paired `startTime`/`endTime` | `200` with a JSON array of equipment records. Each record includes `equipmentId`, `equipmentName`, `equipmentStatus`, `categoryId`, `categoryName`, `locationId`, `buildingName`, and `roomNumber`. Supplying a time range returns equipment available for that interval. |
| `GET /api/reservations` | Signed-in user, optional `userId` filter | `200` with reservations sorted by start time. Ordinary users only see their own reservations. |
| `GET /api/reservations/<reservationId>` | Reservation owner or administrator | `200` with reservation details. Administrators can also receive `cancellationRisk` for active, unexpired reservations. |
| `GET /api/reservations/<reservationId>/cancellation-risk` | Signed-in administrator and an active, unexpired reservation ID | `200` with `reservationId`, `cancelProb` (0–1), and `riskLevel` (`Low`, `Medium`, or `High`). |
| `POST /api/reservations` | Signed-in user and JSON body with `userId`, `equipmentId`, `startTime`, and `endTime` | `201` with the saved reservation fields, including `reservationId` and `reservationStatus`. |

```sh
curl 'http://127.0.0.1:5001/api/equipment?name=Printer'
```

Use London, Ontario local wall time in `YYYY-MM-DDTHH:MM:SS` format. Times are stored in MySQL `DATETIME`. One interval may start when another ends. New bookings start as `Confirmed`. `Pending` and `Confirmed` bookings block overlapping requests. Maintenance records with a status other than `Completed` block their time window. An empty maintenance end time leaves that window open. Booking also requires the equipment to have status `Available`.

Errors contain `error.code` and `error.message`. See the [project smoke tests](../README.md#7-features-and-smoke-tests) for how to test the signed-in booking and administrator flows from the frontend.

## Enable cancellation predictions

Use a virtual environment created with Python 3.10+ for the ML dependencies. Install both requirements files in that environment. Follow the [ML setup](../ml/README.md) on a separate development database if you need to load the synthetic training dataset. For this endpoint, apply `database/04_cancel_features.sql` and train only the cancellation model. The SQL setup scripts select the `makerspace` schema, so use a separate MySQL instance if you need to keep your current `makerspace` data. On macOS, the training script requires `libomp` for XGBoost.

```sh
.venv/bin/python -m pip install -r backend/requirements.txt -r ml/requirements.txt
.venv/bin/python ml/train_cancel.py
```

Start the backend with the same database configuration, sign in as an administrator, and open an active reservation in the frontend to view its cancellation risk.

An unknown ID returns `404 reservation_not_found`. A missing model returns `503 model_not_trained`, and missing ML dependencies return `503 prediction_unavailable`. The equipment and booking endpoints can run without the trained model. Restart Flask after retraining to load the new model.
