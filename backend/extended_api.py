"""Additive Flask API module. Run from repository root:
python -m flask --app backend.extended_api run --port 5001
The original Flask app is reused; reservation lifecycle checks are shared.
"""
import os
from datetime import datetime, date, timedelta
from functools import wraps
from contextlib import contextmanager
from decimal import Decimal
import re

import click
import pymysql
from flask import request, jsonify, session, g
from werkzeug.security import generate_password_hash, check_password_hash
from backend.app import app, connect_database, parse_time_range, query_id, database_now
from ml import queries
from common.opening_hours import (OPENING_HOURS_DESCRIPTION, total_opening_hours,
                                  validate_booking_window)

# The old UI is intentionally supported only in explicitly enabled local demo mode.
DEMO = os.getenv('MAKERSPACE_DEMO_MODE', '0') == '1'
app.config.update(SECRET_KEY=os.getenv('FLASK_SECRET_KEY'),
                  SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Lax',
                  SESSION_COOKIE_SECURE=os.getenv('SESSION_COOKIE_SECURE', '0') == '1')
ADMIN = {'admin', 'administrator'}
ROLES = {'Student', 'Staff', 'Faculty', 'Admin', 'Administrator'}
ACTIVE = {'Pending', 'Confirmed'}
MAINT_STATES = {'Scheduled', 'In Progress', 'Completed'}
FMT = '%Y-%m-%dT%H:%M:%S'
USER_SQL = '''SELECT UserID AS userId, FirstName AS firstName, LastName AS lastName,
 Email AS email, Role AS role, RegistrationDate AS registrationDate FROM `User`'''
RES_SQL = '''SELECT r.ReservationID AS reservationId, r.UserID AS userId,
 r.EquipmentID AS equipmentId, e.EquipmentName AS equipmentName,
 r.StartTime AS startTime, r.EndTime AS endTime, r.ReservationStatus AS reservationStatus,
 (r.EndTime <= NOW()) AS isExpired
 FROM Reservation r JOIN Equipment e ON e.EquipmentID=r.EquipmentID'''
MAINT_SQL = '''SELECT m.MaintenanceID AS maintenanceId, m.EquipmentID AS equipmentId,
 e.EquipmentName AS equipmentName, m.MaintenanceStart AS maintenanceStart,
 m.MaintenanceEnd AS maintenanceEnd, m.MaintenanceDescription AS maintenanceDescription,
 m.MaintenanceStatus AS maintenanceStatus FROM Maintenance m
 JOIN Equipment e ON e.EquipmentID=m.EquipmentID'''

class ApiError(Exception):
    def __init__(self, code, message, status=400):
        self.code, self.message, self.status = code, message, status

@app.errorhandler(ApiError)
def handle_api_error(exc):
    return jsonify(error={'code': exc.code, 'message': exc.message}), exc.status

@app.errorhandler(ValueError)
def handle_value_error(exc):
    return jsonify(error={'code': 'invalid_request', 'message': str(exc)}), 400

@contextmanager
def db(write=False):
    with connect_database() as con, con.cursor() as cur:
        if write:
            cur.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        try:
            yield cur
            if write:
                con.commit()
        except Exception:
            con.rollback()
            raise

def all_rows(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchall()

def one(cur, sql, params=()):
    cur.execute(sql, params)
    return cur.fetchone()

def clean(value):
    if isinstance(value, datetime): return value.isoformat(timespec='seconds')
    if isinstance(value, date): return value.isoformat()
    if isinstance(value, Decimal): return float(value)
    if isinstance(value, dict): return {k: clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)): return [clean(v) for v in value]
    return value

def reply(data, status=200):
    return jsonify(clean(data)), status

def fail(code, message, status=400):
    raise ApiError(code, message, status)

def obj():
    value = request.get_json(silent=True)
    if not isinstance(value, dict): fail('invalid_request', 'Expected a JSON object.')
    return value

def ident(value, name='ID'):
    if type(value) is not int or not 0 < value <= 2147483647:
        fail('invalid_request', f'{name} must be a positive integer.')
    return value

def string(value, name, length, optional=False):
    if optional and value is None: return None
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > length:
        fail('invalid_request', f'{name} must contain 1–{length} characters.')
    return value.strip()

def email_value(value):
    email = string(value, 'email', 255).lower()
    if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email):
        fail('invalid_request', 'Enter a valid email address.')
    return email

def password_value(value):
    if not isinstance(value, str) or not 12 <= len(value) <= 128:
        fail('invalid_request', 'Password must contain 12–128 characters.')
    return value

def role_value(value):
    if not isinstance(value, str) or value not in ROLES:
        fail('invalid_request', 'Invalid user role.')
    return value

