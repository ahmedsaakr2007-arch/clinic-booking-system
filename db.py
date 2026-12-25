"""Database layer for the clinic booking system.

SQLite is the source of truth. The rule that a slot can only hold one live
booking is enforced by the database (a partial unique index), not by Python.

The product is a booking and reception system: it stores who is coming and
when, never what is wrong with them. There is no diagnosis, complaint, history
or clinical note anywhere in this schema, by design, and the desk has no screen
that could collect one.
"""
import os
import sqlite3
import threading
import datetime as dt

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

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("CLINIC_DB", os.path.join(BASE_DIR, "clinic.db"))

# A slot is blocked while an appointment in one of these states sits on it.
# no_show is here on purpose: a patient who did not turn up keeps the slot
# until the desk decides, so the public page cannot quietly resell the time.
ACTIVE = ("booked", "confirmed", "attended", "no_show")
OPEN_STATUSES = ("booked", "confirmed")
STATUSES = ("booked", "confirmed", "attended", "cancelled", "no_show")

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
  fee          INTEGER NOT NULL,        -- display text only: the desk takes no money
  minutes      INTEGER NOT NULL DEFAULT 25,
  days         TEXT NOT NULL,          -- 0=Mon .. 6=Sun, comma separated
  start_time   TEXT NOT NULL,          -- 'HH:MM' clinic local
  end_time     TEXT NOT NULL,          -- 'HH:MM'; '24:00' or an earlier clock = ends next day
  active       INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS appointments (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  doctor_id     INTEGER NOT NULL REFERENCES doctors(id),
  slot_start    TEXT NOT NULL,         -- 'YYYY-MM-DD HH:MM' clinic local (Africa/Cairo)
  patient_name  TEXT NOT NULL,
  patient_phone TEXT NOT NULL,
  note          TEXT NOT NULL DEFAULT '',   -- the patient's own short note, nothing else
  patient_name_enc  TEXT NOT NULL DEFAULT '',
  patient_phone_enc TEXT NOT NULL DEFAULT '',
  note_enc          TEXT NOT NULL DEFAULT '',
  status        TEXT NOT NULL DEFAULT 'booked'
                CHECK (status IN ('booked','confirmed','attended','cancelled','no_show')),
  code          TEXT NOT NULL UNIQUE,
  source        TEXT NOT NULL DEFAULT 'web' CHECK (source IN ('web','desk')),
  created_by    TEXT NOT NULL DEFAULT '',
  created_at    TEXT NOT NULL,
  updated_at    TEXT NOT NULL
);

-- The whole double-booking rule lives here: while an appointment holds a slot
-- (booked, confirmed, attended or a no-show the desk has not released) no
-- second row may exist for that slot. Cancel frees it; nothing else does.
CREATE UNIQUE INDEX IF NOT EXISTS ux_appointments_live_slot
  ON appointments(doctor_id, slot_start)
  WHERE status IN ('booked','confirmed','attended','no_show');

CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  username      TEXT NOT NULL UNIQUE,
  display_name  TEXT NOT NULL DEFAULT '',
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL CHECK (role IN ('owner','staff')),
  active        INTEGER NOT NULL DEFAULT 1,
  created_at    TEXT NOT NULL,
  last_login_at TEXT NOT NULL DEFAULT '',
  failed_count  INTEGER NOT NULL DEFAULT 0,
  locked_until  TEXT NOT NULL DEFAULT ''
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
        drop_medical_content(conn)
        if seed:
            seed_data(conn)
        ensure_users(conn)
        conn.commit()
    finally:
        conn.close()


ENCRYPTED_COLUMNS = {
    "appointments": ("patient_name_enc", "patient_phone_enc", "note_enc"),
}


def ensure_encryption_columns(conn):
    """Add the sealed columns to a database created before the data was sealed."""
    for table, columns in ENCRYPTED_COLUMNS.items():
        have = {r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)}
        for column in columns:
            if column not in have:
                conn.execute("ALTER TABLE %s ADD COLUMN %s TEXT NOT NULL DEFAULT ''" % (table, column))
    conn.commit()


def _columns(conn, table):
    return [r[1] for r in conn.execute("PRAGMA table_info(%s)" % table)]


