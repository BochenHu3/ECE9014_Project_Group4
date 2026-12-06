from datetime import datetime

import pymysql
from flask import Blueprint, current_app, jsonify, request
from pymysql.cursors import DictCursor
from werkzeug.exceptions import HTTPException

from common.opening_hours import validate_booking_window


routes = Blueprint("core", __name__)

TIME_FORMAT = "%Y-%m-%dT%H:%M:%S"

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
    config = current_app.config
    return pymysql.connect(
        host=config["DB_HOST"],
        port=config["DB_PORT"],
        user=config["DB_USER"],
        password=config["DB_PASSWORD"],
        database=config["DB_NAME"],
        charset="utf8mb4",
        cursorclass=DictCursor,
        connect_timeout=5,
    )


def database_now(cursor):
    """Use the same MySQL clock as the reservation completion event."""
    cursor.execute("SELECT NOW() AS databaseNow")
    return cursor.fetchone()["databaseNow"]


def error_response(code, message, status):
    return jsonify(error={"code": code, "message": message}), status


@routes.app_errorhandler(HTTPException)
def handle_http_error(error):
    response = error.get_response()
    response.set_data(current_app.json.dumps({
        "error": {"code": error.name.lower().replace(" ", "_"), "message": error.description}
    }))
    response.content_type = "application/json"
    return response


@routes.app_errorhandler(pymysql.MySQLError)
def handle_database_error(error):
    current_app.logger.error("Database operation failed: %s", error, exc_info=True)
    return error_response("database_error", "Database operation failed.", 503)


@routes.after_app_request
def allow_frontend_origin(response):
    origin = current_app.config["FRONTEND_ORIGIN"]
    if origin:
        response.vary.add("Origin")
        if request.headers.get("Origin") == origin:
            response.headers["Access-Control-Allow-Origin"] = origin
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


@routes.get("/api/equipment")
def list_equipment():
    try:
        category_id = query_id("categoryId")
        location_id = query_id("locationId")
        start = request.args.get("startTime")
        end = request.args.get("endTime")
        interval = parse_time_range(start, end) if start is not None or end is not None else None
        if interval:
            validate_booking_window(*interval)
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


@routes.get("/api/reservations")
def list_reservations():
    try:
        user_id = query_id("userId")
    except ValueError as error:
        return error_response("invalid_request", str(error), 400)

    with connect_database() as connection, connection.cursor() as cursor:
        cursor.execute(
            """
            SELECT ReservationID AS reservationId, UserID AS userId, r.EquipmentID AS equipmentId,
                   e.EquipmentName AS equipmentName, StartTime AS startTime, EndTime AS endTime,
                   ReservationStatus AS reservationStatus,
                   (r.EndTime <= NOW()) AS isExpired
            FROM Reservation AS r
            JOIN Equipment AS e ON e.EquipmentID = r.EquipmentID
            WHERE (%s IS NULL OR UserID = %s)
            ORDER BY StartTime, ReservationID
            """,
            (user_id, user_id),
        )
        reservations = cursor.fetchall()
    for reservation in reservations:
        reservation["startTime"] = reservation["startTime"].isoformat(timespec="seconds")
        reservation["endTime"] = reservation["endTime"].isoformat(timespec="seconds")
        reservation["isExpired"] = bool(reservation["isExpired"])
    return jsonify(reservations)


@routes.post("/api/reservations")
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
        if start_at <= database_now(cursor):
            return error_response("past_reservation", "Reservation start time must be in the future.", 400)
        try:
            validate_booking_window(start_at, end_at)
        except ValueError as error:
            return error_response("outside_opening_hours", str(error), 400)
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

        # Validate against the database clock after taking the equipment lock.
        # The event only completes bookings; it cannot legitimize past bookings.
        if start_at <= database_now(cursor):
            return error_response("past_reservation", "Reservation start time must be in the future.", 400)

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
