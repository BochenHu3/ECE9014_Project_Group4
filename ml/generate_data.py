"""
Synthetic data generator for the Makerspace Equipment Reservation System.

Produces a SQL file that REPLACES the contents of all six tables with a
realistic, reproducible dataset (fixed random seed). The original seed rows
(users 1-6, categories 1-4, locations 1-3, equipment 1-8) keep their IDs and
names, so anything written against 02_seed_data.sql still works.

Uses only the Python standard library.

    python3 ml/generate_data.py                      # -> ml/data/synthetic_data.sql
    python3 ml/generate_data.py --seed 7 --users 200 --out my.sql

Load (Docker example):
    docker exec -i makerspace-mysql mysql -uroot -proot < ml/data/synthetic_data.sql

Patterns built into the data (so analysis and ML have something to find):
  * Academic calendar: busy terms, end-of-term project crunch (fabrication
    equipment), quiet reading weeks / exams / summer, closed over winter break.
  * Weekday > Friday > weekend; afternoon peak; category-specific durations.
  * Heavy-tailed user activity; each user prefers 1-2 categories.
  * Cancellation probability depends on role, per-user tendency, day of week,
    time of day, duration, account age and exam periods (~15-20% overall).
  * Maintenance: wear-driven repairs (hazard grows with usage hours since the
    last service), routine preventive service, rare random failures.
    Unplanned repairs cancel some reservations on the affected days.
"""

import argparse
import math
import os
import random
import sys
from datetime import date, datetime, time, timedelta

# Shared opening calendar (common/opening_hours.py), also used by the backend
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from common.opening_hours import is_closed, opening_window

# --------------------------------------------------------------------------
# Static reference data
# --------------------------------------------------------------------------

CATEGORIES = [
    # id, name, description
    (1, "3D Printing", "3D printers and related equipment"),
    (2, "Laser Cutting", "Laser cutting and engraving equipment"),
    (3, "Electronics", "Electronic testing and prototyping tools"),
    (4, "Woodworking", "Woodworking tools and machines"),
    (5, "CNC Machining", "CNC routers, mills and lathes"),
    (6, "Textiles", "Sewing, embroidery and vinyl cutting equipment"),
]

LOCATIONS = [
    (1, "Engineering Building", "101", "3D printing laboratory"),
    (2, "Engineering Building", "102", "Fabrication laboratory"),
    (3, "Engineering Building", "103", "Electronics laboratory"),
    (4, "Engineering Building", "104", "Machining laboratory"),
    (5, "Innovation Hub", "201", "Design studio"),
]

# id, name, category, location  (1-8 identical to 02_seed_data.sql)
EQUIPMENT = [
    (1, "3D Printer A", 1, 1),
    (2, "3D Printer B", 1, 1),
    (3, "Laser Cutter A", 2, 2),
    (4, "Laser Cutter B", 2, 2),
    (5, "Oscilloscope", 3, 3),
    (6, "Soldering Station", 3, 3),
    (7, "Drill Press", 4, 2),
    (8, "Table Saw", 4, 2),
    (9, "3D Printer C", 1, 1),
    (10, "3D Printer D", 1, 1),
    (11, "Resin 3D Printer", 1, 1),
    (12, "Large-Format 3D Printer", 1, 1),
    (13, "Laser Engraver", 2, 2),
    (14, "Oscilloscope B", 3, 3),
    (15, "Soldering Station B", 3, 3),
    (16, "Function Generator", 3, 3),
    (17, "Bench Power Supply", 3, 3),
    (18, "Logic Analyzer", 3, 3),
    (19, "Spectrum Analyzer", 3, 3),
    (20, "Band Saw", 4, 2),
    (21, "Belt Sander", 4, 2),
    (22, "CNC Router", 5, 4),
    (23, "CNC Mill", 5, 4),
    (24, "Lathe", 5, 4),
    (25, "Sewing Machine A", 6, 5),
    (26, "Sewing Machine B", 6, 5),
    (27, "Vinyl Cutter", 6, 5),
    (28, "Embroidery Machine", 6, 5),
]

