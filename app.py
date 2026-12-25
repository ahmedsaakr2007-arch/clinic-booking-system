"""نظام حجز مواعيد العيادة — Flask app.

Three faces:
  * patient side  /            browse specialties, doctors, slots, book, follow the booking
  * desk side     /desk        today, doctor by doctor: arrived, no-show, cancel, move,
                               phone bookings, patient lookup  (see desk.py)
  * demo          /demo/start  a stranger's own throwaway copy of the whole system
"""
import os
import re
import secrets
import sqlite3
import threading
import time
import datetime as dt

from flask import (Flask, abort, flash, redirect, render_template, request,
                   session, url_for)

import clinic_core as core
import db
import demo
import observability
import secure
from clinic_core import (WEEKDAYS, MONTHS, STATUS_AR, ar_date, ar_date_short,
                         check_csrf, clean_phone, csrf_token, mask_phone,
                         parse_day)

app = Flask(__name__)
_secret = os.environ.get("CLINIC_SECRET")
if not _secret:
    raise RuntimeError(
        "CLINIC_SECRET is not set. The app refuses to start with a secret written "
        "in the source; set CLINIC_SECRET in the environment (or in the host's WSGI file)."
    )
app.secret_key = _secret
app.config["SESSION_COOKIE_SECURE"] = True
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["PERMANENT_SESSION_LIFETIME"] = dt.timedelta(hours=12)

# Errors go to the dashboard only when the host set SENTRY_DSN, and never with a
# patient's name, phone or note inside them.
observability.init_app(app)

# One line at startup naming the key the app will use, so a migration run on the
# same database can be compared with it: the same id is the same key.
app.logger.info("encryption key: %s (id %s)", secure.KEY_SOURCE, secure.KEYRING.kid)

# A booking code is six characters, so the code is the only thing standing
# between a stranger and somebody's booking. Failed code lookups are counted per
# client address; a real visitor who mistypes a few times and then gets it right
# is cleared. The address comes from the connection itself, never from a header
# a client can set.
LOOKUP_WINDOW = int(os.environ.get("CLINIC_LOOKUP_WINDOW", "600"))
LOOKUP_MAX_FAILS = int(os.environ.get("CLINIC_LOOKUP_MAX", "15"))
_lookup_lock = threading.Lock()
_lookup_fails = {}


def _recent_fails(addr, now):
    return [t for t in _lookup_fails.get(addr, ()) if now - t < LOOKUP_WINDOW]


def lookup_blocked():
    now = time.time()
    with _lookup_lock:
        return len(_recent_fails(core.client_addr(), now)) >= LOOKUP_MAX_FAILS


def lookup_failed():
    now = time.time()
    addr = core.client_addr()
    with _lookup_lock:
        hits = _recent_fails(addr, now)
        hits.append(now)
        _lookup_fails[addr] = hits
        if len(_lookup_fails) > 500:
            for k in [k for k in _lookup_fails if not _recent_fails(k, now)]:
                _lookup_fails.pop(k, None)


def lookup_cleared():
    with _lookup_lock:
        _lookup_fails.pop(core.client_addr(), None)


TOO_MANY = "محاولات كتير في وقت قصير. استنى شوية وجرب تاني."


@app.template_filter("mask_phone")
def _mask_phone(value):
    return mask_phone(value)


app.jinja_env.globals.update(
    ar_date=ar_date, ar_date_short=ar_date_short, months=MONTHS, weekdays=WEEKDAYS,
    STATUS_AR=STATUS_AR, status_ar=core.STATUS_AR, STATUS_PATIENT=core.STATUS_PATIENT,
    today=db.now_local().date(), now=db.now_local(),
    tomorrow=db.now_local().date() + dt.timedelta(days=1), csrf_token=csrf_token)


@app.before_request
def _demo_session():
    """Point a demo visitor at their own copy of the database, and only there.

    The copy is deleted when it expires or when they close the demo; a session
    that outlives it is dropped here rather than falling back to the live file.
    """
    token = session.get("demo")
    if not token:
        return None
    path = demo.path(token)
    if not path:
        session.pop("demo", None)
        flash("خلصت الجلسة التجريبية. تقدر تبدأ واحدة جديدة من الصفحة الرئيسية.")
        return redirect(url_for("index"))
    db.set_path(path)
    return None


