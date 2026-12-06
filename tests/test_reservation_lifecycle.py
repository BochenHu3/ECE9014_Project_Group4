"""Targeted offline tests of the actual route bodies and the event's UPDATE.
No MySQL or Flask packages required. Does not test actual MySQL scheduling.
Run from this patch directory: python -m unittest discover -s tests -v
"""
import ast
from contextlib import contextmanager, closing
from datetime import datetime, timedelta
from pathlib import Path
import re
import sqlite3
from types import SimpleNamespace
import unittest
from common.opening_hours import validate_booking_window

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 5, 14, 0)

def extract(path, names, globals_):
    tree = ast.parse((ROOT / path).read_text())
    body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert {n.name for n in body} == set(names)
    for n in body:
        n.decorator_list = []
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), 'exec'), globals_)
    return globals_

class ApiFailure(Exception):
    def __init__(self, code, message, status=400):
        self.code, self.status = code, status

def fail(*args):
    raise ApiFailure(*args)

class Cursor:
    def __init__(self):
        self.executed = []
        self.lastrowid = 88
        self.response = None
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def execute(self, sql, params=()):
        self.executed.append((sql,params))
        if 'SELECT NOW()' in sql: self.response = {'databaseNow': NOW}
        elif 'SELECT EquipmentStatus' in sql: self.response = {'EquipmentStatus': 'Available'}
        elif 'SELECT 1 FROM `User`' in sql: self.response = {'ok': 1}
        else: self.response = None
    def fetchone(self): return self.response

class Connection:
    def __init__(self, cursor): self.cur, self.commits = cursor, 0
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def cursor(self): return self.cur
    def commit(self): self.commits += 1

def fmt(d): return d.isoformat(timespec='seconds')

