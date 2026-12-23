"""Database layer for the clinic booking demo.

SQLite is the source of truth. The rule that a slot can only hold one live
booking is enforced by the database (a partial unique index), not by Python.
"""
import os
import sqlite3
import threading
import datetime as dt

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("CLINIC_DB", os.path.join(BASE_DIR, "clinic.db"))

# A visitor trying the demo works on their own copy of the database. The web
# layer sets that copy for the length of one request, so nothing a demo session
# does can reach the live file.
_local = threading.local()


def set_path(path):
    _local.path = path


def clear_path():
    _local.path = None


def current_path():
    return getattr(_local, "path", None) or DB_PATH

ACTIVE = ("booked", "confirmed", "attended")

SCHEMA = """
CREATE TABLE IF NOT EXISTS specialties (
  id       INTEGER PRIMARY KEY,
  slug     TEXT NOT NULL UNIQUE,
  name_ar  TEXT NOT NULL,
  blurb_ar TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS doctors (
  id           INTEGER PRIMARY KEY,
  specialty_id INTEGER NOT NULL REFERENCES specialties(id),
  name_ar      TEXT NOT NULL,
  title_ar     TEXT NOT NULL,
  bio_ar       TEXT NOT NULL DEFAULT '',
  fee          INTEGER NOT NULL,
  minutes      INTEGER NOT NULL DEFAULT 25,
  days         TEXT NOT NULL,          -- 0=Mon .. 6=Sun, comma separated
  start_time   TEXT NOT NULL,          -- 'HH:MM' clinic local
  end_time     TEXT NOT NULL,
  active       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS appointments (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  doctor_id     INTEGER NOT NULL REFERENCES doctors(id),
  slot_start    TEXT NOT NULL,         -- 'YYYY-MM-DD HH:MM' clinic local
  patient_name  TEXT NOT NULL,
  patient_phone TEXT NOT NULL,
  note          TEXT NOT NULL DEFAULT '',
  patient_name_enc  TEXT NOT NULL DEFAULT '',
  patient_phone_enc TEXT NOT NULL DEFAULT '',
  note_enc          TEXT NOT NULL DEFAULT '',
  status        TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked','confirmed','attended','cancelled','no_show')),
  code          TEXT NOT NULL UNIQUE,
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL,
  cancel_reason TEXT NOT NULL DEFAULT '',
  cancel_reason_enc TEXT NOT NULL DEFAULT ''
);

-- The whole double-booking rule lives here: while an appointment is live
-- (booked, confirmed or attended) no second row may exist for that slot.
CREATE UNIQUE INDEX IF NOT EXISTS ux_appointments_live_slot
  ON appointments(doctor_id, slot_start)
  WHERE status IN ('booked','confirmed','attended');

CREATE TABLE IF NOT EXISTS visits (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  appointment_id INTEGER NOT NULL UNIQUE REFERENCES appointments(id),
  diagnosis      TEXT NOT NULL DEFAULT '',
  plan           TEXT NOT NULL DEFAULT '',
  diagnosis_enc  TEXT NOT NULL DEFAULT '',
  plan_enc       TEXT NOT NULL DEFAULT '',
  created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS closed_days (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  doctor_id  INTEGER NOT NULL REFERENCES doctors(id),
  day        TEXT NOT NULL,            -- 'YYYY-MM-DD'
  reason     TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE (doctor_id, day)
);

CREATE TABLE IF NOT EXISTS audit_log (
  id     INTEGER PRIMARY KEY AUTOINCREMENT,
  at     TEXT NOT NULL,
  actor  TEXT NOT NULL,
  action TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT ''
);
"""