# Per-category behaviour.
#   rate: mean reservations per equipment per normal term weekday
#   dur: (min, max) hours, wear: usage -> breakdown multiplier,
#   routine: days between preventive services, fab: affected by project crunch
CAT_PARAMS = {
    1: dict(rate=1.5, dur=(2.0, 6.0), wear=1.0, routine=60, fab=True,
            routine_desc=["Routine inspection", "Nozzle cleaning", "Bed leveling and calibration"],
            repair_desc=["Nozzle replacement", "Extruder jam repair", "Heated bed replacement",
                         "Belt tension adjustment"]),
    2: dict(rate=1.4, dur=(1.0, 3.0), wear=1.2, routine=45, fab=True,
            routine_desc=["Lens and mirror cleaning", "Routine inspection"],
            repair_desc=["Laser alignment repair", "Laser tube replacement", "Exhaust fan repair"]),
    3: dict(rate=0.9, dur=(1.0, 3.0), wear=0.3, routine=180, fab=False,
            routine_desc=["Calibration check"],
            repair_desc=["Probe replacement", "Tip replacement", "Firmware update", "Power module repair"]),
    4: dict(rate=0.8, dur=(1.0, 2.5), wear=0.9, routine=60, fab=True,
            routine_desc=["Blade inspection", "Dust collection cleaning"],
            repair_desc=["Blade replacement", "Motor belt replacement", "Fence alignment repair"]),
    5: dict(rate=0.7, dur=(2.0, 5.0), wear=1.1, routine=45, fab=True,
            routine_desc=["Spindle lubrication", "Routine inspection"],
            repair_desc=["Spindle bearing replacement", "Tool changer repair", "Axis calibration"]),
    6: dict(rate=0.6, dur=(1.0, 3.0), wear=0.5, routine=120, fab=False,
            routine_desc=["Cleaning and oiling"],
            repair_desc=["Needle and bobbin repair", "Tension adjustment", "Cutter blade replacement"]),
}

# Seed users kept verbatim
SEED_USERS = [
    (1, "John", "Smith", "john@example.com", "Student", date(2026, 9, 1)),
    (2, "Emily", "Brown", "emily@example.com", "Student", date(2026, 9, 2)),
    (3, "Michael", "Wilson", "michael@example.com", "Faculty", date(2026, 9, 3)),
    (4, "Sarah", "Lee", "sarah@example.com", "Staff", date(2026, 9, 4)),
    (5, "David", "Chen", "david@example.com", "Student", date(2026, 9, 5)),
    (6, "Jessica", "Taylor", "jessica@example.com", "Student", date(2026, 9, 6)),
]

FIRST_NAMES = [
    "Liam", "Olivia", "Noah", "Emma", "Ethan", "Ava", "Lucas", "Mia", "Mason", "Sophia",
    "Logan", "Isabella", "James", "Charlotte", "Benjamin", "Amelia", "Jacob", "Harper",
    "Daniel", "Evelyn", "Wei", "Mei", "Jun", "Xin", "Hao", "Yu", "Arjun", "Priya", "Rohan",
    "Ananya", "Omar", "Fatima", "Ali", "Zara", "Mateo", "Sofia", "Diego", "Valentina",
    "Ryan", "Chloe", "Nathan", "Grace", "Owen", "Hannah", "Aiden", "Lily", "Kevin", "Nora",
    "Samuel", "Leah", "Hiroshi", "Yuki", "Min-jun", "Seo-yeon", "Ivan", "Elena", "Kofi", "Amara",
]
LAST_NAMES = [
    "Smith", "Johnson", "Williams", "Brown", "Jones", "Garcia", "Miller", "Davis", "Wilson",
    "Anderson", "Taylor", "Thomas", "Moore", "Martin", "Lee", "Thompson", "White", "Harris",
    "Clark", "Lewis", "Wang", "Li", "Zhang", "Liu", "Chen", "Yang", "Huang", "Zhao", "Wu",
    "Patel", "Singh", "Sharma", "Khan", "Ahmed", "Nguyen", "Tran", "Kim", "Park", "Tanaka",
    "Sato", "Rossi", "Silva", "Santos", "Lopez", "Gonzalez", "Martinez", "Roy", "Tremblay",
    "Gagnon", "Campbell", "Murphy", "Kelly", "Walker", "Young", "King", "Wright", "Scott",
]

