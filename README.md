# Makerspace Equipment Reservation System

ECE 9014 — Data Management and Applications | Group 4 | Western University

A web application for searching and reserving makerspace equipment, managing user accounts and maintenance, analyzing reservations, and displaying machine-learning predictions. The frontend uses HTML, CSS and JavaScript; the backend uses Flask and PyMySQL; data is stored in MySQL.

## 1. Prerequisites

- Git
- Python 3.12 recommended (Python 3.10+ for the ML module)
- MySQL Server 8.x, running locally on port 3306
- MySQL Workbench (recommended for executing SQL scripts)
- A web browser; VS Code with Live Server is optional

Clone the repository (or pull the latest `main` if already cloned):

```sh
git clone https://github.com/BochenHu3/ECE9014_Project_Group4.git
cd ECE9014_Project_Group4
```

Run the following commands from the project root, not inside `backend` or `frontend`.

## 2. Initialize MySQL (first run only)

Open MySQL Workbench and connect to your local MySQL server. Open and execute these scripts, in order:

1. `database/01_schema.sql` — creates `makerspace` and the original six tables.
2. `database/02_seed_data.sql` — inserts the sample records.
3. `database/03_verify.sql` — checks the tables and record counts.

Use a fresh local database. Do **not** rerun the schema or seed scripts on an existing populated database. If you receive a final database dump from the team, restore it instead of running the first two scripts.

Expected initial counts: User 6, EquipmentCategory 4, LabLocation 3, Equipment 8, Reservation 8, Maintenance 4. The authentication setup below creates an additional `UserCredential` table without changing the original six table definitions.

### 2.1 Enable automatic reservation completion (existing or fresh database)

After initializing or restoring the database, execute `database/07_auto_complete_reservations.sql` in MySQL Workbench using a local database administrator. Do not rerun the schema or seed scripts on an existing database. The new script changes expired Confirmed reservations to Completed immediately and creates a recurring MySQL event (every minute). It does not delete records, modify equipment/maintenance state, or reset Cancelled, Completed or Pending reservations. Back up existing data first: the status changes are intentional and are not reversible merely by disabling the event.

```sql
SHOW VARIABLES LIKE 'event_scheduler';
SHOW EVENTS FROM makerspace;
SELECT NOW(), @@global.time_zone, @@session.time_zone;
```

Check that `event_scheduler` is `ON` and `auto_complete_reservations` is `ENABLED`. Run the SQL setup as an account with the `EVENT` privilege on `makerspace` and permission to set the global scheduler variable (e.g. the local root administrator); the event definer must retain UPDATE access to `Reservation`. MySQL must be running for the event to execute. After restarting MySQL, verify the scheduler again. For persistent configuration on MySQL 8, an administrator can use `SET PERSIST event_scheduler = ON;` if supported by the server, or configure `event_scheduler=ON` under `[mysqld]` in its configuration file. Recheck after restoration of a dump; include events when exporting, or rerun script 07 after restoring. Do not run this event on a separate historical ML training snapshot unless intentionally updating its labels.

Reservation timestamps are local wall-clock DATETIME values. The database session/server clock, Flask connections and users' booking inputs should use the same London, Ontario time convention; check `NOW()` before testing. The project assumes that all elapsed, confirmed, non-cancelled bookings count as completed because there is no device check-in or telemetry. Expired Pending bookings are retained, not treated as actual use. New bookings must begin in the future; ended bookings cannot be edited or cancelled (even in the interval before the scheduled update). The reservation list refreshes every 15 seconds while visible and signed in, excluding writes and open dialogs. Normal status propagation is within roughly 75 seconds while the database and page are running.

## 3. Set up Python and backend configuration

### Windows (PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt

$env:DB_HOST = '127.0.0.1'
$env:DB_PORT = '3306'
$env:DB_USER = 'root'
$env:DB_NAME = 'makerspace'
$env:DB_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'MySQL password' -AsSecureString)).Password
$env:FRONTEND_ORIGIN = 'http://127.0.0.1:5500'
$env:FLASK_SECRET_KEY = (.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_hex(32))")
$env:MAKERSPACE_DEMO_MODE = '0'
$env:SESSION_COOKIE_SECURE = '0'
```

If `py -3.12` is unavailable but Python 3.12 is on PATH, use `python -m venv .venv` instead.

### macOS / Linux (Bash or Zsh)

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt

export DB_HOST=127.0.0.1
export DB_PORT=3306
export DB_USER=root
export DB_NAME=makerspace
printf 'MySQL password: '
read -rs DB_PASSWORD
printf '\n'
export DB_PASSWORD
export FRONTEND_ORIGIN=http://127.0.0.1:5500
export FLASK_SECRET_KEY="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
export MAKERSPACE_DEMO_MODE=0
export SESSION_COOKIE_SECURE=0
```

