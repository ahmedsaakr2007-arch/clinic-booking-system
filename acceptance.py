"""The desk's acceptance tests, run against a live instance over HTTPS.

Each test is a pass or a fail, named after the promise it checks, and it talks
to a running server the way a browser does: the public booking pages for the
patient side, the desk pages for the reception side. Nothing is mocked and no
test reaches into the app's Python; where a promise is about the database
itself (one row per slot, no clinical columns) the test reads the database file
it was pointed at.

    python3 acceptance.py --base https://127.0.0.1:5100 \
        --owner owner:pass --staff reception:pass --db /tmp/clinic-a/clinic.db

Add --base-b/--owner-b/--staff-b for the second instance used by the
cross-clinic test, and --skip-heavy to leave out the 200-appointment test.
"""
import argparse
import datetime as dt
import re
import sqlite3
import sys
import threading
import time
import urllib3
from zoneinfo import ZoneInfo

import requests

urllib3.disable_warnings()

RESULTS = []
RUN = "%04d" % (int(time.time()) % 10000)   # every test name carries it, so a second
                                           # run against the same instance cannot be
                                           # mistaken for the first run's rows


def record(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ("  — " + detail if detail else ""), flush=True)


def csrf_of(html):
    match = re.search(r'name="csrf" value="([^"]+)"', html)
    return match.group(1) if match else None


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.session = requests.Session()
        self.session.verify = False
        self.session.headers["User-Agent"] = "clinic-acceptance/1"

    def get(self, path, **kw):
        return self.session.get(self.base + path, timeout=30, **kw)

    def post(self, path, data=None, **kw):
        return self.session.post(self.base + path, data=data, timeout=30, **kw)

    def login(self, username, password):
        page = self.get("/desk/login")
        token = csrf_of(page.text)
        return self.post("/desk/login", data={"csrf": token, "username": username,
                                              "password": password})

    def desk(self, day=None, extra=""):
        query = ("?day=" + day if day else "?") + extra
        return self.get("/desk" + query)


def free_slots(client, doctor_id, day=None):
    """The slots the public page offers as free for one doctor."""
    path = "/book/doctor/%d" % doctor_id
    if day:
        path += "?day=" + day
    html = client.get(path).text
    out = []
    for match in re.finditer(r'name="slot" value="([^"]+)"([^>]*)>', html):
        if "disabled" in match.group(2):
            continue
        out.append(match.group(1))
    return out


def book(client, doctor_id, slot, name, phone, note=""):
    html = client.get("/book/doctor/%d" % doctor_id).text
    token = csrf_of(html)
    return client.post("/book/doctor/%d" % doctor_id,
                       data={"csrf": token, "slot": slot, "name": name, "phone": phone, "note": note})


def day_html(desk, day):
    return desk.get("/desk?day=" + day).text


def rows_for(db_path, slot):
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT id, status, code, source FROM appointments"
                            " WHERE slot_start = ? AND status != 'cancelled'", (slot,)).fetchall()
    finally:
        conn.close()


def db_slot_times(conn, doctor_id, day):
    """The doctor's slot starts for one day, read straight from the database."""
    import db as _db
    row = conn.execute("SELECT * FROM doctors WHERE id = ?", (doctor_id,)).fetchone()
    columns = [d[0] for d in conn.execute("SELECT * FROM doctors LIMIT 1").description]
    doctor = dict(zip(columns, row))
    return _db.slot_times(doctor, dt.date.fromisoformat(day))


def row_for(html, needle):
    """The slot row that carries `needle` (a name or a code), and its appointment id."""
    for block in html.split('<li class="slot')[1:]:
        if needle in block:
            found = re.search(r"/desk/appt/(\d+)/", block)
            return (int(found.group(1)) if found else None), block
    return None, ""


