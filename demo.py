"""The "try it" door: a stranger's own throwaway copy of the clinic.

Nothing here reads or writes the live database. Each visitor who walks in gets a
new SQLite file built from the app's own schema, seeded with appointments that
are obviously made up, in a temp folder that is deleted when the visit expires.
So whatever a visitor does inside (confirm, cancel, record a visit, close a day)
happens to their copy and to nobody else's records.
"""
import datetime as dt
import os
import secrets

import sqlite3
import threading
import time

import db
import secure

DIR = os.environ.get("CLINIC_DEMO_DIR") or os.path.join("/tmp", "clinic-demo")
LIFETIME = int(os.environ.get("CLINIC_DEMO_MINUTES", "120")) * 60
MAX_LIVE = int(os.environ.get("CLINIC_DEMO_MAX", "40"))
MAX_STARTS = int(os.environ.get("CLINIC_DEMO_STARTS", "10"))
START_WINDOW = 3600

_lock = threading.Lock()
_live = {}      # token -> (path, created_at)
_starts = {}    # client address -> [start times]

# Names and notes are marked as made up, so a screenshot of the board can never
# be mistaken for a real patient list. Phones carry dashes: nothing dials them.
PATIENTS = [
    ("مريم عبد الله (تجريبي)", "0100-000-0001", ""),
    ("أحمد فتحي (تجريبي)", "0100-000-0002", "بيتابع الضغط"),
    ("سلمى رشاد (تجريبي)", "0100-000-0003", ""),
    ("يوسف الشريف (تجريبي)", "0100-000-0004", "حساسية من البنسلين"),
    ("نور حسن (تجريبي)", "0100-000-0005", ""),
    ("كريم مصطفى (تجريبي)", "0100-000-0006", "أول زيارة"),
    ("هدى سمير (تجريبي)", "0100-000-0007", ""),
    ("طارق العشري (تجريبي)", "0100-000-0008", "متابعة تحاليل"),
    ("رانيا فؤاد (تجريبي)", "0100-000-0009", ""),
    ("عمرو صالح (تجريبي)", "0100-000-0010", ""),
    ("دينا ماهر (تجريبي)", "0100-000-0011", "كشف دوري"),
    ("محمود عادل (تجريبي)", "0100-000-0012", ""),
    ("إيمان نبيل (تجريبي)", "0100-000-0013", ""),
    ("شريف حاتم (تجريبي)", "0100-000-0014", "بيتابع السكر"),
    ("ملك إبراهيم (تجريبي)", "0100-000-0015", ""),
    ("باسم زكي (تجريبي)", "0100-000-0016", ""),
]

STATUSES = ["booked", "booked", "confirmed", "booked", "confirmed", "attended",
            "booked", "confirmed", "booked", "cancelled", "booked", "confirmed"]

def _sweep(now):
    """Delete the copies whose time is up. Called on every new visit."""
    for token, (path, created) in list(_live.items()):
        if now - created > LIFETIME:
            _live.pop(token, None)
            try:
                os.remove(path)
            except OSError:
                pass
    try:
        for name in os.listdir(DIR):
            full = os.path.join(DIR, name)
            try:
                if os.path.isfile(full) and now - os.path.getmtime(full) > LIFETIME + 600:
                    os.remove(full)
            except OSError:
                pass
    except OSError:
        pass

def _allowed(addr, now):
    """A ceiling on the door itself: a handful of starts per address per hour."""
    with _lock:
        hits = [t for t in _starts.get(addr, ()) if now - t < START_WINDOW]
        if len(hits) >= MAX_STARTS:
            _starts[addr] = hits
            return False
        hits.append(now)
        _starts[addr] = hits
        if len(_starts) > 500:
            for key in [k for k, v in _starts.items() if not v or now - v[-1] > START_WINDOW]:
                _starts.pop(key, None)
        return True