ROLE_MIX = [("Student", 0.80), ("Faculty", 0.08), ("Staff", 0.09), ("Admin", 0.03)]
ROLE_ACTIVITY = {"Student": 1.0, "Faculty": 0.6, "Staff": 0.45, "Admin": 0.15}
ROLE_CANCEL = {"Student": 0.50, "Faculty": -0.90, "Staff": -0.60, "Admin": -1.20}

# Start-hour preference (open 08:00-22:00 weekdays, 10:00-18:00 weekends)
HOUR_WEIGHTS = {8: 0.3, 9: 0.7, 10: 1.0, 11: 1.0, 12: 0.8, 13: 1.2, 14: 1.3,
                15: 1.2, 16: 1.0, 17: 0.8, 18: 0.7, 19: 0.5, 20: 0.3}
DOW_FACTOR = [1.0, 1.05, 1.05, 1.0, 0.8, 0.4, 0.3]  # Mon..Sun


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------

def sigmoid(z):
    return 1.0 / (1.0 + math.exp(-z))


def poisson(rng, lam):
    """Knuth's algorithm; fine for the small rates used here."""
    if lam <= 0:
        return 0
    threshold, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= threshold:
            return k
        k += 1


def weighted_choice(rng, items, weights):
    return rng.choices(items, weights=weights, k=1)[0]


def in_range(d, m1, d1, m2, d2):
    """Is date d within month/day window [m1/d1, m2/d2] of the same year?"""
    return date(d.year, m1, d1) <= d <= date(d.year, m2, d2)


def period(d):
    """Academic-calendar label for a date."""
    if is_closed(d):
        return "closed"
    if in_range(d, 1, 3, 1, 5):
        return "pre_term"
    if in_range(d, 2, 14, 2, 22) or in_range(d, 11, 2, 11, 9):
        return "reading_week"
    if in_range(d, 3, 15, 4, 8) or in_range(d, 11, 15, 12, 8):
        return "crunch"
    if in_range(d, 4, 9, 4, 30) or in_range(d, 12, 9, 12, 23):
        return "exams"
    if 5 <= d.month <= 8:
        return "summer"
    if in_range(d, 9, 1, 9, 7):
        return "pre_term"
    return "term"


PERIOD_FACTOR = {"closed": 0.0, "pre_term": 0.5, "reading_week": 0.5, "crunch": 1.0,
                 "exams": 0.55, "summer": 0.35, "term": 1.0}


def demand_factor(d, cat_id):
    p = period(d)
    f = PERIOD_FACTOR[p]
    if p == "crunch":
        f = 1.6 if CAT_PARAMS[cat_id]["fab"] else 1.15
    if d.year >= 2026:  # modest year-over-year growth
        f *= 1.1
    return f * DOW_FACTOR[d.weekday()]


def sql_str(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, datetime):
        return "'" + v.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if isinstance(v, date):
        return "'" + v.isoformat() + "'"
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def insert_sql(table, cols, rows, batch=500):
    out = []
    for i in range(0, len(rows), batch):
        chunk = rows[i:i + batch]
        values = ",\n".join("(" + ", ".join(sql_str(v) for v in r) + ")" for r in chunk)
        out.append("INSERT INTO %s (%s) VALUES\n%s;" % (table, ", ".join(cols), values))
    return "\n".join(out)