@app.teardown_appcontext
def _demo_teardown(_exc):
    db.clear_path()


@app.before_request
def _ensure_db():
    if not os.path.exists(db.current_path()):
        db.init()


CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline' "
       "https://fonts.googleapis.com; img-src 'self' data:; font-src https://fonts.gstatic.com; "
       "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


@app.before_request
def force_https():
    if request.scheme == "http":
        return redirect(request.url.replace("http://", "https://", 1), code=301)


@app.after_request
def _security_headers(resp):
    """The same policy the templates carry, sent as headers too.

    A meta tag cannot enforce frame-ancestors: browsers ignore it there. Sent as
    a header it is enforced, and X-Frame-Options covers the browsers that never
    look at frame-ancestors at all. The desk and the demo copies also tell every
    crawler to stay out: the desk is not linked from the public pages and must
    not turn up in a search result.
    """
    resp.headers.setdefault("Content-Security-Policy", CSP)
    resp.headers.setdefault("X-Frame-Options", "DENY")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.path.startswith("/desk") or request.path.startswith("/demo"):
        resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow, noarchive")
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


# ------------------------------------------------------------------ helpers

def new_code(conn):
    alphabet = "ACDEFGHJKLMNPQRSTUVWXY3456789"
    while True:
        code = "".join(secrets.choice(alphabet) for _ in range(6))
        if not conn.execute("SELECT 1 FROM appointments WHERE code = ?", (code,)).fetchone():
            return code


def doctor_or_404(conn, doctor_id):
    row = conn.execute(
        "SELECT d.*, s.name_ar AS specialty_name, s.slug AS specialty_slug"
        " FROM doctors d JOIN specialties s ON s.id = d.specialty_id WHERE d.id = ?",
        (doctor_id,)).fetchone()
    if not row:
        abort(404)
    return row


# ------------------------------------------------------------- patient side

@app.get("/")
def index():
    conn = db.connect()
    try:
        specs = conn.execute("SELECT * FROM specialties ORDER BY id").fetchall()
        doctors = conn.execute(
            "SELECT d.*, s.name_ar AS specialty_name FROM doctors d"
            " JOIN specialties s ON s.id = d.specialty_id WHERE d.active = 1"
            " ORDER BY s.id, d.name_ar").fetchall()
        hours = db.clinic_hours(conn)
    finally:
        conn.close()
    return render_template("index.html", specs=specs, doctors=doctors, hours=hours)


@app.get("/book")
def book_start():
    conn = db.connect()
    try:
        specs = conn.execute("SELECT * FROM specialties ORDER BY id").fetchall()
        counts = {r["specialty_id"]: r["n"] for r in conn.execute(
            "SELECT specialty_id, COUNT(*) AS n FROM doctors WHERE active = 1 GROUP BY specialty_id")}
    finally:
        conn.close()
    return render_template("book_specialties.html", specs=specs, counts=counts)


@app.get("/book/<slug>")
def book_specialty(slug):
    conn = db.connect()
    try:
        spec = conn.execute("SELECT * FROM specialties WHERE slug = ?", (slug,)).fetchone()
        if not spec:
            abort(404)
        doctors = db.specialty_doctors(conn, slug)
    finally:
        conn.close()
    return render_template("book_doctors.html", spec=spec, doctors=doctors)


@app.get("/book/doctor/<int:doctor_id>")
def book_doctor(doctor_id):
    conn = db.connect()
    try:
        doctor = doctor_or_404(conn, doctor_id)
        days = db.open_days(doctor)
        if request.args.get("day"):
            day = parse_day(request.args.get("day"))
        else:
            day = days[0] if days else db.now_local().date()
            for candidate in days:
                if any(s["state"] == "free" for s in db.day_slots(conn, doctor, candidate)):
                    day = candidate
                    break
        if day not in days:
            days = sorted(days + [day])
        slots = db.day_slots(conn, doctor, day)
        closed = conn.execute("SELECT reason FROM closed_days WHERE doctor_id=? AND day=?",
                              (doctor_id, day.isoformat())).fetchone()
    finally:
        conn.close()
    return render_template("book_slots.html", doctor=doctor, days=days, day=day,
                           slots=slots, closed=closed)