SPECIALTIES = [
    ("general", "الكشف العام", "كشف كامل، ومتابعة الضغط والسكر والأمراض المزمنة، وخطة مكتوبة تخرج بيها من العيادة."),
    ("pediatrics", "طب الأطفال", "متابعة النمو والتغذية والتطعيمات، ووقت كافي لأسئلة الأم والأب."),
    ("dental", "طب الأسنان", "فحص وتنظيف وحشو، وخطة علاج مكتوبة ومتفق عليها قبل أي خطوة."),
    ("labs", "التحاليل المعملية", "سحب العينات داخل العيادة، والنتائج بتتسلم من العيادة."),
    ("nutrition", "التغذية العلاجية", "خطة غذائية على حسب حالتك وتحاليلك، مش قايمة ممنوعات."),
    ("derma", "الجلدية", "مشاكل البشرة والشعر، وعلاج مناسب لكل حالة."),
]

# name, specialty slug, title, bio, fee, minutes, days (0=Mon..6=Sun), start, end
DOCTORS = [
    ("د. هالة منصور", "general", "استشاري باطنة عامة", "متابعة الضغط والسكر والأمراض المزمنة.", 250, 25, "0,1,2,3,6", "09:00", "14:00"),
    ("د. كريم عبد الرحيم", "general", "أخصائي باطنة", "كشف عام ومتابعة، ووقت كافي للأسئلة.", 250, 25, "1,3,4,5", "17:00", "21:00"),
    ("د. سلمى الشاذلي", "pediatrics", "استشاري طب أطفال", "متابعة النمو والتغذية والتطعيمات.", 350, 35, "0,2,4,6", "10:00", "14:00"),
    ("د. عمر الجندي", "dental", "أخصائي طب أسنان", "فحص وتنظيف وحشو، وخطة علاج مكتوبة.", 350, 35, "1,2,3,5", "16:00", "21:00"),
    ("د. نهى رأفت", "labs", "أخصائية تحاليل طبية", "سحب العينات داخل العيادة وتسليم النتائج.", 200, 20, "0,1,2,3,4", "09:00", "13:00"),
    ("د. مروان صبحي", "nutrition", "أخصائي تغذية علاجية", "خطة غذائية مكتوبة على تحاليلك.", 300, 30, "2,4,6", "18:00", "21:00"),
    ("د. ياسمين فؤاد", "derma", "أخصائية جلدية", "مشاكل البشرة والشعر، وعلاج لكل حالة.", 350, 35, "0,3,5", "17:00", "21:00"),
]


def now_local():
    """Clinic local time (Africa/Cairo), independent of the server's zone."""
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("Africa/Cairo")).replace(tzinfo=None, microsecond=0)
    except Exception:
        return (dt.datetime.utcnow() + dt.timedelta(hours=2)).replace(microsecond=0)


def connect():
    conn = sqlite3.connect(current_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def init(seed=True):
    conn = connect()
    try:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.DatabaseError:
            pass  # some hosts (NFS) refuse WAL; the rollback journal still enforces the index
        conn.executescript(SCHEMA)
        ensure_encryption_columns(conn)
        if seed:
            seed_data(conn)
        conn.commit()
    finally:
        conn.close()


ENCRYPTED_COLUMNS = {
    "appointments": ("patient_name_enc", "patient_phone_enc", "note_enc", "cancel_reason_enc"),
    "visits": ("diagnosis_enc", "plan_enc"),
}


def ensure_encryption_columns(conn):
    """Add the sealed columns to a database created before the data was sealed."""
    for table, columns in ENCRYPTED_COLUMNS.items():
        have = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)}
        for column in columns:
            if column not in have:
                conn.execute("ALTER TABLE %s ADD COLUMN %s TEXT NOT NULL DEFAULT ''" % (table, column))
    conn.commit()


