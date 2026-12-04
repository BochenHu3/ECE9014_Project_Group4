"""
SQL the backend runs to get the inputs for ml/predictor.py.

PyMySQL parameter style (%s / %(name)s), DictCursor rows can be passed to the
predictor functions as they are. Nothing here connects to the database.

    from ml import queries
    cursor.execute(queries.CANCEL_BY_ID, (reservation_id,))
    predict_cancel(cursor.fetchone())

The feature views (v_cancel_features, v_demand_daily, v_maintenance_features)
come from database/04-06_*.sql and are the same ones the models were trained on.
"""

from datetime import date, timedelta

# --------------------------------------------------------------------------
# Cancellation -> predict_cancel(row) / predict_cancel_batch(rows)
# --------------------------------------------------------------------------

# One existing reservation. Params: (reservation_id,)
CANCEL_BY_ID = "SELECT * FROM v_cancel_features WHERE ReservationID = %s"

# All reservations that are not resolved yet.
CANCEL_UNRESOLVED = ("SELECT * FROM v_cancel_features "
                     "WHERE ReservationStatus IN ('Pending', 'Confirmed')")

# A booking that is not saved yet (e.g. before INSERT). Returns the same columns
# as v_cancel_features. Params (dict): user_id, equipment_id, start, end (datetime).
CANCEL_NEW_BOOKING = """
SELECT
    %(start)s                                                      AS StartTime,
    u.Role,
    DATEDIFF(%(start)s, u.RegistrationDate)                        AS days_since_register,
    DAYOFWEEK(%(start)s)                                           AS dow,
    HOUR(%(start)s)                                                AS start_hour,
    MONTH(%(start)s)                                               AS start_month,
    TIMESTAMPDIFF(MINUTE, %(start)s, %(end)s) / 60                 AS duration_h,
    e.CategoryID,
    e.LocationID,
    (SELECT COUNT(*) FROM Reservation r WHERE r.UserID = u.UserID AND r.StartTime < %(start)s
        AND r.ReservationStatus IN ('Completed', 'Cancelled'))      AS prev_resolved,
    (SELECT COUNT(*) FROM Reservation r WHERE r.UserID = u.UserID AND r.StartTime < %(start)s
        AND r.ReservationStatus = 'Cancelled')                     AS prev_cancelled,
    DATEDIFF(%(start)s, (SELECT MAX(r.StartTime) FROM Reservation r
                         WHERE r.UserID = u.UserID AND r.StartTime < %(start)s))
                                                                   AS days_since_prev_res,
    (SELECT COUNT(*) FROM Reservation r WHERE r.UserID = u.UserID
        AND r.StartTime >= %(start)s - INTERVAL 30 DAY AND r.StartTime < %(start)s)
                                                                   AS res_last_30d
FROM `User` u, Equipment e
WHERE u.UserID = %(user_id)s AND e.EquipmentID = %(equipment_id)s
"""

# --------------------------------------------------------------------------
# Demand -> forecast_demand(category_id, n_equipment, history, start, days)
# --------------------------------------------------------------------------

DEMAND_LOOKBACK_DAYS = 34  # history needed before the forecast start date

# Daily completed hours of one category. Params: (category_id, first_day, last_day)
# Use demand_history_range(start) for the two dates.
DEMAND_HISTORY = """
SELECT CalDate AS date, used_hours AS usedHours
FROM v_demand_daily
WHERE CategoryID = %s AND CalDate BETWEEN %s AND %s
ORDER BY CalDate
"""

# Number of machines in one category. Params: (category_id,)
CATEGORY_EQUIPMENT_COUNT = "SELECT COUNT(*) AS nEquipment FROM Equipment WHERE CategoryID = %s"


def demand_history_range(start=None):
    """(first_day, last_day) of history needed to forecast from `start` (default today)."""
    start = start or date.today()
    return start - timedelta(days=DEMAND_LOOKBACK_DAYS), start - timedelta(days=1)


# --------------------------------------------------------------------------
# Maintenance -> predict_maintenance(rows)
# --------------------------------------------------------------------------

# Snapshot of every piece of equipment as of today.
MAINTENANCE_TODAY = "SELECT * FROM v_maintenance_features WHERE CalDate = CURDATE()"

# Snapshot of one piece of equipment. Params: (equipment_id,)
MAINTENANCE_TODAY_ONE = ("SELECT * FROM v_maintenance_features "
                         "WHERE CalDate = CURDATE() AND EquipmentID = %s")