def _seed(conn):
    """A week of appointments across the clinic, all made up."""
    db.seed_data(conn)
    doctors = conn.execute("SELECT * FROM doctors WHERE active = 1 ORDER BY id").fetchall()
    today = db.now_local().date()
    open_days = {}
    for doctor in doctors:
        wanted = {int(d) for d in doctor["days"].split(",")}
        days = [today + dt.timedelta(days=i) for i in range(0, 22)]
        open_days[doctor["id"]] = [d for d in days if d.weekday() in wanted]
    # The demo opens on its busiest day (see board_day), so one day is filled
    # on purpose: the first day when at least two doctors are working. Relying
    # on the rotation alone left the first screen with four rows.
    showcase = None
    for offset in range(1, 22):
        candidate = today + dt.timedelta(days=offset)
        working = [d for d in doctors
                   if candidate.weekday() in {int(x) for x in d["days"].split(",")}]
        if len(working) >= 2:
            showcase = candidate
            break
    showcase_doctors = [d for d in doctors
                        if showcase and showcase.weekday() in {int(x) for x in d["days"].split(",")}]
    now = db.now_local().strftime("%Y-%m-%d %H:%M:%S")
    made = 0
    for index, (name, phone, note) in enumerate(PATIENTS):
        if showcase_doctors and index < 6:
            doctor = showcase_doctors[index % len(showcase_doctors)]
            day = showcase
        else:
            doctor = doctors[index % len(doctors)]
            days = open_days.get(doctor["id"]) or []
            if not days:
                continue
            day = days[(index // len(doctors)) % len(days)]
        slots = db.day_slots(conn, doctor, day)
        free = [s for s in slots if s["state"] == "free"]
        if not free:
            continue
        slot = free[min(index % 3, len(free) - 1)]["start"]
        status = STATUSES[index % len(STATUSES)]
        code = "".join(secrets.choice("ACDEFGHJKLMNPQRSTUVWXY3456789") for _ in range(6))
        cur = conn.execute(
            "INSERT INTO appointments(doctor_id, slot_start, patient_name, patient_phone, note,"
            " status, code, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (doctor["id"], slot.strftime("%Y-%m-%d %H:%M"), "", "", "", status, code, now, now))
        secure.seal_appointment(conn, cur.lastrowid,
                                {"patient_name": name, "patient_phone": phone, "note": note})
        if status == "cancelled":
            conn.execute("UPDATE appointments SET cancel_reason_enc=? WHERE id=?",
                         (secure.seal("appointments", cur.lastrowid, "cancel_reason",
                                      "ألغاه المريض (بيانات تجريبية)"), cur.lastrowid))
        if status == "attended":
            conn.execute("INSERT INTO visits(appointment_id, diagnosis, plan, created_at)"
                         " VALUES (?,?,?,?)", (cur.lastrowid, "", "", now))
            visit_id = conn.execute("SELECT id FROM visits WHERE appointment_id = ?",
                                    (cur.lastrowid,)).fetchone()["id"]
            secure.seal_visit(conn, visit_id,
                              "زيارة تجريبية: فحص عام، والقراءات في المعدل الطبيعي.",
                              "خطة تجريبية: متابعة بعد شهر وتحاليل قبل الزيارة.")
        made += 1
    db.log(conn, "demo", "seed", "demo copy with %d appointments" % made)

def build(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode = MEMORY")
        conn.executescript(db.SCHEMA)
        db.ensure_encryption_columns(conn)
        _seed(conn)
        conn.commit()
    finally:
        conn.close()

def start(addr):
    """Build one visitor their copy. None when the door is at its limit."""
    now = time.time()
    with _lock:
        _sweep(now)
        if len(_live) >= MAX_LIVE:
            return None
    if not _allowed(addr, now):
        return None
    os.makedirs(DIR, exist_ok=True)
    token = secrets.token_urlsafe(18)
    path = os.path.join(DIR, "demo-%s.db" % token)
    try:
        build(path)
    except Exception:
        try:
            os.remove(path)
        except OSError:
            pass
        raise
    with _lock:
        _live[token] = (path, now)
    return token

def board_day(token):
    """The demo day with the most appointments, so the first screen is full."""
    file_path = path(token)
    if not file_path:
        return None
    conn = sqlite3.connect(file_path)
    try:
        row = conn.execute(
            "SELECT substr(slot_start, 1, 10) AS day, COUNT(*) AS n FROM appointments"
            " WHERE status IN ('booked','confirmed','attended')"
            " GROUP BY day ORDER BY n DESC, day LIMIT 1").fetchone()
    finally:
        conn.close()
    return row[0] if row else None

def path(token):
    with _lock:
        entry = _live.get(token)
    if not entry:
        return None
    file_path, created = entry
    if time.time() - created > LIFETIME or not os.path.exists(file_path):
        return None
    return file_path

def stop(token):
    with _lock:
        entry = _live.pop(token, None)
    if entry:
        try:
            os.remove(entry[0])
        except OSError:
            pass

def count():
    with _lock:
        return len(_live)
