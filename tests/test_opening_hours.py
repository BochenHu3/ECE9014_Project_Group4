"""Offline tests using actual shared rules and extracted Flask route bodies."""
from datetime import date, datetime, timedelta
from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from common.opening_hours import (opening_hours, total_opening_hours,
                                  validate_booking_window, OPENING_HOURS_DESCRIPTION)
import test_reservation_lifecycle as lifecycle


def dt(s): return datetime.fromisoformat(s)


class OpeningHours(unittest.TestCase):
    def test_original_ml_calendar_equivalence(self):
        d=date(2024,1,1)
        while d<date(2033,1,1):
            original=0 if (d.month==12 and d.day>=24) or (d.month==1 and d.day<=2) else (8 if d.weekday()>=5 else 14)
            self.assertEqual(opening_hours(d),original)
            d+=timedelta(days=1)

    def test_week_and_closure(self):
        self.assertEqual(total_opening_hours(date(2026,12,7),date(2026,12,14)),86)
        self.assertEqual(total_opening_hours(date(2026,12,24),date(2027,1,3)),0)
        self.assertEqual(total_opening_hours(date(2026,12,23),date(2027,1,4)),22)

    def test_valid_boundaries(self):
        for a,b in [('2026-12-07T08:00','2026-12-07T22:00'),('2026-12-05T10:00','2026-12-05T18:00')]:
            validate_booking_window(dt(a),dt(b))

    def test_invalid_boundaries(self):
        for a,b in [('2026-12-07T07:59','2026-12-07T09:00'),('2026-12-07T21:00','2026-12-07T22:01'),('2026-12-05T09:59','2026-12-05T12:00'),('2026-12-05T17:00','2026-12-05T18:01'),('2026-12-07T21:00','2026-12-08T09:00'),('2026-12-25T10:00','2026-12-25T11:00'),('2027-01-02T10:00','2027-01-02T11:00'),('2026-12-07T12:00','2026-12-07T12:00')]:
            with self.subTest(a=a,b=b),self.assertRaises(ValueError):
                validate_booking_window(dt(a),dt(b))

    def test_create_api_rejects_outside_opening_hours(self):
        result,cursor,con=lifecycle.Lifecycle().create(dt('2026-12-05T17:30'),dt('2026-12-05T18:30'))
        self.assertEqual(result,({'code':'outside_opening_hours'},400))
        self.assertFalse(any('INSERT' in s for s,_ in cursor.executed)); self.assertEqual(con.commits,0)

    def test_edit_api_rejects_closed_day(self):
        env,cursor=lifecycle.Lifecycle().extension('Confirmed',dt('2026-12-05T17:00'),{'startTime':'2026-12-25T10:00:00','endTime':'2026-12-25T11:00:00'})
        with self.assertRaises(lifecycle.ApiFailure) as e:env['update_reservation'](1)
        self.assertEqual((e.exception.code,e.exception.status),('outside_opening_hours',400))
        self.assertFalse(any('UPDATE Reservation' in s for s,_ in cursor.executed))

    def analytics(self,start,stop,rows,bookings):
        calls=[]
        @contextmanager
        def db():yield object()
        def all_rows(cur,sql,params):
            calls.append((sql,params))
            return rows if 'COUNT(DISTINCT' in sql else bookings
        env=lifecycle.extract('backend/extended_api.py',{'equipment_analytics'},dict(date_range=lambda:(start,stop,(stop-start).days),query_id=lambda n:None,request=SimpleNamespace(args={}),fail=lifecycle.fail,db=db,all_rows=all_rows,validate_booking_window=validate_booking_window,total_opening_hours=total_opening_hours,OPENING_HOURS_DESCRIPTION=OPENING_HOURS_DESCRIPTION,reply=lambda v:v,timedelta=timedelta))
        result=env['equipment_analytics']()
        self.assertEqual(len(calls),2)
        return result

    def row(self,reserved=12,completed=12):
        return dict(groupId=1,groupName='3D Printing',equipmentCount=2,reservationCount=1,reservedHours=reserved,completedHours=completed)

    def test_analytics_normal_week(self):
        result=self.analytics(date(2026,12,7),date(2026,12,14),[self.row()],[])
        self.assertEqual(result['openingHoursPerEquipment'],86)
        row=result['rows'][0]; self.assertEqual(row['capacityHours'],172)
        self.assertAlmostEqual(row['utilizationRate'],12/172,places=6)
        self.assertFalse(row['utilizationDataIssue'])

    def test_analytics_zero_capacity(self):
        row=self.analytics(date(2026,12,24),date(2027,1,3),[self.row(0,0)],[])['rows'][0]
        self.assertEqual(row['capacityHours'],0); self.assertIsNone(row['utilizationRate']); self.assertIsNone(row['reservedUtilizationRate'])

    def test_legacy_record_keeps_hours_but_flags_rate(self):
        row=self.analytics(date(2026,12,7),date(2026,12,8),[self.row()], [dict(groupId=1,startTime=dt('2026-12-07T01:00'),endTime=dt('2026-12-07T03:00'),reservationStatus='Completed')])['rows'][0]
        self.assertEqual(row['capacityHours'],28);self.assertEqual(row['completedHours'],12);self.assertIsNone(row['utilizationRate']);self.assertIsNone(row['reservedUtilizationRate']);self.assertTrue(row['utilizationDataIssue']);self.assertEqual(row['outsideOpeningHoursCount'],1)

    def test_over_capacity_not_clamped(self):
        row=self.analytics(date(2026,12,7),date(2026,12,8),[self.row(30,30)],[])['rows'][0]
        self.assertEqual(row['completedHours'],30);self.assertIsNone(row['utilizationRate']);self.assertTrue(row['utilizationDataIssue'])

    def test_forecast_api_zero_capacity_na(self):
        @contextmanager
        def db():yield object()
        model=SimpleNamespace(forecast_demand=lambda *a,**kw:[{'capacityHours':0,'predictedHours':0,'predictedUtilization':0.0},{'capacityHours':28,'predictedHours':14,'predictedUtilization':0.5}])
        q=SimpleNamespace(CATEGORY_EQUIPMENT_COUNT='count',DEMAND_HISTORY='history',demand_history_range=lambda:(date(2026,12,1),date(2026,12,23)))
        env=lifecycle.extract('backend/extended_api.py',{'demand_predictions'},dict(query_id=lambda name:1,request=SimpleNamespace(args={}),db=db,one=lambda *a:{'nEquipment':2},queries=q,all_rows=lambda *a:[],fail=lifecycle.fail,ml_call=lambda run:run(model),reply=lambda v:v))
        rows=env['demand_predictions'](); self.assertEqual(rows[0]['predictedHours'],0);self.assertIsNone(rows[0]['predictedUtilization']);self.assertEqual(rows[1]['predictedUtilization'],0.5)

if __name__=='__main__':unittest.main()