def _conflict(conn, doctor, slot):
    """The page a patient sees when the slot is already gone."""
    day = slot.date()
    days = db.open_days(doctor)
    if day not in days:
        days = sorted(days + [day])
    return render_template("conflict.html", doctor=doctor, slot=slot, day=day,
                           days=days, slots=db.day_slots(conn, doctor, day)), 409


@app.post("/book/doctor/<int:doctor_id>")
def book_submit(doctor_id):
    check_csrf()
    conn = db.connect()
    try:
        doctor = doctor_or_404(conn, doctor_id)
        raw_slot = request.form.get("slot", "")
        try:
            slot = dt.datetime.strptime(raw_slot, "%Y-%m-%d %H:%M")
        except ValueError:
            abort(400, "الموعد المطلوب غير صالح.")
        name = (request.form.get("name") or "").strip()
        phone = clean_phone(request.form.get("phone"))
        note = (request.form.get("note") or "").strip()[:400]

        # Availability is re-checked here, on the server, at the moment of
        # submit: the slot must really be one of this doctor's slots for that
        # day and still free (not past, not a closed day, not already booked).
        # The insert below is still guarded by the database's unique index, so a
        # slot taken between this check and the insert is refused there too.
        chosen = next((s for s in db.day_slots(conn, doctor, slot.date())
                       if s["start"] == slot), None)
        if chosen is None:
            abort(400, "الموعد المطلوب مش من مواعيد الطبيب في اليوم ده.")
        if chosen["state"] == "taken":
            return _conflict(conn, doctor, slot)

        errors = []
        if chosen["state"] == "closed":
            errors.append("العيادة مقفولة في اليوم ده، اختار يوم تاني.")
        elif chosen["state"] == "past":
            errors.append("الموعد ده فات، اختار ميعاد تاني.")
        if len(name) < 3:
            errors.append("اكتب الاسم بالكامل.")
        if not phone:
            errors.append("رقم الموبايل لازم يكون ١١ رقم ويبدأ بـ 010 أو 011 أو 012 أو 015.")
        if errors:
            days = db.open_days(doctor)
            day = slot.date()
            if day not in days:
                days = sorted(days + [day])
            closed = conn.execute("SELECT reason FROM closed_days WHERE doctor_id=? AND day=?",
                                  (doctor_id, day.isoformat())).fetchone()
            return render_template("book_slots.html", doctor=doctor, days=days, day=day,
                                   slots=db.day_slots(conn, doctor, day), closed=closed,
                                   errors=errors, form={"name": name, "phone": request.form.get("phone", ""),
                                                        "note": note, "slot": raw_slot}), 400
        now = db.now_local().strftime("%Y-%m-%d %H:%M:%S")
        try:
            # The name, phone and note are sealed after the insert because the
            # row id is part of the seal; the plaintext columns stay empty.
            cur = conn.execute(
                "INSERT INTO appointments(doctor_id, slot_start, patient_name, patient_phone,"
                " note, status, code, source, created_by, created_at, updated_at)"
                " VALUES (?,?,?,?,?,'booked',?,'web','patient',?,?)",
                (doctor_id, slot.strftime("%Y-%m-%d %H:%M"), "", "", "",
                 new_code(conn), now, now))
            secure.seal_appointment(conn, cur.lastrowid,
                                    {"patient_name": name, "patient_phone": phone, "note": note})
            db.log(conn, "patient", "book", f"appt {cur.lastrowid} {slot:%Y-%m-%d %H:%M}")
            conn.commit()
        except sqlite3.IntegrityError:
            # The database refused a second live booking on this slot. That
            # refusal is an answer, not a crash: show the patient the slot as
            # taken and offer the free times around it.
            conn.rollback()
            return _conflict(conn, doctor, slot)
        code = conn.execute("SELECT code FROM appointments WHERE id = ?", (cur.lastrowid,)).fetchone()["code"]
        return redirect(url_for("ticket", code=code, fresh=1))
    finally:
        conn.close()


