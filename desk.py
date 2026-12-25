"""The reception desk.

One screen: today, doctor by doctor, slot by slot. Plus a login and an
owner-only settings page. Everything the desk can do is a status change or a
booking into a free slot; nothing here holds a diagnosis, takes money, deletes a
row or leaves the clinic it belongs to.

The double-booking rule is not implemented here. The database's partial unique
index owns it, and this module reports the clash it raises instead of working
around it.
"""
import datetime as dt
import secrets
import sqlite3
import time
from collections import defaultdict

from flask import (abort, flash, redirect, render_template, request, session,
                   url_for)

import clinic_core as core
import db
import secure

SESSION_HOURS = 12          # a desk session ends after this, whatever happens
IDLE_MINUTES = 240          # ...and after this long without a request
LOCK_AFTER = 5              # wrong passwords before the account locks
LOCK_MINUTES = 15
IP_WINDOW = 600             # per-address attempt window
IP_MAX = 15
LOOKUP_DAYS_BACK = 7
LOOKUP_DAYS_AHEAD = 60
LOOKUP_MAX = 40

TOO_MANY = "محاولات كتير في وقت قصير. استنى شوية وجرب تاني."
DAY_NAMES = core.WEEKDAYS

_ip_fails = {}
_dummy_hash = []


def _stamp(moment=None):
    return (moment or db.now_local()).strftime("%Y-%m-%d %H:%M:%S")


def _ip_blocked(addr):
    now = time.time()
    hits = [t for t in _ip_fails.get(addr, ()) if now - t < IP_WINDOW]
    _ip_fails[addr] = hits
    return len(hits) >= IP_MAX


def _ip_fail(addr):
    now = time.time()
    hits = [t for t in _ip_fails.get(addr, ()) if now - t < IP_WINDOW]
    hits.append(now)
    _ip_fails[addr] = hits
    if len(_ip_fails) > 500:
        for key in [k for k, v in _ip_fails.items() if not v or now - v[-1] > IP_WINDOW]:
            _ip_fails.pop(key, None)


def _dummy():
    """A hash to compare against when the username does not exist, so a wrong
    name and a wrong password cost the same time."""
    if not _dummy_hash:
        _dummy_hash.append(secure.hash_password(secrets.token_urlsafe(12)))
    return _dummy_hash[0]


# ------------------------------------------------------------------- access

def current_user():
    """The signed-in desk user, or None.

    A demo visitor is a staff-level user of their own throwaway copy: they see
    the same screen, and the settings page stays shut.
    """
    info = session.get("desk")
    if not info:
        if session.get("demo"):
            return {"uid": 0, "u": "demo", "r": "staff", "n": "نسخة تجريبية", "demo": True}
        return None
    now = time.time()
    if (now - session.get("desk_seen", 0) > IDLE_MINUTES * 60
            or now - session.get("desk_at", 0) > SESSION_HOURS * 3600):
        session.pop("desk", None)
        return None
    session["desk_seen"] = now
    return info


def _require():
    if current_user():
        return None
    return redirect(url_for("desk_login", next=request.path))


def _require_owner():
    user = current_user()
    if not user:
        return redirect(url_for("desk_login", next=request.path))
    if user["r"] != "owner":
        return render_template("desk_forbidden.html", user=user), 403
    return None


def _safe_next():
    target = request.args.get("next") or request.form.get("next") or ""
    if target.startswith("/desk") and "//" not in target:
        return target
    return url_for("desk")


# --------------------------------------------------------------- the screen

def _doctors(conn):
    return conn.execute(
        "SELECT d.*, s.name_ar AS specialty_name, s.slug AS specialty_slug"
        " FROM doctors d JOIN specialties s ON s.id = d.specialty_id"
        " WHERE d.active = 1 ORDER BY s.id, d.name_ar").fetchall()


def _hours_label(doctor):
    start = doctor["start_time"]
    end = doctor["end_time"]
    if end == "24:00":
        end = "12:00 ص (اليوم اللي بعده)"
    elif end <= start:
        end = end + " (اليوم اللي بعده)"
    return f"{start} – {end}"