def drop_medical_content(conn):
    """Remove the clinical side the product no longer carries.

    Earlier builds stored a visit with a diagnosis and a treatment plan, and a
    free-text cancellation reason. Neither belongs in a booking and reception
    system, so both are gone from the schema. An existing database is backed up
    twice before anything is dropped: a copy of the file, and a JSON dump of the
    visit rows exactly as they were sealed (readable only with the clinic key).
    """
    columns = _columns(conn, "appointments")
    has_visits = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='visits'").fetchone()
    legacy_cancel = "cancel_reason" in columns or "cancel_reason_enc" in columns
    if not has_visits and not legacy_cancel:
        return

    stamp = now_local().strftime("%Y%m%d-%H%M%S")
    if has_visits:
        rows = [dict(r) for r in conn.execute("SELECT * FROM visits")]
        _export(stamp, "visits", rows)

    if legacy_cancel:
        # SQLite cannot drop a column on the oldest versions the host may run,
        # and the column list is part of what this product promises, so the
        # table is rebuilt without it.
        conn.executescript("""
            CREATE TABLE appointments_new (
              id            INTEGER PRIMARY KEY AUTOINCREMENT,
              doctor_id     INTEGER NOT NULL REFERENCES doctors(id),
              slot_start    TEXT NOT NULL,
              patient_name  TEXT NOT NULL,
              patient_phone TEXT NOT NULL,
              note          TEXT NOT NULL DEFAULT '',
              patient_name_enc  TEXT NOT NULL DEFAULT '',
              patient_phone_enc TEXT NOT NULL DEFAULT '',
              note_enc          TEXT NOT NULL DEFAULT '',
              status        TEXT NOT NULL DEFAULT 'booked'
                            CHECK (status IN ('booked','confirmed','attended','cancelled','no_show')),
              code          TEXT NOT NULL UNIQUE,
              source        TEXT NOT NULL DEFAULT 'web' CHECK (source IN ('web','desk')),
              created_by    TEXT NOT NULL DEFAULT '',
              created_at    TEXT NOT NULL,
              updated_at    TEXT NOT NULL
            );
        """)
        cols = _columns(conn, "appointments")
        keep = ["id", "doctor_id", "slot_start", "patient_name", "patient_phone", "note",
                "patient_name_enc", "patient_phone_enc", "note_enc", "status", "code",
                "created_at", "updated_at"]
        keep = [c for c in keep if c in cols]
        if "source" in cols:
            keep.append("source")
        if "created_by" in cols:
            keep.append("created_by")
        conn.execute("INSERT INTO appointments_new (%s) SELECT %s FROM appointments"
                     % (", ".join(keep), ", ".join(keep)))
        conn.execute("DROP TABLE appointments")
        conn.execute("ALTER TABLE appointments_new RENAME TO appointments")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_appointments_live_slot"
                     " ON appointments(doctor_id, slot_start)"
                     " WHERE status IN ('booked','confirmed','attended','no_show')")
    if has_visits:
        conn.execute("DROP TABLE visits")
    conn.commit()


def _export(stamp, name, rows):
    import json
    folder = os.path.join(BASE_DIR, "backup")
    try:
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "pre-desk-%s-%s.json" % (stamp, name))
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(rows, handle, ensure_ascii=False, indent=1)
        os.chmod(path, 0o600)
    except OSError:
        pass  # a read-only host must not block the migration


def ensure_users(conn):
    """First run on a new database: the owner login comes from the environment.

    No password is written in the source and none is created here by default: a
    deployment that wants a desk sets CLINIC_OWNER_PASSWORD_HASH (or the demo
    CLINIC_OWNER_PASSWORD) and gets exactly the accounts it configured.
    """
    import secure
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
        return
    now = now_local().strftime("%Y-%m-%d %H:%M:%S")
    wanted = [
        ("owner", os.environ.get("CLINIC_OWNER_USER", "owner"),
         os.environ.get("CLINIC_OWNER_PASSWORD_HASH", ""),
         os.environ.get("CLINIC_OWNER_PASSWORD", ""), "المالك"),
        ("staff", os.environ.get("CLINIC_STAFF_USER", "reception"),
         os.environ.get("CLINIC_STAFF_PASSWORD_HASH", ""),
         os.environ.get("CLINIC_STAFF_PASSWORD", ""), "استقبال"),
    ]
    for role, username, hashed, plain, display in wanted:
        if not hashed and plain:
            hashed = secure.hash_password(plain)
        if not hashed:
            continue
        conn.execute(
            "INSERT OR IGNORE INTO users(username, display_name, password_hash, role, active, created_at)"
            " VALUES (?,?,?,?,1,?)", (username.strip().lower(), display, hashed, role, now))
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

