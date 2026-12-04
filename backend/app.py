import os
from datetime import datetime

import pymysql
from flask import Flask, jsonify, request, session
from pymysql.cursors import DictCursor
from werkzeug.exceptions import HTTPException

from ml import queries


app = Flask(__name__)
app.config.update(
    DB_HOST=os.getenv("DB_HOST", "127.0.0.1"),
    DB_PORT=int(os.getenv("DB_PORT", "3306")),
    DB_USER=os.getenv("DB_USER", "root"),
    DB_PASSWORD=os.getenv("DB_PASSWORD", ""),
    DB_NAME=os.getenv("DB_NAME", "makerspace"),
    FRONTEND_ORIGIN=os.getenv("FRONTEND_ORIGIN"),
    SECRET_KEY=os.getenv("FLASK_SECRET_KEY"),
    SESSION_COOKIE_SAMESITE="Lax",
    MAX_CONTENT_LENGTH=16 * 1024,
)

TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"
RESERVATION_FIELDS = """
    SELECT ReservationID AS reservationId, UserID AS userId, r.EquipmentID AS equipmentId,
           e.EquipmentName AS equipmentName, StartTime AS startTime, EndTime AS endTime,
           ReservationStatus AS reservationStatus
    FROM Reservation AS r
    JOIN Equipment AS e ON e.EquipmentID = r.EquipmentID
"""

RESERVATION_CONFLICT = """
    SELECT 1 FROM Reservation
    WHERE ReservationStatus IN ('Pending', 'Confirmed')
      AND StartTime < %s AND EndTime > %s
"""
MAINTENANCE_CONFLICT = """
    SELECT 1 FROM Maintenance
    WHERE MaintenanceStatus <> 'Completed'
      AND MaintenanceStart < %s AND (MaintenanceEnd IS NULL OR MaintenanceEnd > %s)
"""


def connect_database():
    return pymysql.connect(
        host=app.config["DB_HOST"],
        port=app.config["DB_PORT"],
        user=app.config["DB_USER"],
        password=app.config["DB_PASSWORD"],
        database=app.config["DB_NAME"],
        charset="utf8mb4",
        cursorclass=DictCursor,
        connect_timeout=5,
    )


def error_response(code, message, status):
    return jsonify(error={"code": code, "message": message}), status


def serialize_reservation(reservation):
    return {
        **reservation,
        "startTime": reservation["startTime"].isoformat(timespec="seconds"),
        "endTime": reservation["endTime"].isoformat(timespec="seconds"),
    }


def is_admin(cursor):
    # Login must set user_id in the signed session after verifying the user.
    user_id = session.get("user_id")
    if type(user_id) is not int or not 0 < user_id <= 2147483647:
        return False

    cursor.execute("SELECT Role FROM `User` WHERE UserID = %s", (user_id,))
    user = cursor.fetchone()
    return user is not None and user["Role"].strip().casefold() in {"admin", "administrator"}


def uncached_json(data):
    response = jsonify(data)
    response.cache_control.no_store = True
    return response


@app.errorhandler(HTTPException)
def handle_http_error(error):
    response = error.get_response()
    response.set_data(app.json.dumps({
        "error": {"code": error.name.lower().replace(" ", "_"), "message": error.description}
    }))
    response.content_type = "application/json"
    return response


@app.errorhandler(pymysql.MySQLError)
def handle_database_error(error):
    app.logger.error("Database operation failed: %s", error, exc_info=True)
    return error_response("database_error", "Database operation failed.", 503)


@app.after_request
def allow_frontend_origin(response):
    origin = app.config["FRONTEND_ORIGIN"]
    if origin:
        response.vary.add("Origin")
        if request.headers.get("Origin") == origin:
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
            response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return response


def query_id(name):
    value = request.args.get(name)
    if value is None:
        return None
    if value.isascii() and value.isdecimal() and len(value) <= 10:
        value = int(value)
        if 0 < value <= 2147483647:
            return value
    raise ValueError(f"{name} must be a positive integer ID.")