@app.route("/lookup", methods=["GET", "POST"])
def lookup():
    """Reopen a booking from its code, for a patient who lost the tab."""
    error = None
    code = ""
    if request.method == "POST":
        check_csrf()
        if lookup_blocked():
            return render_template("lookup.html", error=TOO_MANY, code=""), 429
        code = (request.form.get("code") or "").strip().upper()
        conn = db.connect()
        try:
            row = conn.execute("SELECT code FROM appointments WHERE code = ?", (code,)).fetchone()
        finally:
            conn.close()
        if row:
            lookup_cleared()
            return redirect(url_for("ticket", code=row["code"]))
        lookup_failed()
        error = "مفيش موعد بالكود ده. راجع الكود اللي ظهر في آخر الحجز."
    return render_template("lookup.html", error=error, code=code)


@app.get("/t/<code>")
def ticket(code):
    conn = db.connect()
    try:
        row = conn.execute(
            "SELECT a.*, d.name_ar AS doctor_name, d.title_ar, d.fee, d.minutes,"
            " s.name_ar AS specialty_name FROM appointments a"
            " JOIN doctors d ON d.id = a.doctor_id JOIN specialties s ON s.id = d.specialty_id"
            " WHERE a.code = ?", (code.upper(),)).fetchone()
        if row:
            row = secure.open_row(row, "appointments")
        if not row:
            if lookup_blocked():
                return render_template("lookup.html", error=TOO_MANY, code=""), 429
            lookup_failed()
            abort(404)
    finally:
        conn.close()
    slot = dt.datetime.strptime(row["slot_start"], "%Y-%m-%d %H:%M")
    return render_template("ticket.html", a=row, slot=slot,
                           fresh=request.args.get("fresh"))


@app.post("/t/<code>/cancel")
def ticket_cancel(code):
    check_csrf()
    conn = db.connect()
    try:
        row = conn.execute("SELECT * FROM appointments WHERE code = ?", (code.upper(),)).fetchone()
        if not row:
            abort(404)
        if row["status"] in ("booked", "confirmed"):
            conn.execute("UPDATE appointments SET status='cancelled', updated_at=? WHERE id = ?",
                         (db.now_local().strftime("%Y-%m-%d %H:%M:%S"), row["id"]))
            db.log(conn, "patient", "cancel", f"appt {row['id']}")
            conn.commit()
            flash("الموعد اتلغى، والميعاد رجع متاح تاني.")
        else:
            flash("الموعد ده مش قابل للإلغاء في حالته الحالية.")
    finally:
        conn.close()
    return redirect(url_for("ticket", code=code.upper()))


# ------------------------------------------------------------------- demo

@app.post("/demo/start")
def demo_start():
    """Walk a stranger straight into a copy of the clinic. No signup, no code."""
    check_csrf()
    token = demo.start(core.client_addr())
    if not token:
        return render_template("demo_busy.html"), 429
    session.clear()
    session["demo"] = token
    session["csrf"] = secrets.token_urlsafe(16)
    day = demo.board_day(token)
    return redirect(url_for("desk", day=day) if day else url_for("desk"))


@app.post("/demo/exit")
def demo_exit():
    check_csrf()
    demo.stop(session.get("demo"))
    session.clear()
    return redirect(url_for("index"))


@app.context_processor
def _demo_flag():
    return {"demo_active": bool(session.get("demo"))}


@app.get("/healthz")
def healthz():
    conn = db.connect()
    try:
        n = conn.execute("SELECT COUNT(*) FROM doctors").fetchone()[0]
    finally:
        conn.close()
    return {"ok": True, "doctors": n, "time": db.now_local().isoformat()}




# The reception desk: one screen, a login, and the owner's settings page.
import desk as _desk  # noqa: E402

_desk.register(app)

if __name__ == "__main__":
    # Local runs only: CLINIC_LOCAL_TLS=1 serves this one process over a
    # throwaway certificate so a test run can speak HTTPS, the way the app
    # insists on everywhere else. The WSGI host never takes this path.
    db.init()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)), debug=False,
            ssl_context="adhoc" if os.environ.get("CLINIC_LOCAL_TLS") == "1" else None)