# --------------------------------------------------------------------------
# Generation
# --------------------------------------------------------------------------

def make_users(rng, n_users, sim_start):
    users = list(SEED_USERS)
    used_emails = {u[3] for u in users}
    term_starts = [date(y, m, d) for y in (2024, 2025, 2026)
                   for (m, d) in ((9, 5), (1, 6), (5, 5))]
    term_starts = [t for t in term_starts if date(2024, 9, 1) <= t <= date(2026, 11, 1)]
    span_start, span_end = date(2024, 9, 1), date(2026, 11, 25)
    span_days = (span_end - span_start).days

    for uid in range(len(users) + 1, n_users + 1):
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        role = weighted_choice(rng, [r for r, _ in ROLE_MIX], [w for _, w in ROLE_MIX])
        # Most students register around a term start; others any time.
        if role == "Student" and rng.random() < 0.7:
            reg = rng.choice(term_starts) + timedelta(days=rng.randint(-5, 14))
        else:
            reg = span_start + timedelta(days=rng.randint(0, span_days))
        reg = min(max(reg, span_start), span_end)
        base = "%s.%s" % (first.lower().replace("-", ""), last.lower())
        email, k = base + "@example.com", 1
        while email in used_emails:
            k += 1
            email = "%s%d@example.com" % (base, k)
        used_emails.add(email)
        users.append((uid, first, last, email, role, reg))

    # Hidden behavioural traits (not stored in the DB)
    traits = {}
    cat_ids = [c[0] for c in CATEGORIES]
    for u in users:
        uid, role = u[0], u[4]
        favs = rng.sample(cat_ids, rng.choice([1, 1, 2]))
        traits[uid] = dict(
            activity=min(rng.lognormvariate(0, 0.75), 6.0) * ROLE_ACTIVITY[role],
            cancel_bias=rng.gauss(0, 1.3),
            favs=set(favs),
        )
    return users, traits