def seed_data(conn):
    if conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0]:
        return
    for slug, name, blurb in SPECIALTIES:
        conn.execute("INSERT OR IGNORE INTO specialties(slug, name_ar, blurb_ar) VALUES (?,?,?)",
                     (slug, name, blurb))
    ids = {r["slug"]: r["id"] for r in conn.execute("SELECT id, slug FROM specialties")}
    for name, slug, title, bio, fee, mins, days, start, end in DOCTORS:
        conn.execute(
            "INSERT INTO doctors(specialty_id, name_ar, title_ar, bio_ar, fee, minutes, days, start_time, end_time)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (ids[slug], name, title, bio, fee, mins, days, start, end))


def log(conn, actor, action, detail=""):
    conn.execute("INSERT INTO audit_log(at, actor, action, detail) VALUES (?,?,?,?)",
                 (now_local().strftime("%Y-%m-%d %H:%M:%S"), actor, action, detail))


# ---------------------------------------------------------------- scheduling

def day_slots(conn, doctor, day):
    """Every slot of `day` for one doctor, with its live booking if any."""
    times = []
    cur = dt.datetime.combine(day, dt.time(*map(int, doctor["start_time"].split(":"))))
    end = dt.datetime.combine(day, dt.time(*map(int, doctor["end_time"].split(":"))))
    step = dt.timedelta(minutes=doctor["minutes"])
    while cur + step <= end:
        times.append(cur)
        cur += step
    rows = conn.execute(
        "SELECT id, slot_start, status, patient_name FROM appointments"
        " WHERE doctor_id = ? AND status IN ('booked','confirmed','attended')"
        "   AND slot_start >= ? AND slot_start < ?",
        (doctor["id"], day.strftime("%Y-%m-%d 00:00"), (day + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00")),
    ).fetchall()
    taken = {r["slot_start"]: r for r in rows}
    closed = conn.execute("SELECT reason FROM closed_days WHERE doctor_id=? AND day=?",
                          (doctor["id"], day.isoformat())).fetchone()
    now = now_local()
    out = []
    for t in times:
        key = t.strftime("%Y-%m-%d %H:%M")
        live = taken.get(key)
        out.append({
            "start": t,
            "label": t.strftime("%H:%M"),
            "state": "closed" if closed else ("taken" if live else ("past" if t <= now else "free")),
            "closed_reason": closed["reason"] if closed else "",
        })
    return out


def open_days(doctor, days_ahead=21):
    now = now_local()
    wanted = {int(d) for d in doctor["days"].split(",")}
    out = []
    for i in range(days_ahead):
        d = now.date() + dt.timedelta(days=i)
        if d.weekday() in wanted:
            out.append(d)
    return out


def specialty_doctors(conn, slug):
    return conn.execute(
        "SELECT d.* FROM doctors d JOIN specialties s ON s.id = d.specialty_id"
        " WHERE s.slug = ? AND d.active = 1 ORDER BY d.name_ar", (slug,)).fetchall()


# ------------------------------------------------------------------- hours

def _fmt_time(t):
    h, m = (int(x) for x in t.split(":"))
    suffix = "صباحًا" if h < 12 else ("ظهرًا" if h == 12 else "مساءً")
    return f"{h % 12 or 12}:{m:02d} {suffix}"


def clinic_hours(conn):
    """The clinic's real opening hours, computed from the doctors table.

    Every page that states opening hours renders this, so the hero, the visit
    block and the booking pages cannot drift apart from the data.
    """
    rows = conn.execute(
        "SELECT d.start_time, d.end_time, d.days, s.slug FROM doctors d"
        " JOIN specialties s ON s.id = d.specialty_id WHERE d.active = 1").fetchall()
    morning = [r for r in rows if r["start_time"] < "12:00"]
    evening = [r for r in rows if r["start_time"] >= "12:00"]
    labs = [r for r in rows if r["slug"] == "labs"]
    days = set()
    for r in rows:
        days.update(int(x) for x in r["days"].split(","))
    weekdays = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
    missing = [weekdays[d] for d in range(7) if d not in days]
    out = {
        "morning": (f"{_fmt_time(min(r['start_time'] for r in morning))} – "
                    f"{_fmt_time(max(r['end_time'] for r in morning))}") if morning else "",
        "evening": (f"{_fmt_time(min(r['start_time'] for r in evening))} – "
                    f"{_fmt_time(max(r['end_time'] for r in evening))}") if evening else "",
        "labs": (f"{_fmt_time(min(r['start_time'] for r in labs))} – "
                 f"{_fmt_time(max(r['end_time'] for r in labs))}") if labs else "",
        "days": "طول أيام الأسبوع" if not missing else "كل الأيام ما عدا " + " و".join(missing),
    }
    return out