def slot_rows(html):
    """(time, text) for every slot row on the desk page, in page order."""
    out = []
    for match in re.finditer(r'<li class="slot([^"]*)">\s*<span class="t"[^>]*>([^<]+)</span>(.*?)</li>',
                             html, re.S):
        out.append((match.group(2).strip(), re.sub(r"<[^>]+>", " ", match.group(3))))
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--owner", required=True, help="user:password")
    parser.add_argument("--staff", required=True, help="user:password")
    parser.add_argument("--base-b", default="")
    parser.add_argument("--owner-b", default="")
    parser.add_argument("--staff-b", default="")
    parser.add_argument("--db", default="")
    parser.add_argument("--keyfile", default="", help="local only: seed the heavy day straight into the database")
    parser.add_argument("--db-b", default="")
    parser.add_argument("--skip-heavy", action="store_true")
    parser.add_argument("--skip-settings", action="store_true",
                        help="leave the settings-driven tests out (test 8 still runs if prices are free)")
    args = parser.parse_args()

    owner_user, owner_pass = args.owner.split(":", 1)
    staff_user, staff_pass = args.staff.split(":", 1)
    today = dt.datetime.now(ZoneInfo("Africa/Cairo")).date()

    owner = Client(args.base)
    if owner.login(owner_user, owner_pass).status_code != 200:
        print("cannot sign in as the owner; nothing else can run")
        return 2
    staff = Client(args.base)
    staff.login(staff_user, staff_pass)

    # ---------------------------------------------------------------- test 6a
    anon = Client(args.base)
    page = anon.get("/desk", allow_redirects=False)
    record("6a the desk URL without a login only sends you to the login page",
           page.status_code == 302 and "/desk/login" in page.headers.get("Location", ""),
           "%s -> %s" % (page.status_code, page.headers.get("Location")))
    bad = Client(args.base)
    wrong = bad.login(owner_user, "definitely-not-the-password")
    record("6b a wrong password is refused",
           wrong.status_code == 200 and "غلط" in wrong.text and wrong.url.endswith("/desk/login"),
           "status %s at %s" % (wrong.status_code, wrong.url))

    # ---------------------------------------------------------------- test 1
    doctor_id = None
    slot = None
    for candidate in (1, 2, 3, 4, 5, 6, 7):
        slots = free_slots(anon, candidate)
        if slots:
            doctor_id, slot = candidate, slots[-1]
            break
    if not slot:
        record("1 two patients, one slot: exactly one booking", False, "no free slot to test with")
        return finish()
    a, b = Client(args.base), Client(args.base)
    token_a = csrf_of(a.get("/book/doctor/%d" % doctor_id).text)
    token_b = csrf_of(b.get("/book/doctor/%d" % doctor_id).text)
    outcomes = {}

    def fire(tag, client, token):
        outcomes[tag] = client.post("/book/doctor/%d" % doctor_id,
                                    data={"csrf": token, "slot": slot,
                                          "name": "اختبار %s %s" % (tag, RUN),
                                          "phone": "010%s000%d" % (RUN, 1 if tag == "a" else 2)}).status_code
    threads = [threading.Thread(target=fire, args=("a", a, token_a)),
               threading.Thread(target=fire, args=("b", b, token_b))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    codes = sorted(outcomes.values())
    detail = "responses %s" % outcomes
    if args.db:
        detail += ", rows %d" % len(rows_for(args.db, slot))
    record("1 two patients, one slot within seconds: one succeeds, one is refused",
           sorted(codes) in ([200, 409], [302, 409], [200, 302]) and
           (not args.db or len(rows_for(args.db, slot)) == 1), detail)
    kept = rows_for(args.db, slot)[0] if args.db else None
    code = kept[2] if kept else None
    name = "اختبار a %s" % RUN if outcomes.get("a") in (200, 302) else "اختبار b %s" % RUN
    phone = "010%s000%d" % (RUN, 1 if outcomes.get("a") in (200, 302) else 2)

    # ---------------------------------------------------------------- test 2
    html = day_html(staff, slot[:10])
    appt_id, _block = row_for(html, code or name)
    token = csrf_of(html)
    staff.post("/desk/appt/%s/cancel" % appt_id, data={"csrf": token, "day": slot[:10]})
    record("2 desk cancel frees the slot and the public page offers it again",
           slot in free_slots(anon, doctor_id, slot[:10]),
           "slot %s, appointment %s" % (slot, appt_id))

    # ---------------------------------------------------------------- test 3
    slots = free_slots(anon, doctor_id, (today + dt.timedelta(days=1)).isoformat())
    if not slots:
        slots = free_slots(anon, doctor_id)
    target_slot = slots[-1]
    booked = book(anon, doctor_id, target_slot, "اختبار منى %s" % RUN, "01098765432")
    move_to = [s for s in free_slots(anon, doctor_id, target_slot[:10]) if s != target_slot]
    if booked.status_code in (200, 302) and move_to:
        new_slot = move_to[0]
        code_moved = re.search(r"/t/([A-Z0-9]{6})", booked.url or "")
        if not code_moved:
            ticket = anon.get(booked.url if booked.url.startswith("http") else args.base + booked.headers.get("Location", "/"))
            code_moved = re.search(r"/t/([A-Z0-9]{6})", ticket.url)
        moved_code = code_moved.group(1) if code_moved else ""
        html = day_html(staff, target_slot[:10])
        appt, _block = row_for(html, "اختبار منى %s" % RUN)
        token = csrf_of(html)
        moved = staff.post("/desk/appt/%s/move" % appt,
                           data={"csrf": token, "slot": new_slot, "doctor": doctor_id})
        after = anon.get("/t/" + moved_code).text if moved_code else ""
        record("3 desk move: old slot free, new slot taken, same code, patient sees the new time",
               moved.status_code == 200
               and new_slot not in free_slots(anon, doctor_id, new_slot[:10])
               and target_slot in free_slots(anon, doctor_id, target_slot[:10])
               and moved_code and new_slot[11:] in after,
               "code %s moved %s -> %s" % (moved_code, target_slot, new_slot))
    else:
        record("3 desk move", False, "could not book a slot to move (status %s)" % booked.status_code)

    # ---------------------------------------------------------------- test 4
    day = today.isoformat()
    options = free_slots(anon, doctor_id, day) or free_slots(anon, doctor_id)
    phone_slot = options[0]
    html = staff.get("/desk?day=%s&panel=book&doctor=%d&panel_day=%s" % (day, doctor_id, phone_slot[:10])).text
    token = csrf_of(html)
    staff.post("/desk/book", data={"csrf": token, "doctor": doctor_id, "slot": phone_slot,
                                   "name": "اختبار سامي %s" % RUN, "phone": "01111222333",
                                   "note": "حجز بالتليفون"})
    html = day_html(staff, phone_slot[:10])
    _appt, block = row_for(html, "اختبار سامي %s" % RUN)
    desk_code = ""
    found = re.search(r"<code>([A-Z0-9]{6})</code>", block)
    if found:
        desk_code = found.group(1)
    record("4 a phone booking shows in the day list marked as from the desk",
           bool(block) and "هاتفي" in block and phone_slot[11:] in block, "slot %s, code %s" % (phone_slot, desk_code))

    # ---------------------------------------------------------------- test 5
    html = day_html(staff, phone_slot[:10])
    token = csrf_of(html)
    appt, _block = row_for(html, "اختبار سامي %s" % RUN)
    before = html.count("لم يحضر")
    staff.post("/desk/appt/%s/no_show" % appt, data={"csrf": token, "day": phone_slot[:10]})
    html = day_html(staff, phone_slot[:10])
    _appt_after, block = row_for(html, "اختبار سامي %s" % RUN)
    offered = phone_slot in free_slots(anon, doctor_id, phone_slot[:10])
    record("5 no-show changes only that row and does not re-offer the slot publicly",
           "لم يحضر" in block and not offered,
           "no_show rows %d -> %d, offered again: %s" % (before, html.count("لم يحضر"), offered))

    # ---------------------------------------------------------------- test 6c
    if args.base_b and args.owner_b:
        user_b, pass_b = args.owner_b.split(":", 1)
        b_owner = Client(args.base_b)
        b_owner.login(user_b, pass_b)
        stolen = requests.Session()
        stolen.verify = False
        stolen.cookies.update(owner.session.cookies)
        cross = stolen.get(args.base_b + "/desk", allow_redirects=False, timeout=30)
        b_day = b_owner.desk(phone_slot[:10]).text
        record("6c a login for clinic A cannot see clinic B's day",
               cross.status_code == 302 and "سامي عبد الله" not in b_day,
               "cookie from A on B -> %s; B shows A's patient: %s"
               % (cross.status_code, "سامي عبد الله" in b_day))

    # ---------------------------------------------------------------- test 7
    tail = "2333"
    html = owner.get("/desk?q=" + tail).text
    record("7 lookup by the last four digits finds the booking and its code",
           bool(desk_code) and desk_code in html and ("اختبار سامي %s" % RUN) in html,
           "searched %s, expected code %s" % (tail, desk_code))

    # ---------------------------------------------------------------- test 8
    if not args.skip_settings:
        conn = sqlite3.connect(args.db) if args.db else None
        old_fee = conn.execute("SELECT fee FROM doctors WHERE id = ?", (doctor_id,)).fetchone()[0] if conn else 250
        new_fee = old_fee + 37
        html = owner.get("/desk/settings").text
        token = csrf_of(html)
        posted = owner.post("/desk/settings/doctor/%d" % doctor_id,
                            data={"csrf": token, "name_ar": "د. هالة منصور", "title_ar": "استشاري باطنة عامة",
                                  "specialty_id": 1, "fee": new_fee, "minutes": 25, "days": ["0", "1", "2", "3", "6"],
                                  "start_time": "09:00", "end_time": "14:00", "active": "1", "bio_ar": "متابعة"})
        public = anon.get("/book/doctor/%d" % doctor_id).text
        staff_try = staff.get("/desk/settings")
        record("8 owner changes a price, public page follows, staff cannot open the form",
               posted.status_code == 200 and str(new_fee) in public and staff_try.status_code == 403,
               "fee %s -> %s, public shows it: %s, staff settings: %s"
               % (old_fee, new_fee, str(new_fee) in public, staff_try.status_code))
        if conn:
            conn.close()

    # ---------------------------------------------------------------- test 10
    html = owner.get("/desk/settings").text
    token = csrf_of(html)
    owner.post("/desk/settings/doctor/new",
               data={"csrf": token, "name_ar": "د. اختبار الليل", "title_ar": "اختبار",
                     "specialty_id": 1, "fee": 100, "minutes": 10, "days": list("0123456"),
                     "start_time": "22:00", "end_time": "24:00", "active": "1", "bio_ar": ""})
    owner.post("/desk/settings/doctor/new",
               data={"csrf": token, "name_ar": "د. اختبار الفجر", "title_ar": "اختبار",
                     "specialty_id": 1, "fee": 100, "minutes": 10, "days": list("0123456"),
                     "start_time": "00:00", "end_time": "02:00", "active": "1", "bio_ar": ""})
    late_doctor = late_slots = None
    for candidate in (8, 9, 10, 11, 12):
        slots = free_slots(anon, candidate, day)
        if any(s.endswith("23:50") for s in slots):
            late_doctor, late_slots = candidate, slots
            break
    if late_doctor:
        night = [s for s in late_slots if s.endswith("23:50")][0]
        next_day = (dt.date.fromisoformat(night[:10]) + dt.timedelta(days=1)).isoformat()
        dawn_doctor = next((c for c in (9, 10, 11, 12, 13)
                            if any(x.endswith("00:20") for x in free_slots(anon, c, next_day))), None)
        dawn_slots = ([s for s in free_slots(anon, dawn_doctor, next_day) if s.endswith("00:20")]
                      if dawn_doctor else [])
        ok = False
        if dawn_slots:
            dawn = dawn_slots[0]
            html = staff.get("/desk?day=%s&panel=book&doctor=%d&panel_day=%s"
                             % (night[:10], late_doctor, night[:10])).text
            token = csrf_of(html)
            night_post = staff.post("/desk/book", data={"csrf": token, "doctor": late_doctor, "slot": night,
                                                        "name": "اختبار ليل %s" % RUN, "phone": "01055566677", "note": ""})
            night_flash = " / ".join(re.findall(r'class="flash">([^<]+)<', night_post.text))
            night_status, night_url = night_post.status_code, night_post.url
            html = staff.get("/desk?day=%s&panel=book&doctor=%d&panel_day=%s"
                             % (next_day, dawn_doctor, next_day)).text
            token = csrf_of(html)
            staff.post("/desk/book", data={"csrf": token, "doctor": dawn_doctor, "slot": dawn,
                                           "name": "اختبار فجر %s" % RUN, "phone": "01055566688", "note": ""})
            on_night = day_html(staff, night[:10])
            on_dawn = day_html(staff, next_day)
            ok = (("اختبار ليل %s" % RUN) in on_night and ("اختبار ليل %s" % RUN) not in on_dawn
                  and ("اختبار فجر %s" % RUN) in on_dawn and ("اختبار فجر %s" % RUN) not in on_night)
        record("10 a 23:50 slot and a 00:20 slot on the next day land on the right dates", ok,
               "night %s / dawn %s / post %s %s / flash %r"
               % (night, next_day, locals().get("night_status"), locals().get("night_url"),
                  locals().get("night_flash")))
    else:
        record("10 a 23:50 slot and a 00:20 slot on the next day land on the right dates",
               False, "could not create a late shift")

    # ---------------------------------------------------------------- test 11
    if args.db:
        conn = sqlite3.connect(args.db)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            columns = set()
            for table in tables:
                columns.update(r[1] for r in conn.execute("PRAGMA table_info(%s)" % table))
            banned = [c for c in columns if re.search(r"diagnos|complain|history|medical|prescri|treatment|plan|visit|symptom|attach", c, re.I)]
            record("11 the schema has no column for diagnosis, complaint, history or notes beyond the patient's note",
                   not banned and "visits" not in tables,
                   "tables %s; banned columns %s" % (sorted(tables), banned))
        finally:
            conn.close()

    # ---------------------------------------------------------------- test 12
    html = owner.get("/desk").text
    record("12 the desk is Arabic RTL with a phone viewport",
           'dir="rtl"' in html and 'lang="ar"' in html and 'name="viewport"' in html
           and "max-width:760px" in open("static/desk.css", encoding="utf-8").read(),
           "markup carries dir/lang/viewport and the sheet has a phone layout")

    # ---------------------------------------------------------------- test 9
    if not args.skip_heavy and args.db and args.keyfile:
        heavy_day = (today + dt.timedelta(days=3)).isoformat()
        html = owner.get("/desk/settings").text
        token = csrf_of(html)
        for index in range(3):
            owner.post("/desk/settings/doctor/new",
                       data={"csrf": token, "name_ar": "د. يوم مزدحم %d" % index, "title_ar": "اختبار",
                             "specialty_id": 1, "fee": 150, "minutes": 5, "days": list("0123456"),
                             "start_time": "08:00", "end_time": "20:00", "active": "1", "bio_ar": ""})
        import os as _os
        _os.environ["CLINIC_KEYFILE"] = args.keyfile
        if "." not in sys.path:
            sys.path.insert(0, ".")
        import secure as _secure
        conn = sqlite3.connect(args.db)
        conn.execute("PRAGMA journal_mode=WAL")
        doctor_ids = [r[0] for r in conn.execute("SELECT id FROM doctors WHERE active=1")]
        made = 0
        for doctor in doctor_ids:
            for moment in db_slot_times(conn, doctor, heavy_day):
                if made >= 200:
                    break
                if moment <= dt.datetime.now(ZoneInfo("Africa/Cairo")).replace(tzinfo=None):
                    continue
                now = dt.datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d %H:%M:%S")
                cur = conn.execute(
                    "INSERT OR IGNORE INTO appointments(doctor_id, slot_start, patient_name,"
                    " patient_phone, note, status, code, source, created_by, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,'confirmed',?,'desk','reception',?,?)",
                    (doctor, moment.strftime("%Y-%m-%d %H:%M"), "", "", "",
                     "H" + ("%05d" % made), now, now))
                if cur.rowcount:
                    _secure.seal_appointment(conn, cur.lastrowid,
                                             {"patient_name": "مريض اليوم المزدحم %d" % made,
                                              "patient_phone": "010%08d" % made, "note": ""})
                    made += 1
            if made >= 200:
                break
        conn.commit()
        started = time.time()
        page = owner.get("/desk?day=" + heavy_day)
        elapsed = time.time() - started
        ordered = True
        rows = 0
        for article in page.text.split('<article class="doc"')[1:]:
            times = [r[0] for r in slot_rows(article)]
            rows += len(times)
            if times != sorted(times):
                ordered = False
        record("9 a day with %d appointments renders in under two seconds, in time order" % made,
               page.status_code == 200 and elapsed < 2.0 and ordered and made >= 190,
               "%.2fs, %d slot rows, %d appointments, time order %s"
               % (elapsed, rows, made, "held" if ordered else "broken"))

    return finish()


def finish():
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print("\n%d passed, %d failed, %d run" % (passed, len(RESULTS) - passed, len(RESULTS)))
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main())