Use your own local database credentials. The database account needs permission to create the credential table and read/write application data. Environment variables are local to the terminal; set them again in a new terminal. The backend does not automatically load `.env`. Never commit passwords, secret keys, `.env` files or `.venv` directories. Generating a new Flask secret invalidates existing login sessions; reuse a locally stored secret if you want sessions to survive restarts.

## 4. Initialize login accounts (first run only)

The original seed users do not have passwords. Use the commands for your OS in the **same terminal** configured above.

Windows:

```powershell
.\.venv\Scripts\python.exe -m flask --app backend.extended_api init-auth
.\.venv\Scripts\python.exe -m flask --app backend.extended_api set-user-password 1
.\.venv\Scripts\python.exe -m flask --app backend.extended_api set-user-password 4 --admin
```

macOS / Linux:

```sh
.venv/bin/python -m flask --app backend.extended_api init-auth
.venv/bin/python -m flask --app backend.extended_api set-user-password 1
.venv/bin/python -m flask --app backend.extended_api set-user-password 4 --admin
```

Choose your own test passwords (12–128 characters); each command prompts for password confirmation. Do not use real personal passwords. The `--admin` flag promotes the selected existing user to Admin, so use it only on the intended local test account.

With the original seed data, the accounts are:

| Role | User ID | Login email | Password |
| --- | --- | --- | --- |
| Student (John Smith) | 1 | john@example.com | Your chosen test password |
| Admin (Sarah Lee) | 4 | sarah@example.com | Your chosen test password |

If the database has been changed, check the actual IDs and email addresses before running these commands. Do not reset other people's credentials on a shared database. New students can also register from the frontend.

## 5. Start the backend

Windows:

```powershell
.\.venv\Scripts\python.exe -m flask --app backend.extended_api:app run --port 5001
```

macOS / Linux:

```sh
.venv/bin/python -m flask --app backend.extended_api:app run --port 5001
```

**Use `backend.extended_api:app`, not `backend.app`.** The extended module imports the original Flask app and adds the remaining routes, authentication and authorization. Stop any old Flask server on port 5001 first (`Ctrl+C`). Keep this terminal running.