class Lifecycle(unittest.TestCase):
    def test_event_update_only_expired_confirmed(self):
        sql = (ROOT/'database/07_auto_complete_reservations.sql').read_text()
        updates = re.findall(r'UPDATE Reservation\s+SET ReservationStatus = \'Completed\'\s+WHERE ReservationStatus = \'Confirmed\'\s+AND EndTime <= NOW\(\);', sql)
        self.assertEqual(len(updates), 2)
        self.assertIn('ON SCHEDULE EVERY 1 MINUTE',sql)
        self.assertIn('SET GLOBAL event_scheduler = ON',sql)
        with closing(sqlite3.connect(':memory:')) as c:
            c.create_function('NOW',0,lambda:fmt(NOW))
            c.execute('CREATE TABLE Reservation (id INTEGER, ReservationStatus TEXT, EndTime TEXT)')
            cases = [(1,'Confirmed',-1),(2,'Confirmed',0),(3,'Confirmed',1),(4,'Cancelled',-1),(5,'Completed',-1),(6,'Pending',-1)]
            c.executemany('INSERT INTO Reservation VALUES (?,?,?)',[(i,s,fmt(NOW+timedelta(minutes=m))) for i,s,m in cases])
            for query in updates: c.execute(query)
            self.assertEqual(c.execute('SELECT ReservationStatus FROM Reservation ORDER BY id').fetchall(),[(s,) for s in ['Completed','Completed','Confirmed','Cancelled','Completed','Pending']])
            self.assertEqual(c.execute('SELECT COUNT(*) FROM Reservation').fetchone()[0],6)

    def create(self,start,end):
        cursor=Cursor(); con=Connection(cursor)
        env=extract('backend/core.py',{'parse_time_range','database_now','create_reservation'},dict(validate_booking_window=validate_booking_window,datetime=datetime,TIME_FORMAT='%Y-%m-%dT%H:%M:%S',request=SimpleNamespace(get_json=lambda:dict(userId=1,equipmentId=1,startTime=fmt(start),endTime=fmt(end))), connect_database=lambda:con,error_response=lambda code,msg,status:({'code':code},status),jsonify=lambda **kw:kw,MAINTENANCE_CONFLICT='maintenance conflict',RESERVATION_CONFLICT='reservation conflict'))
        return env['create_reservation'](),cursor,con

    def test_create_past_rejected_without_insert(self):
        result,cursor,con=self.create(NOW-timedelta(minutes=2),NOW+timedelta(minutes=2))
        self.assertEqual(result[1],400)
        self.assertFalse(any('INSERT' in s for s,_ in cursor.executed))
        self.assertEqual(con.commits,0)

    def test_create_future_success(self):
        result,cursor,con=self.create(NOW+timedelta(minutes=2),NOW+timedelta(minutes=4))
        self.assertEqual(result[1],201)
        self.assertEqual(result[0]['reservationStatus'],'Confirmed')
        self.assertEqual(con.commits,1)

    def extension(self,status,end,body=None):
        cursor=Cursor()
        row=dict(EquipmentID=1,UserID=1,ReservationStatus=status,StartTime=NOW-timedelta(hours=1),EndTime=end)
        @contextmanager
        def db(write=False): yield cursor
        def one(cur,sql,params):
            if 'SELECT * FROM Reservation' in sql:return row
            return dict(equipmentId=1,userId=1,reservationStatus=status,isExpired=end<=NOW)
        env=extract('backend/core.py',{'parse_time_range','database_now'},dict(validate_booking_window=validate_booking_window,datetime=datetime,TIME_FORMAT='%Y-%m-%dT%H:%M:%S'))
        env.update(dict(db=db,one=one,RES_SQL='RES_SQL',ident=lambda v,*args:v,require_user=lambda:None,obj=lambda:body or {},owner_or_admin=lambda uid:None,lock_equipment=lambda cur,ids:{1:'Available'},ACTIVE={'Pending','Confirmed'},fail=fail,clean=fmt,check_booking=lambda *args:None,reply=lambda v:v))
        extract('backend/extended_api.py',{'update_reservation','cancel_reservation'},env)
        return env,cursor

    def test_edit_and_cancel_ended_before_event_tick(self):
        for status in ('Confirmed','Pending'):
            env,cursor=self.extension(status,NOW,{'startTime':fmt(NOW+timedelta(hours=1)),'endTime':fmt(NOW+timedelta(hours=2))})
            for name in ('update_reservation','cancel_reservation'):
                with self.assertRaises(ApiFailure) as e:env[name](1)
                self.assertEqual((e.exception.code,e.exception.status),('reservation_ended',409))
            self.assertFalse(any('UPDATE Reservation' in s for s,_ in cursor.executed))

    def test_completed_final(self):
        env,cursor=self.extension('Completed',NOW,{'equipmentId':1})
        for name in ('update_reservation','cancel_reservation'):
            with self.assertRaises(ApiFailure) as e:env[name](1)
            self.assertEqual(e.exception.status,409)
        self.assertFalse(any('UPDATE Reservation' in s for s,_ in cursor.executed))

    def test_future_edit_and_cancel_remain_allowed(self):
        env,cursor=self.extension('Confirmed',NOW+timedelta(hours=2),{'startTime':fmt(NOW+timedelta(minutes=5)),'endTime':fmt(NOW+timedelta(hours=3))})
        env['update_reservation'](1)
        env['cancel_reservation'](1)
        self.assertEqual(sum('UPDATE Reservation' in s for s,_ in cursor.executed),2)

    def test_cancelled_is_idempotent(self):
        env,cursor=self.extension('Cancelled',NOW-timedelta(minutes=1))
        env['cancel_reservation'](1)
        self.assertFalse(any('UPDATE Reservation' in s for s,_ in cursor.executed))

    def test_future_edit_cannot_move_start_into_past(self):
        env,cursor=self.extension('Confirmed',NOW+timedelta(hours=2),{'startTime':fmt(NOW-timedelta(minutes=5))})
        with self.assertRaises(ApiFailure) as e:env['update_reservation'](1)
        self.assertEqual((e.exception.code,e.exception.status),('past_reservation',400))
        self.assertFalse(any('UPDATE Reservation' in s for s,_ in cursor.executed))

if __name__=='__main__':unittest.main()