def generate(seed, n_users, sim_start, now, horizon_days):
    rng = random.Random(seed)
    users, traits = make_users(rng, n_users, sim_start)
    user_by_id = {u[0]: u for u in users}
    sim_end = now.date() + timedelta(days=horizon_days)

    popularity = {e[0]: rng.lognormvariate(0, 0.25) for e in EQUIPMENT}
    # The original A/B units are the "go-to" machines
    for eid in range(1, 9):
        popularity[eid] *= 1.2

    state = {}
    for e in EQUIPMENT:
        cat = e[2]
        state[e[0]] = dict(
            usage=rng.uniform(0, 80),  # hours since last service at sim start
            last_service=sim_start - timedelta(days=rng.randint(0, CAT_PARAMS[cat]["routine"])),
            busy_until=None,           # datetime the current maintenance ends
            repair=False,              # current maintenance is unplanned
            blocks=[],                 # (start, end) maintenance windows
        )

    reservations, maintenance = [], []
    booked = {}  # (equipment, date) -> [(start, end)] of non-cancelled bookings

    d = sim_start
    while d <= sim_end:
        future = d > now.date()
        p = period(d)
        window = opening_window(d)  # None on closed days (no bookings then)
        open_h, close_h = (window[0].hour, window[1].hour) if window else (0, 0)

        for eid, name, cat, loc in EQUIPMENT:
            cp, st = CAT_PARAMS[cat], state[eid]

            # ---------------- maintenance for this day ----------------
            if st["busy_until"] is not None and st["busy_until"].date() < d:
                st["busy_until"], st["repair"] = None, False
            if st["busy_until"] is None and p != "closed":
                days_since = (d - st["last_service"]).days
                z = -7.0 + 0.025 * st["usage"] * cp["wear"]
                fail_p = sigmoid(z) + 0.002
                if not future and d.weekday() < 5 and rng.random() < fail_p:
                    # Unplanned repair: 0-5 extra days
                    start = datetime.combine(d, time(rng.randint(9, 15), rng.choice([0, 30])))
                    extra = min(poisson(rng, 1.3), 5)
                    end = datetime.combine(d + timedelta(days=extra), time(rng.randint(14, 17), 0))
                    if end <= start:
                        end = start + timedelta(hours=3)
                    st.update(busy_until=end, repair=True, usage=0.0, last_service=d)
                    st["blocks"].append((start, end))
                    maintenance.append([start, end, rng.choice(cp["repair_desc"]), eid])
                elif days_since >= cp["routine"] and d.weekday() < 5:
                    # Preventive service, early morning, 2-4 hours
                    start = datetime.combine(d, time(8, 0))
                    end = start + timedelta(hours=rng.choice([2, 2.5, 3, 4]))
                    st.update(busy_until=end, repair=False, last_service=d)
                    st["usage"] *= 0.3
                    st["blocks"].append((start, end))
                    maintenance.append([start, end, rng.choice(cp["routine_desc"]), eid])

            # ---------------- reservations for this day ----------------
            lam = cp["rate"] * popularity[eid] * demand_factor(d, cat)
            n = poisson(rng, lam)
            for _ in range(n):
                hours = [h for h in HOUR_WEIGHTS if open_h <= h < close_h - 1]
                h = weighted_choice(rng, hours, [HOUR_WEIGHTS[x] for x in hours])
                start = datetime.combine(d, time(h, rng.choice([0, 30])))
                dur = round(rng.uniform(*cp["dur"]) * 2) / 2
                end = start + timedelta(hours=dur)
                close_dt = datetime.combine(d, time(close_h, 0))
                if end > close_dt:
                    end = close_dt
                    dur = (end - start).total_seconds() / 3600
                if dur < 1:
                    continue

                # Pick a registered user, weighted by activity and category taste
                cands = [u for u in users if u[5] <= d]
                weights = [traits[u[0]]["activity"] * (4.0 if cat in traits[u[0]]["favs"] else 1.0)
                           for u in cands]
                user = weighted_choice(rng, cands, weights)
                uid, role, reg = user[0], user[4], user[5]

                # Conflicts with maintenance windows
                hit = [b for b in st["blocks"] if b[0] < end and start < b[1]]
                forced_cancel = False
                if hit:
                    if st["repair"] and rng.random() < 0.5:
                        forced_cancel = True  # booked before the breakdown
                    else:
                        continue              # system would not allow it

                # Cancellation model (observable features + hidden user bias)
                z = (-3.2 + ROLE_CANCEL[role] + traits[uid]["cancel_bias"]
                     + (0.6 if d.weekday() == 4 else 0.0)
                     + (0.8 if d.weekday() >= 5 else 0.0)
                     + (0.8 if h >= 18 else 0.0) + (0.5 if h <= 9 else 0.0)
                     + 0.25 * (dur - 2.5)
                     + (0.8 if (d - reg).days < 45 else 0.0)
                     + (0.6 if p == "exams" else 0.0))
                cancelled = forced_cancel or rng.random() < sigmoid(z)

                if end <= now:
                    status = "Cancelled" if cancelled else "Completed"
                elif start <= now:
                    status = "Cancelled" if forced_cancel else "Confirmed"  # in progress
                elif cancelled and rng.random() < 0.5:
                    status = "Cancelled"  # already cancelled in advance
                else:
                    days_ahead = (start - now).days
                    status = "Pending" if rng.random() < min(0.15 + 0.06 * days_ahead, 0.8) \
                        else "Confirmed"

                # Double-booking check against active reservations
                slots = booked.setdefault((eid, d), [])
                if status != "Cancelled" and any(s < end and start < e for s, e in slots):
                    continue

                if status != "Cancelled":
                    slots.append((start, end))
                if status == "Completed":
                    st["usage"] += dur
                reservations.append([start, end, status, uid, eid])

        # Future preventive services become 'Scheduled' (handled below)
        d += timedelta(days=1)

    # ---------------- maintenance status ----------------
    maint_rows, ongoing = [], set()
    for i, (start, end, desc, eid) in enumerate(sorted(maintenance, key=lambda m: m[0]), 1):
        if end <= now:
            status, end_val = "Completed", end
        elif start <= now:
            status, end_val = "In Progress", None
            ongoing.add(eid)
        else:
            status, end_val = "Scheduled", end
        maint_rows.append((i, start, end_val, desc, status, eid))

    equipment_rows = [(eid, name, "Maintenance" if eid in ongoing else "Available", cat, loc)
                      for eid, name, cat, loc in EQUIPMENT]

    reservations.sort(key=lambda r: (r[0], r[4]))
    res_rows = [(i, r[0], r[1], r[2], r[3], r[4]) for i, r in enumerate(reservations, 1)]
    return users, equipment_rows, res_rows, maint_rows