def parse_time_range(start, end):
    if not isinstance(start, str) or not isinstance(end, str):
        raise ValueError("startTime and endTime are required as YYYY-MM-DDTHH:MM:SS.")
    try:
        start_at = datetime.strptime(start, TIME_FORMAT)
        end_at = datetime.strptime(end, TIME_FORMAT)
    except ValueError:
        raise ValueError("Use YYYY-MM-DDTHH:MM:SS for startTime and endTime.") from None
    if start_at.year < 1000 or end_at.year < 1000:
        raise ValueError("Years must be between 1000 and 9999.")
    if start_at.strftime(TIME_FORMAT) != start or end_at.strftime(TIME_FORMAT) != end:
        raise ValueError("Use YYYY-MM-DDTHH:MM:SS for startTime and endTime.")
    if start_at >= end_at:
        raise ValueError("endTime must be later than startTime.")
    return start_at, end_at


@app.get("/api/equipment")
def list_equipment():
    try:
        category_id = query_id("categoryId")
        location_id = query_id("locationId")
        start = request.args.get("startTime")
        end = request.args.get("endTime")
        interval = parse_time_range(start, end) if start is not None or end is not None else None
    except ValueError as error:
        return error_response("invalid_request", str(error), 400)

    name = request.args.get("name", "").strip()
    query = """
        SELECT e.EquipmentID AS equipmentId, e.EquipmentName AS equipmentName,
               e.EquipmentStatus AS equipmentStatus, c.CategoryID AS categoryId,
               c.CategoryName AS categoryName, l.LocationID AS locationId,
               l.BuildingName AS buildingName, l.RoomNumber AS roomNumber
        FROM Equipment AS e
        JOIN EquipmentCategory AS c ON c.CategoryID = e.CategoryID
        JOIN LabLocation AS l ON l.LocationID = e.LocationID
        WHERE LOCATE(%s, e.EquipmentName) > 0
          AND (%s IS NULL OR e.CategoryID = %s)
          AND (%s IS NULL OR e.LocationID = %s)
    """
    parameters = [name, category_id, category_id, location_id, location_id]
    if interval:
        start_at, end_at = interval
        query += f"""
          AND e.EquipmentStatus = 'Available'
          AND NOT EXISTS ({RESERVATION_CONFLICT} AND EquipmentID = e.EquipmentID)
          AND NOT EXISTS ({MAINTENANCE_CONFLICT} AND EquipmentID = e.EquipmentID)
        """
        parameters.extend([end_at, start_at, end_at, start_at])

    with connect_database() as connection, connection.cursor() as cursor:
        cursor.execute(query + " ORDER BY e.EquipmentID", parameters)
        return jsonify(cursor.fetchall())


@app.get("/api/reservations")
def list_reservations():
    try:
        user_id = query_id("userId")
    except ValueError as error:
        return error_response("invalid_request", str(error), 400)

    with connect_database() as connection, connection.cursor() as cursor:
        cursor.execute(
            RESERVATION_FIELDS + """
            WHERE (%s IS NULL OR UserID = %s)
            ORDER BY StartTime, ReservationID
            """,
            (user_id, user_id),
        )
        reservations = cursor.fetchall()
    return jsonify([serialize_reservation(row) for row in reservations])


@app.get("/api/reservations/<int:reservation_id>")
def reservation_detail(reservation_id):
    if not 0 < reservation_id <= 2147483647:
        return error_response("invalid_request", "reservationId must be a positive integer ID.", 400)

    with connect_database() as connection, connection.cursor() as cursor:
        cursor.execute(RESERVATION_FIELDS + " WHERE ReservationID = %s", (reservation_id,))
        reservation = cursor.fetchone()
        if reservation is None:
            return error_response("reservation_not_found", "Reservation does not exist.", 404)

        result = serialize_reservation(reservation)
        if is_admin(cursor):
            prediction, _ = cancellation_prediction(cursor, reservation_id)
            result["cancellationRisk"] = prediction
    return uncached_json(result)