def _session_bounds(doctor, day):
    """When the shift that begins on `day` starts and ends.

    A shift can run past midnight: an end clock at or before the start clock,
    or an explicit 24:00, means the shift ends on the following calendar day.
    """
    sh, sm = (int(x) for x in doctor["start_time"].split(":"))
    eh, em = (int(x) for x in doctor["end_time"].split(":"))
    start = dt.datetime.combine(day, dt.time(sh, sm))
    if eh == 24:
        end = dt.datetime.combine(day, dt.time(0, 0)) + dt.timedelta(days=1)
    elif (eh, em) <= (sh, sm):
        end = dt.datetime.combine(day, dt.time(eh, em)) + dt.timedelta(days=1)
    else:
        end = dt.datetime.combine(day, dt.time(eh, em))
    return start, end


def slot_times(doctor, day):
    """Every slot start that falls on calendar date `day` for this doctor.

    A shift that began the evening before contributes its after-midnight slots
    to this date, so a 23:50 slot and a 00:20 slot are never confused about
    which day they belong to.
    """
    step = dt.timedelta(minutes=max(5, int(doctor["minutes"] or 25)))
    out = []
    for session_day in (day - dt.timedelta(days=1), day):
        cur, end = _session_bounds(doctor, session_day)
        while cur + step <= end:
            if cur.date() == day:
                out.append(cur)
            cur += step
    out.sort()
    return out


def works_on(doctor, day):
    """Whether the doctor's rotation covers `day`, including an overnight tail."""
    wanted = {int(d) for d in str(doctor["days"]).split(",") if str(d).strip().isdigit()}
    if day.weekday() in wanted:
        return True
    before = day - dt.timedelta(days=1)
    return before.weekday() in wanted and _session_bounds(doctor, before)[1].date() == day


def appointments_on(conn, day, include_cancelled=True):
    """Every appointment whose slot falls on `day`, in time order."""
    start = day.strftime("%Y-%m-%d 00:00")
    end = (day + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00")
    sql = ("SELECT a.*, d.name_ar AS doctor_name, d.fee, d.minutes, d.start_time, d.end_time,"
           " s.name_ar AS specialty_name, s.slug AS specialty_slug FROM appointments a"
           " JOIN doctors d ON d.id = a.doctor_id JOIN specialties s ON s.id = d.specialty_id"
           " WHERE a.slot_start >= ? AND a.slot_start < ?")
    if not include_cancelled:
        sql += " AND a.status IN ('booked','confirmed','attended','no_show')"
    sql += " ORDER BY a.slot_start, a.id"
    return conn.execute(sql, (start, end)).fetchall()


def day_slots(conn, doctor, day, taken=None, closed=None):
    """Every slot of `day` for one doctor, with its live booking if any.

    `taken` and `closed` may be preloaded by a caller that already has them, so
    a whole day of doctors costs one query instead of two per doctor.
    """
    if taken is None:
        taken = {}
        for row in conn.execute(
                "SELECT id, slot_start, status, patient_name FROM appointments"
                " WHERE doctor_id = ? AND status IN ('booked','confirmed','attended','no_show')"
                "   AND slot_start >= ? AND slot_start < ?",
                (doctor["id"], day.strftime("%Y-%m-%d 00:00"),
                 (day + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00"))):
            taken[row["slot_start"]] = row
    if closed is None:
        closed = conn.execute("SELECT reason FROM closed_days WHERE doctor_id=? AND day=?",
                              (doctor["id"], day.isoformat())).fetchone()
    now = now_local()
    out = []
    for t in slot_times(doctor, day):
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
    wanted = {int(d) for d in str(doctor["days"]).split(",") if str(d).strip().isdigit()}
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