def build_sql(users, equipment_rows, res_rows, maint_rows, seed):
    parts = [
        "-- Synthetic data for makerspace (generated by ml/generate_data.py, seed=%d)" % seed,
        "-- WARNING: replaces all existing rows in every table.",
        "USE makerspace;",
        "SET FOREIGN_KEY_CHECKS = 0;",
        "TRUNCATE TABLE Reservation;",
        "TRUNCATE TABLE Maintenance;",
        "TRUNCATE TABLE Equipment;",
        "TRUNCATE TABLE LabLocation;",
        "TRUNCATE TABLE EquipmentCategory;",
        "TRUNCATE TABLE `User`;",
        "SET FOREIGN_KEY_CHECKS = 1;",
        "",
        insert_sql("`User`", ["UserID", "FirstName", "LastName", "Email", "Role", "RegistrationDate"],
                   users),
        insert_sql("EquipmentCategory", ["CategoryID", "CategoryName", "CategoryDescription"],
                   CATEGORIES),
        insert_sql("LabLocation", ["LocationID", "BuildingName", "RoomNumber", "LocationDescription"],
                   LOCATIONS),
        insert_sql("Equipment", ["EquipmentID", "EquipmentName", "EquipmentStatus", "CategoryID",
                                 "LocationID"], equipment_rows),
        insert_sql("Reservation", ["ReservationID", "StartTime", "EndTime", "ReservationStatus",
                                   "UserID", "EquipmentID"], res_rows),
        insert_sql("Maintenance", ["MaintenanceID", "MaintenanceStart", "MaintenanceEnd",
                                   "MaintenanceDescription", "MaintenanceStatus", "EquipmentID"],
                   maint_rows),
        "",
    ]
    return "\n".join(parts)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--users", type=int, default=150)
    ap.add_argument("--start", default="2025-09-01", help="first simulated day")
    ap.add_argument("--now", default="2026-12-03 12:00",
                    help="'current' time: past = Completed/Cancelled, future = Pending/Confirmed")
    ap.add_argument("--horizon", type=int, default=14, help="days of future bookings")
    ap.add_argument("--out", default=os.path.join(here, "data", "synthetic_data.sql"))
    args = ap.parse_args()

    sim_start = datetime.strptime(args.start, "%Y-%m-%d").date()
    now = datetime.strptime(args.now, "%Y-%m-%d %H:%M")
    users, equipment_rows, res_rows, maint_rows = generate(
        args.seed, args.users, sim_start, now, args.horizon)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as f:
        f.write(build_sql(users, equipment_rows, res_rows, maint_rows, args.seed))

    statuses = {}
    for r in res_rows:
        statuses[r[3]] = statuses.get(r[3], 0) + 1
    print("Wrote %s" % args.out)
    print("  users=%d equipment=%d reservations=%d maintenance=%d"
          % (len(users), len(equipment_rows), len(res_rows), len(maint_rows)))
    print("  reservation status: %s" % statuses)


if __name__ == "__main__":
    main()