Check [Equipment API](http://127.0.0.1:5001/api/equipment), [Categories API](http://127.0.0.1:5001/api/categories), and [Locations API](http://127.0.0.1:5001/api/locations). They should return JSON. The root URL on port 5001 has no frontend page.

## 6. Start the frontend (second terminal)

Open another terminal at the project root. Either use VS Code Live Server to open `frontend/index.html` on port 5500, or run Python's built-in static server:

Windows:

```powershell
.\.venv\Scripts\python.exe -m http.server 5500 --bind 127.0.0.1 --directory frontend
```

macOS / Linux:

```sh
.venv/bin/python -m http.server 5500 --bind 127.0.0.1 --directory frontend
```

With the Python static server, open **http://127.0.0.1:5500/index.html**.
With Live Server serving the repository root, open **http://127.0.0.1:5500/frontend/index.html** (or use the path it opens).

Use `127.0.0.1` for both services, not a mixture of `localhost` and `127.0.0.1`. The frontend's API base is `http://127.0.0.1:5001/api`, and Flask's configured CORS origin must match the frontend origin exactly. Keep MySQL, Flask and the frontend server running together. No npm installation is required.

## 7. Features and smoke tests

| Feature | Suggested test |
| --- | --- |
| Account | Register a new student, sign in, refresh, edit profile, sign out. |
| Dashboard | Check database-derived device and reservation counts. |
| Equipment search | Filter by name, category, location, status or time range. |
| Booking | Create a reservation, then try an overlapping booking; it should be rejected. |
| Reservation management | View details, edit and cancel an active booking. A student should only see their own records. Create a short future booking; after it ends, confirm that it becomes Completed automatically and Edit/Cancel are unavailable. |
| User management (admin) | Search, create and update users. |
| Maintenance (admin) | Create or update a maintenance record; verify equipment state and booking conflict checks. |
| Equipment analytics (admin) | Filter by date, group by equipment/category/location and check the returned statistics. |
| User analytics (admin) | Group by user or role and compare reservation counts and hours. |
| AI predictions (admin) | View cancellation risk, demand forecasts and maintenance risk after ML setup. |

After a successful write, verify the actual MySQL records in Workbench:

```sql
USE makerspace;
SELECT * FROM `User` ORDER BY UserID DESC;
SELECT * FROM Reservation ORDER BY ReservationID DESC;
SELECT * FROM Maintenance ORDER BY MaintenanceID DESC;
```

The `02_seed_data.sql` file is static initialization code; it does not change when the live database changes. A previously displayed Workbench result grid must be queried again. For the final submission, export the final database as a new SQL dump (Workbench: Server > Data Export), rather than editing the seed scripts. Only use synthetic/test accounts; avoid distributing personal data or credentials. A dump containing `UserCredential` contains password hashes, so treat it as sensitive and share only through approved submission channels.

### Shared opening hours and utilization

The app and demand ML features now use `common/opening_hours.py`: weekdays 08:00–22:00 (14 h), weekends 10:00–18:00 (8 h), closed Dec 24–Jan 2 inclusive (0 h). These are the existing synthetic ML calendar assumptions, not verified real campus hours. All reservation times follow the local London, Ontario convention. New bookings and edits must fit within a single open day; the backend also rejects time-filtered searches outside opening hours. Cancel remains available for otherwise actionable legacy bookings.

For an inclusive selected date range, capacity = equipment count × sum of daily opening hours. Completed/reserved utilization = corresponding reservation hours ÷ capacity. A normal week has 86 h per machine; two machines have 172 h. Capacity is nominal (no deduction for maintenance, and based on the current number of machines). Closed days and zero capacity show N/A. Completed reservations are a proxy for use, not observed device use.

Historical records are not deleted or changed by this fix. Run `database/08_audit_opening_hours.sql` (read-only) to identify bookings outside opening hours. Affected analytics groups preserve raw reservation hours and mark affected utilization ratios N/A; values exceeding nominal capacity are also flagged instead of being capped. Review legacy records with the team. The demand SQL view/feature definitions and trained model format are unchanged; inconsistent legacy history can still affect ML forecasts. Do not change historical records or retrain on them without agreement. Changing only the shared function location does not require retraining because its output is identical to the original ML calendar.

To test: choose a normal Monday–Sunday range, check capacity = 86 × device count, choose a closed-only range, check N/A, and try valid and invalid times when creating and editing. No new SQL table or migration is required for this second fix. Keep script 07 installed for automatic completion.

## 8. Optional: enable ML predictions

Basic web functions do not require ML dependencies or trained model files. The prediction endpoints require the existing feature views and trained models. See [`ml/README.md`](ml/README.md) for the detailed training workflow.

1. Install `ml/requirements.txt` in the same virtual environment (Windows: `.\.venv\Scripts\python.exe -m pip install -r ml/requirements.txt`; macOS/Linux: `.venv/bin/python -m pip install -r ml/requirements.txt`). macOS may also require `libomp` for XGBoost.
2. Use a separate local MySQL instance for ML experiments, with a fresh `makerspace` schema. The existing SQL scripts explicitly select `makerspace`. Load the synthetic training dataset there if needed and apply `database/04_cancel_features.sql`, `05_demand_features.sql`, `06_maintenance_features.sql` in order.
3. With the DB environment variables pointing to that training instance, run `ml/train_cancel.py`, `ml/train_demand.py`, and `ml/train_maintenance.py` using the virtual environment's Python. Model files are generated locally in `ml/models/` and are not tracked in Git.
4. For serving predictions, ensure the application database also has the feature views and appropriate data, then restart Flask after training. The seed data alone is too small for meaningful training. Do not treat forecasts on sparse seed data as validated real-world results.

**Warning:** `ml/data/synthetic_data.sql` deletes/replaces the existing rows. Do not execute it against a database containing your current bookings, users or credentials. Never overwrite the shared demo database without the team's agreement. Missing feature views or models may produce 503 responses or unavailable risk results; this is not a reason to replace the current database.

## 9. Troubleshooting

| Symptom | Check |
| --- | --- |
| 404 for categories, locations or other new routes | Stop the old server; start `backend.extended_api:app`. Use `python -m flask --app backend.extended_api:app routes` with the virtual environment's Python to list routes. |
| 404 at `127.0.0.1:5001/` | Expected: the backend has no homepage; use the frontend on port 5500. |
| 503 database error | Check MySQL service, DB_HOST/PORT/USER/PASSWORD/NAME and initialization. |
| Login fails | Verify `init-auth`, set-user-password, email, password and `FLASK_SECRET_KEY`. |
| 401 or 403 | Sign in; admin-only routes require a verified Admin/Administrator role. |
| Browser cannot connect / CORS | Keep both servers running and match host and port to `FRONTEND_ORIGIN`. |
| Page shows old content | Hard refresh (`Ctrl+F5`, or `Cmd+Shift+R` on macOS). |
| Expired Confirmed reservation stays unchanged | Check script 07, `SHOW EVENTS FROM makerspace`, scheduler status, definer permissions and MySQL clock; close any open editor and refresh the Reservations page. |
| ML model unavailable | Follow Section 8; do not load destructive training data into your active database. |

## 10. Repository structure

```text
ECE9014_Project_Group4/
├── README.md
├── backend/
│   ├── app.py                # Flask app with reservation lifecycle checks
│   ├── extended_api.py       # Additional APIs and authentication
│   ├── requirements.txt
│   └── README.md
├── common/                  # Shared opening-hours rules
├── database/                # Schema, seed data, verification, ML views, event and read-only audit
├── frontend/
│   ├── index.html
│   ├── style.css
│   └── script.js
├── ml/                      # Feature queries, model training and predictions
└── .gitignore
```

The application is intended for local academic development and demonstration. It is not production-ready; do not expose these development servers to the public internet. Review integration changes with the team before merging other backend implementations that define the same routes.
