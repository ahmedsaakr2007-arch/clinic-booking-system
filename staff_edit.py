"""Staff editing: services, prices, hours and doctors.

Registered from flask_app.py so app.py stays untouched. Everything here is
behind the existing staff session and the app's CSRF token, and every change
lands in the audit log.
"""
import re

from flask import abort, flash, redirect, render_template, request, session, url_for

import db

DAYS_AR = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _guard():
    if not session.get("staff"):
        return redirect(url_for("staff_login", next=request.path))
    return None


def _check_csrf():
    if request.form.get("csrf") != session.get("csrf"):
        abort(400)


def _int(value, low, high, default=None):
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if n < low or n > high:
        return default
    return n


def _clean(text, limit):
    return (text or "").strip()[:limit]


def _doctor_payload(conn):
    """Validate one doctor form. Returns (data, errors)."""
    errors = []
    name = _clean(request.form.get("name_ar"), 80)
    title = _clean(request.form.get("title_ar"), 80)
    bio = _clean(request.form.get("bio_ar"), 400)
    fee = _int(request.form.get("fee"), 0, 100000)
    minutes = _int(request.form.get("minutes"), 5, 180)
    start = _clean(request.form.get("start_time"), 5)
    end = _clean(request.form.get("end_time"), 5)
    days = []
    for raw in request.form.getlist("days"):
        if raw.isdigit() and 0 <= int(raw) <= 6 and int(raw) not in days:
            days.append(int(raw))
    days.sort()
    spec = _int(request.form.get("specialty_id"), 1, 10 ** 6)
    if spec is not None:
        if not conn.execute("SELECT 1 FROM specialties WHERE id = ?", (spec,)).fetchone():
            spec = None
    active = 1 if request.form.get("active") else 0

    if len(name) < 2:
        errors.append("اسم الطبيب لازم يكون حرفين على الأقل.")
    if not title:
        errors.append("لازم تكتب اللقب (مثلًا: أخصائي باطنة).")
    if fee is None:
        errors.append("سعر الكشف لازم يكون رقم من 0 لـ100000.")
    if minutes is None:
        errors.append("مدة الميعاد لازم تكون رقم من 5 لـ180 دقيقة.")
    if not TIME_RE.match(start) or not TIME_RE.match(end):
        errors.append("وقت البداية والنهاية لازم يكونوا بصيغة 00:00.")
    elif start >= end:
        errors.append("وقت النهاية لازم يكون بعد البداية.")
    if not days:
        errors.append("اختار يوم واحد على الأقل.")
    if spec is None:
        errors.append("اختار التخصص.")

    return {
        "name_ar": name, "title_ar": title, "bio_ar": bio, "fee": fee,
        "minutes": minutes, "days": ",".join(str(d) for d in days),
        "start_time": start, "end_time": end, "specialty_id": spec, "active": active,
    }, errors


def register(app):
    @app.get("/staff/edit")
    def staff_edit():
        guard = _guard()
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
        return render_template("staff_edit.html", specs=specs, doctors=doctors, days_ar=DAYS_AR)

    @app.post("/staff/edit/specialty/<int:spec_id>")
    def staff_edit_specialty(spec_id):
        guard = _guard()
        if guard:
            return guard
        _check_csrf()
        name = _clean(request.form.get("name_ar"), 80)
        blurb = _clean(request.form.get("blurb_ar"), 400)
        if len(name) < 2:
            flash("اسم الخدمة لازم يكون حرفين على الأقل.")
            return redirect(url_for("staff_edit"))
        conn = db.connect()
        try:
            row = conn.execute("SELECT * FROM specialties WHERE id = ?", (spec_id,)).fetchone()
            if not row:
                abort(404)
            conn.execute("UPDATE specialties SET name_ar = ?, blurb_ar = ? WHERE id = ?",
                         (name, blurb, spec_id))
            db.log(conn, session["staff"], "edit-specialty", f"specialty {spec_id}")
            conn.commit()
        finally:
            conn.close()
        flash("اتحفظت الخدمة.")
        return redirect(url_for("staff_edit"))

    @app.post("/staff/edit/doctor/<int:doctor_id>")
    def staff_edit_doctor(doctor_id):
        guard = _guard()
        if guard:
            return guard
        _check_csrf()
        conn = db.connect()
        try:
            row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
            if not row:
                abort(404)
            data, errors = _doctor_payload(conn)
            if errors:
                for e in errors:
                    flash(e)
                return redirect(url_for("staff_edit"))
            conn.execute(
                "UPDATE doctors SET specialty_id = ?, name_ar = ?, title_ar = ?, bio_ar = ?,"
                " fee = ?, minutes = ?, days = ?, start_time = ?, end_time = ?, active = ?"
                " WHERE id = ?",
                (data["specialty_id"], data["name_ar"], data["title_ar"], data["bio_ar"],
                 data["fee"], data["minutes"], data["days"], data["start_time"],
                 data["end_time"], data["active"], doctor_id))
            db.log(conn, session["staff"], "edit-doctor", f"doctor {doctor_id}")
            conn.commit()
        finally:
            conn.close()
        flash("اتحفظت بيانات الطبيب.")
        return redirect(url_for("staff_edit"))

    @app.post("/staff/edit/doctor/new")
    def staff_edit_doctor_new():
        guard = _guard()
        if guard:
            return guard
        _check_csrf()
        conn = db.connect()
        try:
            data, errors = _doctor_payload(conn)
            if errors:
                for e in errors:
                    flash(e)
                return redirect(url_for("staff_edit"))
            cur = conn.execute(
                "INSERT INTO doctors (specialty_id, name_ar, title_ar, bio_ar, fee, minutes,"
                " days, start_time, end_time, active) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (data["specialty_id"], data["name_ar"], data["title_ar"], data["bio_ar"],
                 data["fee"], data["minutes"], data["days"], data["start_time"],
                 data["end_time"], data["active"]))
            db.log(conn, session["staff"], "add-doctor", f"doctor {cur.lastrowid}")
            conn.commit()
        finally:
            conn.close()
        flash("اتضاف الطبيب.")
        return redirect(url_for("staff_edit"))