def cancellation_prediction(cursor, reservation_id):
    try:
        cursor.execute(queries.CANCEL_BY_ID, (reservation_id,))
    except pymysql.err.ProgrammingError as error:
        if error.args[0] != 1146:
            raise
        app.logger.warning("Cancellation prediction SQL view is unavailable")
        return None, ("prediction_unavailable", "Apply the cancellation features SQL script.", 503)

    features = cursor.fetchone()
    if features is None:
        return None, ("reservation_not_found", "Reservation does not exist.", 404)

    # Load the optional ML runtime only when serving a prediction.
    try:
        from ml.predictor import ModelNotTrainedError, predict_cancel
    except ImportError:
        app.logger.exception("Could not import the cancellation predictor")
        return None, ("prediction_unavailable", "Install the ML dependencies.", 503)

    try:
        return predict_cancel(features), None
    except ModelNotTrainedError:
        return None, ("model_not_trained", "Train the cancellation model before requesting a prediction.", 503)


@app.get("/api/reservations/<int:reservation_id>/cancellation-risk")
def reservation_cancellation_risk(reservation_id):
    if not 0 < reservation_id <= 2147483647:
        return error_response("invalid_request", "reservationId must be a positive integer ID.", 400)

    with connect_database() as connection, connection.cursor() as cursor:
        if not is_admin(cursor):
            return error_response("admin_required", "Administrator access is required.", 403)
        prediction, failure = cancellation_prediction(cursor, reservation_id)
    if failure is not None:
        return error_response(*failure)
    return uncached_json(prediction)


@app.post("/api/reservations")
def create_reservation():
    body = request.get_json()
    if not isinstance(body, dict):
        return error_response("invalid_request", "Expected a JSON object.", 400)

    user_id = body.get("userId")
    equipment_id = body.get("equipmentId")
    for name, value in (("userId", user_id), ("equipmentId", equipment_id)):
        if type(value) is not int or not 0 < value <= 2147483647:
            return error_response("invalid_request", f"{name} must be a positive integer ID.", 400)

    try:
        start_at, end_at = parse_time_range(body.get("startTime"), body.get("endTime"))
    except ValueError as error:
        return error_response("invalid_request", str(error), 400)

    with connect_database() as connection, connection.cursor() as cursor:
        # Lock the shared equipment row before reading conflicts. A second booking
        # for this equipment waits until this transaction commits or rolls back.
        cursor.execute(
            "SELECT EquipmentStatus FROM Equipment WHERE EquipmentID = %s FOR UPDATE",
            (equipment_id,),
        )
        equipment = cursor.fetchone()
        if equipment is None:
            return error_response("equipment_not_found", "Equipment does not exist.", 404)

        cursor.execute("SELECT 1 FROM `User` WHERE UserID = %s FOR SHARE", (user_id,))
        if cursor.fetchone() is None:
            return error_response("user_not_found", "User does not exist.", 404)

        interval = (end_at, start_at, equipment_id)
        cursor.execute(MAINTENANCE_CONFLICT + " AND EquipmentID = %s LIMIT 1", interval)
        if cursor.fetchone():
            return error_response("maintenance_conflict", "The equipment has overlapping maintenance.", 409)
        if equipment["EquipmentStatus"] != "Available":
            return error_response("equipment_unavailable", "The equipment is unavailable.", 409)

        cursor.execute(RESERVATION_CONFLICT + " AND EquipmentID = %s LIMIT 1", interval)
        if cursor.fetchone():
            return error_response("reservation_conflict", "The equipment is already booked for this period.", 409)

        cursor.execute(
            """
            INSERT INTO Reservation (UserID, EquipmentID, StartTime, EndTime, ReservationStatus)
            VALUES (%s, %s, %s, %s, 'Confirmed')
            """,
            (user_id, equipment_id, start_at, end_at),
        )
        reservation_id = cursor.lastrowid
        connection.commit()

    return jsonify(
        reservationId=reservation_id,
        userId=user_id,
        equipmentId=equipment_id,
        startTime=start_at.isoformat(timespec="seconds"),
        endTime=end_at.isoformat(timespec="seconds"),
        reservationStatus="Confirmed",
    ), 201