def current_user():
    if 'identity' not in g:
        uid = session.get('user_id')
        g.identity = None
        if type(uid) is int and uid > 0:
            with db() as cur:
                g.identity = one(cur, USER_SQL + ' WHERE UserID=%s', (uid,))
    return g.identity

def is_admin(user):
    return bool(user and user['role'].strip().casefold() in ADMIN)

def require_user():
    user = current_user()
    if not user: fail('authentication_required', 'Please sign in.', 401)
    return user

def require_admin():
    user = require_user()
    if not is_admin(user): fail('admin_required', 'Administrator access is required.', 403)
    return user

def admin_only(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        require_admin()
        return fn(*args, **kwargs)
    return wrapped

def owner_or_admin(uid):
    user = require_user()
    if user['userId'] != uid and not is_admin(user):
        fail('forbidden', 'You cannot access another user’s reservation or profile.', 403)
    return user

def require_secret():
    if not app.secret_key or len(app.secret_key) < 32:
        fail('auth_not_configured', 'Set a random FLASK_SECRET_KEY of at least 32 characters.', 503)

# Run after the original CORS hook, without changing its source file.
def extended_headers(response):
    origin = app.config.get('FRONTEND_ORIGIN')
    if origin and request.headers.get('Origin') == origin:
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers['Access-Control-Allow-Credentials'] = 'true'
        response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PATCH, OPTIONS'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        response.vary.add('Origin')
    if request.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response
app.after_request_funcs.setdefault(None, []).insert(0, extended_headers)

@app.before_request
def protect_api():
    if not request.path.startswith('/api/') or request.method == 'OPTIONS': return
    if request.method in {'POST', 'PATCH', 'PUT', 'DELETE'}:
        origin = request.headers.get('Origin')
        if origin and origin not in {app.config.get('FRONTEND_ORIGIN'), request.host_url.rstrip('/')}:
            fail('origin_forbidden', 'Request origin is not allowed.', 403)
        if not request.is_json:
            fail('invalid_request', 'Content-Type must be application/json.', 415)
    # Retain old demo UI routes only with explicit opt-in; never bypass admin APIs.
    if request.path == '/api/reservations':
        user = current_user()
        if not user and DEMO: return
        user = require_user()
        if not is_admin(user):
            if request.method == 'GET':
                # Override old unscoped list for ordinary signed-in users.
                uid = query_id('userId')
                if uid is not None and uid != user['userId']:
                    fail('forbidden', 'You may only view your own reservations.', 403)
                with db() as cur:
                    return reply(all_rows(cur, RES_SQL + ' WHERE r.UserID=%s ORDER BY r.StartTime,r.ReservationID', (user['userId'],)))
            if request.method == 'POST' and obj().get('userId') != user['userId']:
                fail('forbidden', 'You may only book for yourself.', 403)
    if request.path.endswith('/cancellation-risk'):
        require_admin()

# Route registration avoids replacing routes if teammates have already implemented them.
def route(path, method='GET'):
    def decorator(fn):
        if not any(r.rule == path and method in r.methods for r in app.url_map.iter_rules()):
            app.add_url_rule(path, 'extended_' + fn.__name__, fn, methods=[method])
        return fn
    return decorator

# Authentication uses an additive credential table. Existing User rows are preserved.
AUTH_DDL = '''CREATE TABLE IF NOT EXISTS UserCredential (
 UserID INT PRIMARY KEY, PasswordHash VARCHAR(255) NOT NULL,
 LoginEmail VARCHAR(255) NOT NULL UNIQUE,
 FOREIGN KEY (UserID) REFERENCES `User`(UserID) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4'''

@app.cli.command('init-auth')
def init_auth():
    """Create the separate password table; no existing data is deleted."""
    with db(write=True) as cur: cur.execute(AUTH_DDL)
    click.echo('UserCredential table ready.')

@app.cli.command('set-user-password')
@click.argument('user_id', type=int)
@click.option('--admin', is_flag=True, help='Explicitly promote this existing user to Admin.')
@click.password_option(confirmation_prompt=True)
def set_user_password(user_id, admin, password):
    """Set credentials for an existing seed user; optional admin promotion."""
    if not 12 <= len(password) <= 128: raise click.ClickException('Use 12–128 characters.')
    with db(write=True) as cur:
        user = one(cur, USER_SQL + ' WHERE UserID=%s FOR UPDATE', (user_id,))
        if not user: raise click.ClickException('User not found.')
        email = user['email'].strip().lower()
        duplicate = one(cur, 'SELECT UserID FROM UserCredential WHERE LoginEmail=%s AND UserID<>%s', (email,user_id))
        if duplicate: raise click.ClickException('Email already assigned to another login.')
        existing = one(cur, 'SELECT UserID FROM UserCredential WHERE UserID=%s', (user_id,))
        hashed = generate_password_hash(password)
        if existing:
            cur.execute('UPDATE UserCredential SET LoginEmail=%s,PasswordHash=%s WHERE UserID=%s', (email,hashed,user_id))
        else:
            cur.execute('INSERT INTO UserCredential(UserID,LoginEmail,PasswordHash) VALUES (%s,%s,%s)', (user_id,email,hashed))
        if admin: cur.execute("UPDATE `User` SET Role='Admin' WHERE UserID=%s", (user_id,))
    click.echo('Credentials saved; password stored as a hash.')

@route('/api/login','POST')
def login():
    require_secret()
    data = obj()
    email = email_value(data.get('email'))
    pw = data.get('password')
    if not isinstance(pw,str) or len(pw)>128: fail('invalid_credentials','Invalid email or password.',401)
    with db() as cur:
        row = one(cur, 'SELECT UserID AS userId,PasswordHash AS passwordHash FROM UserCredential WHERE LoginEmail=%s',(email,))
        if not row or not check_password_hash(row['passwordHash'],pw):
            fail('invalid_credentials','Invalid email or password.',401)
        user = one(cur, USER_SQL+' WHERE UserID=%s',(row['userId'],))
    session.clear(); session['user_id']=user['userId']
    return reply(user)

@route('/api/logout','POST')
def logout():
    require_secret(); session.clear()
    return reply({'message':'Signed out.'})

@route('/api/me')
def me(): return reply(require_user())

@route('/api/users')
@admin_only
def users():
    role = request.args.get('role') or None
    name = request.args.get('name','').strip()
    if role: role_value(role)
    with db() as cur:
        return reply(all_rows(cur, USER_SQL+''' WHERE (%s IS NULL OR Role=%s)
        AND LOCATE(%s, CONCAT(FirstName,' ',LastName,' ',Email))>0 ORDER BY UserID''',(role,role,name)))

@route('/api/users/<int:user_id>')
def user_detail(user_id):
    ident(user_id); owner_or_admin(user_id)
    with db() as cur: row = one(cur, USER_SQL+' WHERE UserID=%s',(user_id,))
    if not row: fail('user_not_found','User not found.',404)
    return reply(row)

@route('/api/users','POST')
def register_user():
    data=obj(); first=string(data.get('firstName'),'firstName',50); last=string(data.get('lastName'),'lastName',50)
    email=email_value(data.get('email')); pw=password_value(data.get('password'))
    role=role_value(data.get('role','Student'))
    if role!='Student': require_admin()
    hashed=generate_password_hash(pw)
    try:
        with db(write=True) as cur:
            if one(cur,'SELECT UserID FROM `User` WHERE LOWER(Email)=%s LIMIT 1',(email,)):
                fail('email_exists','Email already exists.',409)
            cur.execute('INSERT INTO `User`(FirstName,LastName,Email,Role,RegistrationDate) VALUES(%s,%s,%s,%s,CURDATE())',(first,last,email,role))
            uid=cur.lastrowid
            cur.execute('INSERT INTO UserCredential(UserID,LoginEmail,PasswordHash) VALUES(%s,%s,%s)',(uid,email,hashed))
            row=one(cur,USER_SQL+' WHERE UserID=%s',(uid,))
    except pymysql.err.IntegrityError as exc:
        if exc.args[0]==1062: fail('email_exists','Email already exists.',409)
        raise
    return reply(row,201)

@route('/api/users/<int:user_id>','PATCH')
def update_user(user_id):
    ident(user_id); actor=owner_or_admin(user_id); data=obj()
    if not data or set(data)-{'firstName','lastName','email','role','password'}:
        fail('invalid_request','Provide valid profile fields.')
    try:
        with db(write=True) as cur:
            row=one(cur,USER_SQL+' WHERE UserID=%s FOR UPDATE',(user_id,))
            if not row: fail('user_not_found','User not found.',404)
            first=string(data.get('firstName',row['firstName']),'firstName',50)
            last=string(data.get('lastName',row['lastName']),'lastName',50)
            email=email_value(data.get('email',row['email']))
            role=row['role']
            if 'role' in data:
                if not is_admin(actor): fail('admin_required','Only administrators can change roles.',403)
                role=role_value(data['role'])
                if user_id==actor['userId'] and role.casefold() not in ADMIN:
                    fail('invalid_role','You cannot remove your own administrator role.',409)
            if one(cur,'SELECT UserID FROM `User` WHERE LOWER(Email)=%s AND UserID<>%s LIMIT 1',(email,user_id)):
                fail('email_exists','Email already exists.',409)
            cur.execute('UPDATE `User` SET FirstName=%s,LastName=%s,Email=%s,Role=%s WHERE UserID=%s',(first,last,email,role,user_id))
            cred=one(cur,'SELECT UserID FROM UserCredential WHERE UserID=%s',(user_id,))
            if 'password' in data:
                hashed=generate_password_hash(password_value(data['password']))
                if cred: cur.execute('UPDATE UserCredential SET LoginEmail=%s,PasswordHash=%s WHERE UserID=%s',(email,hashed,user_id))
                else: cur.execute('INSERT INTO UserCredential(UserID,LoginEmail,PasswordHash) VALUES(%s,%s,%s)',(user_id,email,hashed))
            elif cred: cur.execute('UPDATE UserCredential SET LoginEmail=%s WHERE UserID=%s',(email,user_id))
            row=one(cur,USER_SQL+' WHERE UserID=%s',(user_id,))
    except pymysql.err.IntegrityError as exc:
        if exc.args[0]==1062: fail('email_exists','Email already exists.',409)
        raise
    return reply(row)

@route('/api/categories')
def categories():
    with db() as cur:
        return reply(all_rows(cur,'SELECT CategoryID AS categoryId,CategoryName AS categoryName,CategoryDescription AS categoryDescription FROM EquipmentCategory ORDER BY CategoryID'))

@route('/api/locations')
def locations():
    with db() as cur:
        return reply(all_rows(cur,'SELECT LocationID AS locationId,BuildingName AS buildingName,RoomNumber AS roomNumber,LocationDescription AS locationDescription FROM LabLocation ORDER BY LocationID'))

# Existing models remain optional; failures produce actionable errors, never fake predictions.
def ml_call(fn):
    try:
        from ml import predictor
        return fn(predictor)
    except ImportError:
        fail('prediction_unavailable','Install ML dependencies.',503)
    except pymysql.err.ProgrammingError as exc:
        if exc.args[0] in (1146,1356): fail('prediction_unavailable','Install the ML feature SQL views.',503)
        raise
    except Exception as exc:
        if exc.__class__.__name__=='ModelNotTrainedError':
            fail('model_not_trained','Train the matching ML model first.',503)
        raise

def cancellation_risk(reservation_id):
    with db() as cur:
        booking = one(cur, "SELECT ReservationStatus, (EndTime <= NOW()) AS isExpired "
                      "FROM Reservation WHERE ReservationID=%s", (reservation_id,))
    if booking is None:
        fail('reservation_not_found', 'Reservation does not exist.', 404)
    if booking['ReservationStatus'] not in ACTIVE or booking['isExpired']:
        fail('invalid_status', 'Cancellation risk is only available for active, unexpired reservations.', 409)
    def run(predictor):
        with db() as cur: row=one(cur,queries.CANCEL_BY_ID,(reservation_id,))
        if row is None: fail('reservation_not_found','Reservation does not exist.',404)
        return predictor.predict_cancel(row)
    return ml_call(run)

# Safely replace the insecure legacy risk endpoint at runtime only.
# Keep its URL and JSON contract unchanged.
for rule in list(app.url_map.iter_rules()):
    if rule.rule=='/api/reservations/<int:reservation_id>/cancellation-risk' and 'GET' in rule.methods:
        def secure_risk(reservation_id):
            require_admin(); ident(reservation_id,'reservationId')
            return reply(cancellation_risk(reservation_id))
        app.view_functions[rule.endpoint]=secure_risk

@route('/api/reservations/<int:reservation_id>')
def reservation_detail(reservation_id):
    ident(reservation_id); require_user()
    with db() as cur: row=one(cur,RES_SQL+' WHERE r.ReservationID=%s',(reservation_id,))
    if not row: fail('reservation_not_found','Reservation not found.',404)
    actor=owner_or_admin(row['userId'])
    row['isExpired']=bool(row['isExpired'])
    if is_admin(actor) and row['reservationStatus'] in ACTIVE and not row['isExpired']:
        try: row['cancellationRisk']=cancellation_risk(reservation_id)
        except ApiError as exc:
            # Booking may have ended while the detail request was in flight.
            if exc.status not in (409,503): raise
            row['cancellationRisk']=None
    return reply(row)

def lock_equipment(cur, ids):
    found={}
    for eid in sorted(set(ids)):
        row=one(cur,'SELECT EquipmentID,EquipmentStatus FROM Equipment WHERE EquipmentID=%s FOR UPDATE',(eid,))
        if not row: fail('equipment_not_found','Equipment does not exist.',404)
        found[eid]=row['EquipmentStatus']
    return found

def check_booking(cur,eid,start,end,exclude_id):
    if one(cur,'''SELECT MaintenanceID FROM Maintenance WHERE EquipmentID=%s
        AND MaintenanceStatus<>'Completed' AND MaintenanceStart<%s
        AND (MaintenanceEnd IS NULL OR MaintenanceEnd>%s) LIMIT 1''',(eid,end,start)):
        fail('maintenance_conflict','Equipment has overlapping maintenance.',409)
    if one(cur,'''SELECT ReservationID FROM Reservation WHERE EquipmentID=%s
        AND ReservationID<>%s AND ReservationStatus IN ('Pending','Confirmed')
        AND StartTime<%s AND EndTime>%s LIMIT 1''',(eid,exclude_id,end,start)):
        fail('reservation_conflict','Equipment is already booked for this period.',409)

@route('/api/reservations/<int:reservation_id>','PATCH')
def update_reservation(reservation_id):
    ident(reservation_id); require_user(); data=obj()
    if not data or set(data)-{'equipmentId','startTime','endTime'}:
        fail('invalid_request','Provide equipmentId, startTime or endTime. Use the cancel endpoint to cancel.')
    with db(write=True) as cur:
        prior=one(cur,RES_SQL+' WHERE r.ReservationID=%s',(reservation_id,))
        if not prior: fail('reservation_not_found','Reservation not found.',404)
        owner_or_admin(prior['userId'])
        eid=ident(data.get('equipmentId',prior['equipmentId']),'equipmentId')
        statuses=lock_equipment(cur,[prior['equipmentId'],eid])
        row=one(cur,'SELECT * FROM Reservation WHERE ReservationID=%s FOR UPDATE',(reservation_id,))
        if not row: fail('reservation_not_found','Reservation not found.',404)
        if row['EquipmentID']!=prior['equipmentId']: fail('concurrent_change','Reservation changed; retry.',409)
        if row['ReservationStatus'] not in ACTIVE: fail('invalid_status','Only pending or confirmed bookings can be edited.',409)
        if row['EndTime'] <= database_now(cur):
            fail('reservation_ended','An ended reservation cannot be edited.',409)
        start,end=parse_time_range(data.get('startTime',clean(row['StartTime'])),data.get('endTime',clean(row['EndTime'])))
        if statuses[eid]!='Available': fail('equipment_unavailable','Equipment is unavailable.',409)
        check_booking(cur,eid,start,end,reservation_id)
        now=database_now(cur)
        if row['EndTime'] <= now:
            fail('reservation_ended','An ended reservation cannot be edited.',409)
        if start <= now:
            fail('past_reservation','Reservation start time must be in the future.',400)
        try:
            validate_booking_window(start, end)
        except ValueError as exc:
            fail('outside_opening_hours', str(exc), 400)
        cur.execute('UPDATE Reservation SET EquipmentID=%s,StartTime=%s,EndTime=%s WHERE ReservationID=%s',(eid,start,end,reservation_id))
        result=one(cur,RES_SQL+' WHERE r.ReservationID=%s',(reservation_id,))
    return reply(result)

@route('/api/reservations/<int:reservation_id>/cancel','PATCH')
def cancel_reservation(reservation_id):
    ident(reservation_id); require_user(); obj()
    with db(write=True) as cur:
        row=one(cur,'SELECT * FROM Reservation WHERE ReservationID=%s FOR UPDATE',(reservation_id,))
        if not row: fail('reservation_not_found','Reservation not found.',404)
        owner_or_admin(row['UserID'])
        if row['ReservationStatus'] not in ACTIVE and row['ReservationStatus']!='Cancelled':
            fail('invalid_status','Only pending or confirmed bookings can be cancelled.',409)
        # An already-cancelled record remains cancelled (idempotent retry).
        # Check the DB clock under the row lock, even before the event runs.
        if row['ReservationStatus'] != 'Cancelled':
            if row['EndTime'] <= database_now(cur):
                fail('reservation_ended','An ended reservation cannot be cancelled.',409)
            cur.execute("UPDATE Reservation SET ReservationStatus='Cancelled' WHERE ReservationID=%s",(reservation_id,))
        result=one(cur,RES_SQL+' WHERE r.ReservationID=%s',(reservation_id,))
    return reply(result)

# Maintenance. The existing booking code treats any non-Completed maintenance as blocking.
# To preserve that behavior, this API supports Scheduled/In Progress/Completed only.

def maintenance_fields(data, old=None):
    old=old or {}
    eid=ident(data.get('equipmentId',old.get('EquipmentID')),'equipmentId')
    start=data.get('maintenanceStart',clean(old.get('MaintenanceStart')))
    end=data.get('maintenanceEnd',clean(old.get('MaintenanceEnd')))
    if end is None or end=='':
        if not isinstance(start,str): fail('invalid_request','maintenanceStart is required.')
        parsed=datetime.strptime(start,FMT)
        if parsed.year<1000 or clean(parsed)!=start: fail('invalid_request','Use YYYY-MM-DDTHH:MM:SS.')
        start,end=parsed,None
    else: start,end=parse_time_range(start,end)
    description=string(data.get('maintenanceDescription',old.get('MaintenanceDescription')),'maintenanceDescription',255,True)
    status=data.get('maintenanceStatus',old.get('MaintenanceStatus','Scheduled'))
    if not isinstance(status,str) or status not in MAINT_STATES: fail('invalid_request','Use Scheduled, In Progress or Completed.')
    if status=='Completed' and end is None: fail('invalid_request','Completed maintenance requires an end time.')
    return eid,start,end,description,status

def check_maintenance(cur,eid,start,end,mid,status):
    if status=='Completed': return
    until=end or datetime(9999,12,31,23,59,59)
    if one(cur,'''SELECT ReservationID FROM Reservation WHERE EquipmentID=%s
        AND ReservationStatus IN ('Pending','Confirmed') AND StartTime<%s AND EndTime>%s LIMIT 1''',(eid,until,start)):
        fail('reservation_conflict','Maintenance overlaps an active reservation.',409)
    if one(cur,'''SELECT MaintenanceID FROM Maintenance WHERE EquipmentID=%s AND MaintenanceID<>%s
        AND MaintenanceStatus<>'Completed' AND MaintenanceStart<%s
        AND (MaintenanceEnd IS NULL OR MaintenanceEnd>%s) LIMIT 1''',(eid,mid,until,start)):
        fail('maintenance_conflict','Maintenance periods overlap.',409)

def sync_equipment(cur,eid):
    active=one(cur,"SELECT MaintenanceID FROM Maintenance WHERE EquipmentID=%s AND MaintenanceStatus='In Progress' LIMIT 1",(eid,))
    if active:
        cur.execute("UPDATE Equipment SET EquipmentStatus='Maintenance' WHERE EquipmentID=%s",(eid,))
    else:
        cur.execute("UPDATE Equipment SET EquipmentStatus='Available' WHERE EquipmentID=%s AND EquipmentStatus='Maintenance'",(eid,))

@route('/api/maintenance')
@admin_only
def maintenance_list():
    eid=query_id('equipmentId'); status=request.args.get('status') or None
    if status and status not in MAINT_STATES: fail('invalid_request','Invalid maintenance status.')
    with db() as cur:
        return reply(all_rows(cur,MAINT_SQL+''' WHERE (%s IS NULL OR m.EquipmentID=%s)
            AND (%s IS NULL OR m.MaintenanceStatus=%s) ORDER BY m.MaintenanceStart DESC,m.MaintenanceID DESC''',(eid,eid,status,status)))

@route('/api/maintenance/<int:maintenance_id>')
@admin_only
def maintenance_detail(maintenance_id):
    ident(maintenance_id)
    with db() as cur: row=one(cur,MAINT_SQL+' WHERE m.MaintenanceID=%s',(maintenance_id,))
    if not row: fail('maintenance_not_found','Maintenance record not found.',404)
    return reply(row)

@route('/api/maintenance','POST')
@admin_only
def create_maintenance():
    data=obj(); eid,start,end,description,status=maintenance_fields(data)
    with db(write=True) as cur:
        lock_equipment(cur,[eid]); check_maintenance(cur,eid,start,end,0,status)
        cur.execute('''INSERT INTO Maintenance(EquipmentID,MaintenanceStart,MaintenanceEnd,MaintenanceDescription,MaintenanceStatus)
            VALUES(%s,%s,%s,%s,%s)''',(eid,start,end,description,status))
        mid=cur.lastrowid
        if status=='In Progress': sync_equipment(cur,eid)
        result=one(cur,MAINT_SQL+' WHERE m.MaintenanceID=%s',(mid,))
    return reply(result,201)

@route('/api/maintenance/<int:maintenance_id>','PATCH')
@admin_only
def update_maintenance(maintenance_id):
    ident(maintenance_id); data=obj()
    if not data or set(data)-{'equipmentId','maintenanceStart','maintenanceEnd','maintenanceDescription','maintenanceStatus'}:
        fail('invalid_request','Provide valid maintenance fields.')
    with db(write=True) as cur:
        prior=one(cur,'SELECT * FROM Maintenance WHERE MaintenanceID=%s',(maintenance_id,))
        if not prior: fail('maintenance_not_found','Maintenance record not found.',404)
        eid=ident(data.get('equipmentId',prior['EquipmentID']),'equipmentId')
        lock_equipment(cur,[prior['EquipmentID'],eid])
        row=one(cur,'SELECT * FROM Maintenance WHERE MaintenanceID=%s FOR UPDATE',(maintenance_id,))
        if not row or row['EquipmentID']!=prior['EquipmentID']: fail('concurrent_change','Maintenance changed; retry.',409)
        eid,start,end,description,status=maintenance_fields(data,row)
        check_maintenance(cur,eid,start,end,maintenance_id,status)
        cur.execute('''UPDATE Maintenance SET EquipmentID=%s,MaintenanceStart=%s,MaintenanceEnd=%s,
            MaintenanceDescription=%s,MaintenanceStatus=%s WHERE MaintenanceID=%s''',(eid,start,end,description,status,maintenance_id))
        if row['MaintenanceStatus']=='In Progress': sync_equipment(cur,row['EquipmentID'])
        if status=='In Progress': sync_equipment(cur,eid)
        result=one(cur,MAINT_SQL+' WHERE m.MaintenanceID=%s',(maintenance_id,))
    return reply(result)

# Analytics: interval overlap is clipped to the selected dates; cancelled bookings excluded from hours.
def date_range():
    try:
        end=date.fromisoformat(request.args.get('endDate') or date.today().isoformat())
        start=date.fromisoformat(request.args.get('startDate') or (end-timedelta(days=29)).isoformat())
        stop=end+timedelta(days=1)
    except (ValueError,OverflowError): fail('invalid_request','Use YYYY-MM-DD dates.')
    if start.year<1000 or end<start or (end-start).days>365:
        fail('invalid_request','Choose an ordered interval of at most 366 days.')
    return start,stop,(stop-start).days

@route('/api/analytics/equipment')
@admin_only
def equipment_analytics():
    start,stop,days=date_range(); cid=query_id('categoryId'); lid=query_id('locationId')
    grouping=request.args.get('groupBy','category')
    # Whitelisted SQL fragments only; user values remain parameterized.
    groups={'category':('c.CategoryID','c.CategoryName'), 'location':('l.LocationID',"CONCAT(l.BuildingName,' - Room ',l.RoomNumber)"), 'equipment':('e.EquipmentID','e.EquipmentName')}
    if grouping not in groups: fail('invalid_request','groupBy must be category, location or equipment.')
    gid,label=groups[grouping]
    sql=f'''SELECT {gid} AS groupId,{label} AS groupName,
        COUNT(DISTINCT e.EquipmentID) AS equipmentCount,COUNT(r.ReservationID) AS reservationCount,
        COALESCE(SUM(CASE WHEN r.ReservationStatus IN ('Pending','Confirmed','Completed') THEN
          TIMESTAMPDIFF(SECOND,GREATEST(r.StartTime,%s),LEAST(r.EndTime,%s))/3600.0 ELSE 0 END),0) AS reservedHours,
        COALESCE(SUM(CASE WHEN r.ReservationStatus='Completed' THEN
          TIMESTAMPDIFF(SECOND,GREATEST(r.StartTime,%s),LEAST(r.EndTime,%s))/3600.0 ELSE 0 END),0) AS completedHours
        FROM Equipment e JOIN EquipmentCategory c ON c.CategoryID=e.CategoryID
        JOIN LabLocation l ON l.LocationID=e.LocationID
        LEFT JOIN Reservation r ON r.EquipmentID=e.EquipmentID AND r.StartTime<%s AND r.EndTime>%s AND r.EndTime>r.StartTime
        WHERE (%s IS NULL OR c.CategoryID=%s) AND (%s IS NULL OR l.LocationID=%s)
        GROUP BY {gid},{label} ORDER BY {gid}'''
    # Check legacy booking windows using the SAME calendar as new bookings and ML.
    # Preserve the original aggregate hours and counts; never silently rewrite history.
    audit_sql=f'''SELECT {gid} AS groupId,r.ReservationID AS reservationId,
        r.StartTime AS startTime,r.EndTime AS endTime,r.ReservationStatus AS reservationStatus
        FROM Reservation r JOIN Equipment e ON e.EquipmentID=r.EquipmentID
        JOIN EquipmentCategory c ON c.CategoryID=e.CategoryID
        JOIN LabLocation l ON l.LocationID=e.LocationID
        WHERE r.StartTime<%s AND r.EndTime>%s
          AND r.ReservationStatus IN ('Pending','Confirmed','Completed')
          AND (%s IS NULL OR c.CategoryID=%s) AND (%s IS NULL OR l.LocationID=%s)'''
    with db() as cur:
        rows=all_rows(cur,sql,(start,stop,start,stop,stop,start,cid,cid,lid,lid))
        bookings=all_rows(cur,audit_sql,(stop,start,cid,cid,lid,lid))
    invalid={}
    for booking in bookings:
        try:
            validate_booking_window(booking['startTime'],booking['endTime'])
        except ValueError:
            count=invalid.setdefault(booking['groupId'],[0,0])
            count[0]+=1
            if booking['reservationStatus']=='Completed': count[1]+=1
    open_hours=total_opening_hours(start,stop)
    for row in rows:
        capacity=row['equipmentCount']*open_hours
        invalid_reserved,invalid_completed=invalid.get(row['groupId'],(0,0))
        reserved=float(row['reservedHours']); completed=float(row['completedHours'])
        row['capacityHours']=capacity
        row['reservedHours']=round(reserved,2)
        row['completedHours']=round(completed,2)
        row['outsideOpeningHoursCount']=invalid_reserved
        row['outsideOpeningHoursCompletedCount']=invalid_completed
        # A >100% rate also flags inconsistent imported/overlapping bookings.
        # Do not clamp it to 100% or present a misleading utilization result.
        row['utilizationRate']=round(completed/capacity,6) if capacity and not invalid_completed and 0<=completed<=capacity+1e-8 else None
        row['reservedUtilizationRate']=round(reserved/capacity,6) if capacity and not invalid_reserved and 0<=reserved<=capacity+1e-8 else None
        row['utilizationDataIssue']=bool(invalid_reserved or reserved>capacity+1e-8 or completed>capacity+1e-8)
    return reply({'groupBy':grouping,'startDate':start,'endDate':stop-timedelta(days=1),
        'openingHoursPerEquipment':open_hours,
        'capacityDefinition':OPENING_HOURS_DESCRIPTION+' Capacity is nominal opening time × current equipment count; maintenance downtime is not deducted. Completed bookings proxy actual use. N/A means zero capacity or inconsistent historical data; raw booking hours are preserved.', 'rows':rows})

@route('/api/analytics/users')
@admin_only
def user_analytics():
    start,stop,_=date_range(); role=request.args.get('role') or None; uid=query_id('userId')
    grouping=request.args.get('groupBy','user')
    if role: role_value(role)
    groups={'user':('u.UserID',"CONCAT(u.FirstName,' ',u.LastName)", 'u.Role'), 'role':('u.Role','u.Role','u.Role')}
    if grouping not in groups: fail('invalid_request','groupBy must be user or role.')
    gid,label,role_expr=groups[grouping]
    sql=f'''SELECT {gid} AS groupId,{label} AS groupName,{role_expr} AS role,
        COUNT(DISTINCT u.UserID) AS userCount,COUNT(r.ReservationID) AS reservationCount,
        SUM(CASE WHEN r.ReservationStatus='Cancelled' THEN 1 ELSE 0 END) AS cancelledCount,
        COALESCE(SUM(CASE WHEN r.ReservationStatus IN ('Pending','Confirmed','Completed') THEN
        TIMESTAMPDIFF(SECOND,GREATEST(r.StartTime,%s),LEAST(r.EndTime,%s))/3600.0 ELSE 0 END),0) AS totalReservedHours
        FROM `User` u LEFT JOIN Reservation r ON r.UserID=u.UserID AND r.StartTime<%s AND r.EndTime>%s AND r.EndTime>r.StartTime
        WHERE (%s IS NULL OR u.Role=%s) AND (%s IS NULL OR u.UserID=%s)
        GROUP BY {gid},{label},{role_expr} ORDER BY reservationCount DESC,groupId'''
    with db() as cur: rows=all_rows(cur,sql,(start,stop,stop,start,role,role,uid,uid))
    for row in rows: row['totalReservedHours']=round(float(row['totalReservedHours']),2)
    return reply({'groupBy':grouping,'startDate':start,'endDate':stop-timedelta(days=1),'rows':rows})

@route('/api/predictions/demand')
@admin_only
def demand_predictions():
    cid=query_id('categoryId')
    if cid is None: fail('invalid_request','categoryId is required.')
    try: days=int(request.args.get('days','7'))
    except ValueError: fail('invalid_request','days must be an integer from 1 to 7.')
    if not 1<=days<=7: fail('invalid_request','days must be 1–7.')
    def run(predictor):
        with db() as cur:
            if not one(cur,'SELECT CategoryID FROM EquipmentCategory WHERE CategoryID=%s',(cid,)):
                fail('category_not_found','Category not found.',404)
            count=one(cur,queries.CATEGORY_EQUIPMENT_COUNT,(cid,))['nEquipment']
            first,last=queries.demand_history_range()
            history=all_rows(cur,queries.DEMAND_HISTORY,(cid,first,last))
        rows=predictor.forecast_demand(cid,count,history,days=days)
        # A closed day has zero predicted hours but no defined utilization ratio.
        for row in rows:
            if not row['capacityHours']:
                row['predictedUtilization']=None
        return rows
    return reply(ml_call(run))

@route('/api/predictions/maintenance')
@admin_only
def maintenance_predictions():
    eid=query_id('equipmentId')
    def run(predictor):
        with db() as cur:
            if eid is not None and not one(cur,'SELECT EquipmentID FROM Equipment WHERE EquipmentID=%s',(eid,)):
                fail('equipment_not_found','Equipment not found.',404)
            rows=all_rows(cur,queries.MAINTENANCE_TODAY_ONE,(eid,)) if eid else all_rows(cur,queries.MAINTENANCE_TODAY)
        return predictor.predict_maintenance(rows)
    return reply(ml_call(run))