def day_view(conn, day):
    """Every doctor working that day, with the full slot list in time order."""
    now = db.now_local()
    rows = db.appointments_on(conn, day)
    by_doctor = defaultdict(list)
    for row in rows:
        by_doctor[row["doctor_id"]].append(secure.open_row(row, "appointments"))
    closed = {r["doctor_id"]: r["reason"] for r in conn.execute(
        "SELECT doctor_id, reason FROM closed_days WHERE day = ?", (day.isoformat(),))}
    sections = []
    for doctor in _doctors(conn):
        slots = db.slot_times(doctor, day)
        appointments = by_doctor.get(doctor["id"], [])
        if not slots and not appointments:
            continue
        live = {a["slot_start"]: a for a in appointments if a["status"] != "cancelled"}
        cancelled = [a for a in appointments if a["status"] == "cancelled"]
        times = sorted(set(slots) | {dt.datetime.strptime(a["slot_start"], "%Y-%m-%d %H:%M")
                                     for a in appointments})
        rows_out = []
        for moment in times:
            key = moment.strftime("%Y-%m-%d %H:%M")
            rows_out.append({
                "key": key,
                "label": moment.strftime("%H:%M"),
                "appt": live.get(key),
                "past": moment <= now,
                "closed": doctor["id"] in closed,
            })
        counts = {
            "total": len(live),
            "arrived": sum(1 for a in live.values() if a["status"] == "attended"),
            "waiting": sum(1 for a in live.values() if a["status"] in ("booked", "confirmed")),
            "noshow": sum(1 for a in live.values() if a["status"] == "no_show"),
            "free": sum(1 for i in rows_out if not i["appt"] and not i["past"] and not i["closed"]),
        }
        sections.append({
            "doctor": doctor,
            "hours": _hours_label(doctor),
            "rows": rows_out,
            "cancelled": cancelled,
            "counts": counts,
            "closed": closed.get(doctor["id"], ""),
        })
    totals = {
        "total": sum(s["counts"]["total"] for s in sections),
        "arrived": sum(s["counts"]["arrived"] for s in sections),
        "waiting": sum(s["counts"]["waiting"] for s in sections),
        "noshow": sum(s["counts"]["noshow"] for s in sections),
        "free": sum(s["counts"]["free"] for s in sections),
    }
    return sections, totals


