"""Small helpers shared by the public booking pages and the desk.

Kept in one place so the two faces of the app agree on dates, phone numbers,
status wording and the CSRF token instead of each keeping a copy.
"""
import re
import secrets
import datetime as dt

from flask import abort, request, session

import db

WEEKDAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
WEEKDAYS_SHORT = ["اثنين", "ثلاثاء", "أربعاء", "خميس", "جمعة", "سبت", "أحد"]
MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
          "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

STATUS_AR = {
    "booked": "محجوز",
    "confirmed": "مؤكد",
    "attended": "حضر",
    "cancelled": "ملغي",
    "no_show": "لم يحضر",
}

# What the patient sees on their own ticket: the same states, in the second
# person of the booking flow rather than the desk's shorthand.
STATUS_PATIENT = {
    "booked": "محجوز — في انتظار تأكيد العيادة",
    "confirmed": "مؤكد",
    "attended": "حضر — شكرًا لزيارتك",
    "cancelled": "ملغي",
    "no_show": "لم يحضر",
}


def ar_date(d):
    return f"{WEEKDAYS[d.weekday()]}، {d.day} {MONTHS[d.month - 1]}"


def ar_date_short(d):
    return f"{WEEKDAYS_SHORT[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def parse_day(raw, default=None):
    try:
        return dt.date.fromisoformat(raw)
    except (TypeError, ValueError):
        return default or db.now_local().date()


def mask_phone(value):
    digits = re.sub(r"\D", "", value or "")
    if len(digits) <= 3:
        return digits
    return "•" * (len(digits) - 3) + digits[-3:]


def clean_phone(raw):
    """An Egyptian mobile as 01XXXXXXXXX, or None when it is not one."""
    digits = re.sub(r"[^0-9]", "", raw or "")
    if digits.startswith("20"):
        digits = "0" + digits[2:]
    return digits if re.fullmatch(r"01[0125][0-9]{8}", digits) else None


def phone_digits(raw):
    digits = re.sub(r"[^0-9]", "", raw or "")
    if digits.startswith("20"):
        digits = "0" + digits[2:]
    return digits


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(16)
    return session["csrf"]


def check_csrf():
    if request.form.get("csrf") != session.get("csrf"):
        abort(400, "الجلسة انتهت، جرّب تاني.")


def client_addr():
    """The visitor's own address, behind the host's front-end proxy.

    The connection address is the proxy's, so take the last hop the proxy
    itself appended; a client cannot forge that by sending its own header.
    """
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        hops = [h.strip() for h in fwd.split(",") if h.strip()]
        if hops:
            return hops[-1]
    return request.remote_addr or "unknown"