def week_view(conn, day):
    """Seven days from today: how full each one is, and a way to step to it."""
    today = db.now_local().date()
    doctors = _doctors(conn)
    first = min(today, day)
    last = first + dt.timedelta(days=6)
    rows = conn.execute(
        "SELECT slot_start, doctor_id, status FROM appointments"
        " WHERE slot_start >= ? AND slot_start < ?",
        (first.strftime("%Y-%m-%d 00:00"), (last + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00"))).fetchall()
    booked = defaultdict(int)
    for row in rows:
        if row["status"] != "cancelled":
            booked[row["slot_start"][:10]] += 1
    closed = {(r["doctor_id"], r["day"]) for r in conn.execute(
        "SELECT doctor_id, day FROM closed_days WHERE day >= ? AND day <= ?",
        (first.isoformat(), last.isoformat()))}
    now = db.now_local()
    out = []
    for offset in range(7):
        current = first + dt.timedelta(days=offset)
        free = 0
        for doctor in doctors:
            if (doctor["id"], current.isoformat()) in closed:
                continue
            free += sum(1 for moment in db.slot_times(doctor, current) if moment > now)
        free -= booked.get(current.isoformat(), 0)
        out.append({
            "day": current,
            "label": core.ar_date_short(current),
            "weekday": DAY_NAMES[current.weekday()],
            "booked": booked.get(current.isoformat(), 0),
            "free": max(0, free),
            "is_today": current == today,
            "is_selected": current == day,
        })
    return out


def lookup(conn, query):
    """Find a booking by its code, or by the patient's mobile number.

    A code is looked up directly. A number is matched inside the database: the
    numbers themselves are sealed, so the comparison happens after opening a
    bounded window of rows, and a four-digit query matches the end of the
    number. Nothing searchable is stored in the clear.
    """
    query = (query or "").strip()
    if not query:
        return {"query": "", "results": []}
    results = []
    digits = core.phone_digits(query)
    code = query.upper()
    if len(code) == 6 and code.isalnum() and not digits:
        row = conn.execute(
            "SELECT a.*, d.name_ar AS doctor_name, s.name_ar AS specialty_name FROM appointments a"
            " JOIN doctors d ON d.id = a.doctor_id JOIN specialties s ON s.id = d.specialty_id"
            " WHERE a.code = ?", (code,)).fetchone()
        if row:
            results.append(secure.open_row(row, "appointments"))
    elif len(digits) >= 3:
        today = db.now_local().date()
        start = (today - dt.timedelta(days=LOOKUP_DAYS_BACK)).strftime("%Y-%m-%d 00:00")
        end = (today + dt.timedelta(days=LOOKUP_DAYS_AHEAD)).strftime("%Y-%m-%d 00:00")
        rows = conn.execute(
            "SELECT a.*, d.name_ar AS doctor_name, s.name_ar AS specialty_name FROM appointments a"
            " JOIN doctors d ON d.id = a.doctor_id JOIN specialties s ON s.id = d.specialty_id"
            " WHERE a.slot_start >= ? AND a.slot_start < ?"
            "   AND a.status IN ('booked','confirmed','attended','no_show')"
            " ORDER BY a.slot_start LIMIT 4000", (start, end)).fetchall()
        for row in rows:
            opened = secure.open_row(row, "appointments")
            phone = core.phone_digits(opened["patient_phone"])
            if (len(digits) >= 7 and phone == digits) or (len(digits) < 7 and phone.endswith(digits)):
                results.append(opened)
                if len(results) >= LOOKUP_MAX:
                    break
    for row in results:
        row["when"] = dt.datetime.strptime(row["slot_start"], "%Y-%m-%d %H:%M")
    results.sort(key=lambda r: r["when"])
    return {"query": query, "results": results}


def _free_slots(conn, doctor, day, skip_key=None):
    taken = {r["slot_start"] for r in conn.execute(
        "SELECT slot_start FROM appointments WHERE doctor_id = ? AND slot_start >= ? AND slot_start < ?"
        "   AND status IN ('booked','confirmed','attended','no_show')",
        (doctor["id"], day.strftime("%Y-%m-%d 00:00"),
         (day + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00")))}
    closed = conn.execute("SELECT 1 FROM closed_days WHERE doctor_id=? AND day=?",
                          (doctor["id"], day.isoformat())).fetchone()
    if closed:
        return []
    now = db.now_local()
    out = []
    for moment in db.slot_times(doctor, day):
        key = moment.strftime("%Y-%m-%d %H:%M")
        if key in taken or moment <= now or key == skip_key:
            continue
        out.append({"key": key, "label": moment.strftime("%H:%M")})
    return out


def _picker(conn, anchor, doctor_id, day, days_ahead, skip_key=None):
    """The doctor / day / free-slot choices for the book and move panels."""
    doctors = _doctors(conn)
    if not doctors:
        return None
    chosen = next((d for d in doctors if d["id"] == doctor_id), None)
    if chosen is None:
        chosen = next((d for d in doctors if db.works_on(d, day)), doctors[0])
    start = day
    days = []
    for offset in range(days_ahead):
        candidate = start + dt.timedelta(days=offset)
        if db.works_on(chosen, candidate) and db.slot_times(chosen, candidate):
            days.append(candidate)
    if not days:
        days = [day]
    if day not in days:
        day = days[0]
    return {
        "doctors": doctors,
        "doctor": chosen,
        "day": day,
        "days": days,
        "slots": _free_slots(conn, chosen, day, skip_key),
        "anchor": anchor,
    }


# -------------------------------------------------------------------- routes

def register(app):
    @app.route("/desk/login", methods=["GET", "POST"])
    def desk_login():
        if session.get("desk"):
            return redirect(_safe_next())
        error = None
        if request.method == "POST":
            core.check_csrf()
            addr = core.client_addr()
            if _ip_blocked(addr):
                return render_template("desk_login.html", error=TOO_MANY), 429
            username = (request.form.get("username") or "").strip().lower()
            password = request.form.get("password") or ""
            conn = db.connect()
            try:
                row = conn.execute("SELECT * FROM users WHERE username = ? AND active = 1",
                                   (username,)).fetchone()
                ok = False
                if row is None:
                    secure.verify_password(_dummy(), password)
                elif row["locked_until"] and row["locked_until"] > _stamp():
                    error = "الحساب مقفول مؤقتًا بعد محاولات غلط. جرّب بعد ربع ساعة."
                elif secure.verify_password(row["password_hash"], password):
                    ok = True
                    conn.execute("UPDATE users SET failed_count = 0, locked_until = '',"
                                 " last_login_at = ? WHERE id = ?", (_stamp(), row["id"]))
                    if secure.needs_rehash(row["password_hash"]):
                        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                                     (secure.hash_password(password), row["id"]))
                    db.log(conn, row["username"], "login", addr)
                    conn.commit()
                else:
                    fails = int(row["failed_count"] or 0) + 1
                    locked = _stamp(db.now_local() + dt.timedelta(minutes=LOCK_MINUTES)) \
                        if fails >= LOCK_AFTER else ""
                    conn.execute("UPDATE users SET failed_count = ?, locked_until = ? WHERE id = ?",
                                 (0 if locked else fails, locked, row["id"]))
                    db.log(conn, row["username"], "login-failed", addr)
                    conn.commit()
                if ok:
                    session.clear()
                    session["desk"] = {"uid": row["id"], "u": row["username"], "r": row["role"],
                                       "n": row["display_name"] or row["username"]}
                    session["desk_at"] = time.time()
                    session["desk_seen"] = time.time()
                    session["csrf"] = secrets.token_urlsafe(16)
                    return redirect(_safe_next())
            finally:
                conn.close()
            if not error:
                error = "الاسم أو كلمة السر غلط."
                _ip_fail(addr)
        return render_template("desk_login.html", error=error)

    @app.post("/desk/logout")
    def desk_logout():
        core.check_csrf()
        session.pop("desk", None)
        session.pop("desk_at", None)
        session.pop("desk_seen", None)
        return redirect(url_for("desk_login"))

    @app.get("/desk")
    def desk():
        guard = _require()
        if guard:
            return guard
        user = current_user()
        day = core.parse_day(request.args.get("day"))
        query = (request.args.get("q") or "").strip()
        panel = request.args.get("panel") or ""
        conn = db.connect()
        try:
            sections, totals = day_view(conn, day)
            week = week_view(conn, day)
            found = lookup(conn, query) if query else None
            book = move = None
            if panel == "book":
                doctor_id = _as_int(request.args.get("doctor"))
                anchor_day = core.parse_day(request.args.get("panel_day"), day)
                book = _picker(conn, None, doctor_id, anchor_day, 7)
                if book:
                    book["slot"] = (request.args.get("slot") or "").strip()
            elif panel == "move":
                appt = _appointment(conn, _as_int(request.args.get("id")))
                if appt:
                    doctor_id = _as_int(request.args.get("doctor")) or appt["doctor_id"]
                    anchor_day = core.parse_day(request.args.get("panel_day"),
                                                dt.datetime.strptime(appt["slot_start"], "%Y-%m-%d %H:%M").date())
                    move = _picker(conn, appt, doctor_id, anchor_day, 14, skip_key=appt["slot_start"])
        finally:
            conn.close()
        return render_template("desk.html", user=user, day=day, sections=sections, totals=totals,
                               week=week, found=found, panel=panel, book=book, move=move,
                               prev=day - dt.timedelta(days=1), nxt=day + dt.timedelta(days=1),
                               today=db.now_local().date(), status_ar=core.STATUS_AR,
                               now=db.now_local())

    @app.post("/desk/appt/<int:appt_id>/<action>")
    def desk_action(appt_id, action):
        guard = _require()
        if guard:
            return guard
        core.check_csrf()
        user = current_user()
        transitions = {
            "arrived": (("booked", "confirmed", "no_show"), "attended"),
            "no_show": (("booked", "confirmed"), "no_show"),
            "confirm": (("booked",), "confirmed"),
            "cancel": (("booked", "confirmed", "attended", "no_show"), "cancelled"),
        }
        if action not in transitions:
            abort(404)
        allowed, target = transitions[action]
        conn = db.connect()
        try:
            row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
            if not row:
                abort(404)
            if row["status"] not in allowed:
                flash("الموعد اتغيّر من حد تاني، اعمله تحديث للصفحة.")
                return redirect(url_for("desk", day=row["slot_start"][:10]))
            conn.execute("UPDATE appointments SET status = ?, updated_at = ? WHERE id = ?",
                         (target, _stamp(), appt_id))
            db.log(conn, user["u"], action, "appt %s -> %s" % (appt_id, target))
            conn.commit()
            flash("اتحدث الموعد.")
        finally:
            conn.close()
        return redirect(url_for("desk", day=request.form.get("day") or None))

    @app.post("/desk/appt/<int:appt_id>/move")
    def desk_move(appt_id):
        guard = _require()
        if guard:
            return guard
        core.check_csrf()
        user = current_user()
        target_slot = (request.form.get("slot") or "").strip()
        try:
            target = dt.datetime.strptime(target_slot, "%Y-%m-%d %H:%M")
        except ValueError:
            flash("اختار ميعاد من القايمة الأول.")
            return redirect(url_for("desk", panel="move", id=appt_id))
        conn = db.connect()
        try:
            row = conn.execute("SELECT * FROM appointments WHERE id = ?", (appt_id,)).fetchone()
            if not row:
                abort(404)
            if row["status"] not in ("booked", "confirmed"):
                flash("الموعد ده مش قابل للنقل في حالته الحالية.")
                return redirect(url_for("desk", day=row["slot_start"][:10]))
            doctor = conn.execute("SELECT * FROM doctors WHERE id = ? AND active = 1",
                                  (_as_int(request.form.get("doctor")) or row["doctor_id"],)).fetchone()
            if not doctor:
                flash("الطبيب ده مش متاح.")
                return redirect(url_for("desk", panel="move", id=appt_id))
            if not any(s.strftime("%Y-%m-%d %H:%M") == target_slot
                       for s in db.slot_times(doctor, target.date())):
                flash("الميعاد ده مش من مواعيد الطبيب في اليوم ده.")
                return redirect(url_for("desk", panel="move", id=appt_id))
            if target <= db.now_local():
                flash("الميعاد ده فات، اختار ميعاد جاي.")
                return redirect(url_for("desk", panel="move", id=appt_id))
            try:
                conn.execute("UPDATE appointments SET doctor_id = ?, slot_start = ?, updated_at = ?"
                             " WHERE id = ?", (doctor["id"], target_slot, _stamp(), appt_id))
                db.log(conn, user["u"], "move",
                       "appt %s %s -> %s %s" % (appt_id, row["slot_start"], doctor["id"], target_slot))
                conn.commit()
            except sqlite3.IntegrityError:
                conn.rollback()
                flash("الميعاد الجديد اتاخد في نفس اللحظة. اختار ميعاد تاني.")
                return redirect(url_for("desk", panel="move", id=appt_id))
            flash("الموعد اتنقل، وكود الحجز زي ما هو.")
        finally:
            conn.close()
        return redirect(url_for("desk", day=target.date().isoformat()))

    @app.post("/desk/book")
    def desk_book():
        guard = _require()
        if guard:
            return guard
        core.check_csrf()
        user = current_user()
        raw_slot = (request.form.get("slot") or "").strip()
        doctor_id = _as_int(request.form.get("doctor"))
        name = (request.form.get("name") or "").strip()[:80]
        phone = core.clean_phone(request.form.get("phone"))
        note = (request.form.get("note") or "").strip()[:200]
        errors = []
        try:
            slot = dt.datetime.strptime(raw_slot, "%Y-%m-%d %H:%M")
        except ValueError:
            slot = None
            errors.append("اختار ميعاد من القايمة.")
        if len(name) < 3:
            errors.append("اكتب اسم المريض.")
        if not phone:
            errors.append("رقم الموبايل لازم يكون ١١ رقم ويبدأ بـ 010 أو 011 أو 012 أو 015.")
        conn = db.connect()
        try:
            doctor = conn.execute("SELECT * FROM doctors WHERE id = ? AND active = 1",
                                  (doctor_id,)).fetchone() if doctor_id else None
            if not doctor:
                errors.append("اختار الطبيب.")
            elif slot and not any(s.strftime("%Y-%m-%d %H:%M") == raw_slot
                                  for s in db.slot_times(doctor, slot.date())):
                errors.append("الميعاد ده مش من مواعيد الطبيب في اليوم ده.")
            elif slot and slot <= db.now_local():
                errors.append("الميعاد ده فات، اختار ميعاد جاي.")
            if errors:
                for message in errors:
                    flash(message)
                return redirect(url_for("desk", panel="book", doctor=doctor_id,
                                        panel_day=slot.date().isoformat() if slot else None))
            now = _stamp()
            try:
                cur = conn.execute(
                    "INSERT INTO appointments(doctor_id, slot_start, patient_name, patient_phone,"
                    " note, status, code, source, created_by, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,'confirmed',?,'desk',?,?,?)",
                    (doctor["id"], raw_slot, "", "", "", _new_code(conn), user["u"], now, now))
                secure.seal_appointment(conn, cur.lastrowid,
                                        {"patient_name": name, "patient_phone": phone, "note": note})
                db.log(conn, user["u"], "desk-book", "appt %s %s %s" % (cur.lastrowid, doctor["id"], raw_slot))
                conn.commit()
            except sqlite3.IntegrityError:
                conn.rollback()
                flash("الميعاد ده اتاخد في نفس اللحظة. اختار ميعاد تاني.")
                return redirect(url_for("desk", panel="book", doctor=doctor_id,
                                        panel_day=slot.date().isoformat()))
            flash("اتسجل الحجز الهاتفي.")
        finally:
            conn.close()
        return redirect(url_for("desk", day=slot.date().isoformat()))

    # ------------------------------------------------------------- settings
    @app.get("/desk/settings")
    def desk_settings():
        guard = _require_owner()
        if guard:
            return guard
        conn = db.connect()
        try:
            specs = conn.execute("SELECT * FROM specialties ORDER BY id").fetchall()
            doctors = conn.execute(
                "SELECT d.*, s.name_ar AS specialty_name FROM doctors d"
                " JOIN specialties s ON s.id = d.specialty_id"
                " ORDER BY d.active DESC, s.id, d.name_ar").fetchall()
        finally:
            conn.close()
        return render_template("desk_settings.html", user=current_user(), specs=specs,
                               doctors=doctors, days_ar=DAY_NAMES)

    @app.post("/desk/settings/specialty/<int:spec_id>")
    def desk_specialty(spec_id):
        guard = _require_owner()
        if guard:
            return guard
        core.check_csrf()
        name = (request.form.get("name_ar") or "").strip()[:80]
        blurb = (request.form.get("blurb_ar") or "").strip()[:400]
        if len(name) < 2:
            flash("اسم الخدمة لازم يكون حرفين على الأقل.")
            return redirect(url_for("desk_settings"))
        conn = db.connect()
        try:
            if not conn.execute("SELECT 1 FROM specialties WHERE id = ?", (spec_id,)).fetchone():
                abort(404)
            conn.execute("UPDATE specialties SET name_ar = ?, blurb_ar = ? WHERE id = ?",
                         (name, blurb, spec_id))
            db.log(conn, current_user()["u"], "edit-specialty", "specialty %s" % spec_id)
            conn.commit()
        finally:
            conn.close()
        flash("اتحفظت الخدمة.")
        return redirect(url_for("desk_settings"))

    @app.post("/desk/settings/doctor/<int:doctor_id>")
    def desk_doctor(doctor_id):
        guard = _require_owner()
        if guard:
            return guard
        core.check_csrf()
        conn = db.connect()
        try:
            if not conn.execute("SELECT 1 FROM doctors WHERE id = ?", (doctor_id,)).fetchone():
                abort(404)
            data, errors = _doctor_payload(conn)
            if errors:
                for message in errors:
                    flash(message)
                return redirect(url_for("desk_settings"))
            conn.execute(
                "UPDATE doctors SET specialty_id = ?, name_ar = ?, title_ar = ?, bio_ar = ?,"
                " fee = ?, minutes = ?, days = ?, start_time = ?, end_time = ?, active = ?"
                " WHERE id = ?",
                (data["specialty_id"], data["name_ar"], data["title_ar"], data["bio_ar"],
                 data["fee"], data["minutes"], data["days"], data["start_time"],
                 data["end_time"], data["active"], doctor_id))
            db.log(conn, current_user()["u"], "edit-doctor", "doctor %s" % doctor_id)
            conn.commit()
        finally:
            conn.close()
        flash("اتحفظت بيانات الطبيب.")
        return redirect(url_for("desk_settings"))

    @app.post("/desk/settings/doctor/new")
    def desk_doctor_new():
        guard = _require_owner()
        if guard:
            return guard
        core.check_csrf()
        conn = db.connect()
        try:
            data, errors = _doctor_payload(conn)
            if errors:
                for message in errors:
                    flash(message)
                return redirect(url_for("desk_settings"))
            cur = conn.execute(
                "INSERT INTO doctors (specialty_id, name_ar, title_ar, bio_ar, fee, minutes,"
                " days, start_time, end_time, active) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (data["specialty_id"], data["name_ar"], data["title_ar"], data["bio_ar"],
                 data["fee"], data["minutes"], data["days"], data["start_time"],
                 data["end_time"], data["active"]))
            db.log(conn, current_user()["u"], "add-doctor", "doctor %s" % cur.lastrowid)
            conn.commit()
        finally:
            conn.close()
        flash("اتضاف الطبيب.")
        return redirect(url_for("desk_settings"))

    @app.get("/robots.txt")
    def robots():
        body = ("User-agent: *\n"
                "Disallow: /desk\n"
                "Disallow: /desk/\n"
                "Disallow: /demo\n"
                "Allow: /\n")
        return app.response_class(body, mimetype="text/plain")


# ------------------------------------------------------------------ helpers

def _as_int(value):
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _new_code(conn):
    alphabet = "ACDEFGHJKLMNPQRSTUVWXY3456789"
    while True:
        code = "".join(secrets.choice(alphabet) for _ in range(6))
        if not conn.execute("SELECT 1 FROM appointments WHERE code = ?", (code,)).fetchone():
            return code


def _appointment(conn, appt_id):
    if not appt_id:
        return None
    row = conn.execute(
        "SELECT a.*, d.name_ar AS doctor_name, s.name_ar AS specialty_name FROM appointments a"
        " JOIN doctors d ON d.id = a.doctor_id JOIN specialties s ON s.id = a.specialty_id"
        " WHERE a.id = ?", (appt_id,)).fetchone()
    return secure.open_row(row, "appointments") if row else None


TIME_RE = None


def _doctor_payload(conn):
    """Validate one doctor form. Returns (data, errors)."""
    import re
    global TIME_RE
    if TIME_RE is None:
        TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
    errors = []
    name = (request.form.get("name_ar") or "").strip()[:80]
    title = (request.form.get("title_ar") or "").strip()[:80]
    bio = (request.form.get("bio_ar") or "").strip()[:400]
    fee = _as_int(request.form.get("fee"))
    minutes = _as_int(request.form.get("minutes"))
    start = (request.form.get("start_time") or "").strip()
    end = (request.form.get("end_time") or "").strip()
    days = []
    for raw in request.form.getlist("days"):
        if raw.isdigit() and 0 <= int(raw) <= 6 and int(raw) not in days:
            days.append(int(raw))
    days.sort()
    spec = _as_int(request.form.get("specialty_id"))
    if spec is not None and not conn.execute("SELECT 1 FROM specialties WHERE id = ?",
                                             (spec,)).fetchone():
        spec = None
    active = 1 if request.form.get("active") else 0

    if len(name) < 2:
        errors.append("اسم الطبيب لازم يكون حرفين على الأقل.")
    if not title:
        errors.append("لازم تكتب اللقب (مثلًا: أخصائي باطنة).")
    if fee is None or fee < 0 or fee > 100000:
        errors.append("سعر الكشف لازم يكون رقم من 0 لـ100000.")
    if minutes is None or minutes < 5 or minutes > 180:
        errors.append("مدة الميعاد لازم تكون رقم من 5 لـ180 دقيقة.")
    if not TIME_RE.match(start) or (end != "24:00" and not TIME_RE.match(end)):
        errors.append("وقت البداية والنهاية لازم يكونوا بصيغة 00:00.")
    elif end != "24:00" and start == end:
        errors.append("وقت النهاية لازم يختلف عن البداية.")
    if not days:
        errors.append("اختار يوم واحد على الأقل.")
    if spec is None:
        errors.append("اختار التخصص.")
    return {
        "name_ar": name, "title_ar": title, "bio_ar": bio, "fee": fee,
        "minutes": minutes, "days": ",".join(str(d) for d in days),
        "start_time": start, "end_time": end, "specialty_id": spec, "active": active,
    }, errors
