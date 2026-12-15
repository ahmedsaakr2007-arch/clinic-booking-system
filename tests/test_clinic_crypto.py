"""The clinic's personal data, as stored and as shown.

These are the tests that fail if the protection is removed: a phone number or a
diagnosis written to the database as itself, a changed value shown as if it were
fine, or a staff password accepted from a plaintext comparison.

Every assertion that reads a page reads it through the app, on the day the
appointment is actually on. The staff board without a day shows today, so a test
that booked a slot three days out and read the board would pass or fail
depending on the hour it ran.
"""
import os
import re
import sqlite3
import sys
import tempfile

import pytest

os.environ.setdefault("CLINIC_SECRET", "test-secret-not-a-real-one")
os.environ.setdefault("CLINIC_STAFF_PASSWORD", "staff-test-pass")
os.environ.setdefault("CLINIC_KEYFILE", os.path.join(tempfile.mkdtemp(), "clinic.key"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as clinic
import crypto_std
import db
import migrate_encrypt


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "clinic.db"))
    clinic.app.config.update(TESTING=True)
    db.init(seed=True)
    return clinic.app.test_client()


def csrf_of(page):
    found = re.search(r'name="csrf" value="([^"]+)"', page.get_data(as_text=True))
    assert found, "no csrf token on the page"
    return found.group(1)


def free_slot():
    conn = db.connect()
    try:
        doctor = conn.execute("SELECT * FROM doctors ORDER BY id LIMIT 1").fetchone()
        for day in db.open_days(doctor):
            for slot in db.day_slots(conn, doctor, day):
                if slot["state"] == "free":
                    return doctor["id"], slot["start"].strftime("%Y-%m-%d %H:%M")
    finally:
        conn.close()
    raise AssertionError("no free slot in the next three weeks")


def book(client, name="منى عبد الله", phone="01012345678", note="متابعة ضغط"):
    doctor_id, slot = free_slot()
    token = csrf_of(client.get("/book/doctor/%d" % doctor_id))
    response = client.post("/book/doctor/%d" % doctor_id,
                           data={"csrf": token, "slot": slot, "name": name,
                                 "phone": phone, "note": note},
                           follow_redirects=False)
    return response, slot


def code_of(response):
    return response.headers["Location"].split("/t/")[-1].split("?")[0]


def day_of(code):
    conn = db.connect()
    try:
        return conn.execute("SELECT slot_start FROM appointments WHERE code=?", (code,)).fetchone()[0][:10]
    finally:
        conn.close()


def login_staff(client):
    token = csrf_of(client.get("/staff/login"))
    return client.post("/staff/login", data={"csrf": token, "username": "staff",
                                            "password": "staff-test-pass"})


def board(client, day):
    assert login_staff(client).status_code == 302
    return client.get("/staff?day=" + day).get_data(as_text=True)


def raw_db(path):
    return open(path, "rb").read()


def test_booking_never_writes_the_patient_as_text(client):
    response, _ = book(client)
    assert response.status_code == 302
    raw = raw_db(db.DB_PATH)
    assert b"01012345678" not in raw
    assert "منى عبد الله".encode("utf-8") not in raw
    assert "متابعة ضغط".encode("utf-8") not in raw
    row = db.connect().execute("SELECT * FROM appointments").fetchone()
    assert row["patient_name"] == "" and row["patient_phone"] == ""
    assert row["patient_name_enc"].startswith(crypto_std.ENVELOPE)


def test_the_patient_reads_their_own_booking_back(client):
    response, _ = book(client)
    page = client.get(response.headers["Location"])
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert "678" in text and "01012345678" not in text


def test_the_staff_board_shows_the_sealed_booking(client):
    # The clinic has to see the name and the number to call the patient, so both
    # are decrypted for the staff page. What must never appear is the sealed form.
    response, slot = book(client, name="هدى سالم")
    text = board(client, slot[:10])
    assert "هدى سالم" in text and "01012345678" in text
    assert crypto_std.ENVELOPE not in text


def test_a_changed_value_is_not_shown_as_the_patient(client):
    response, slot = book(client, name="سارة فؤاد")
    conn = db.connect()
    row = conn.execute("SELECT id, patient_name_enc FROM appointments").fetchone()
    head, body = row["patient_name_enc"].rsplit(":", 1)
    broken = bytearray(crypto_std._b64d(body))
    broken[-1] ^= 0x01
    conn.execute("UPDATE appointments SET patient_name_enc=? WHERE id=?",
                 (head + ":" + crypto_std._b64e(bytes(broken)), row["id"]))
    conn.commit()
    conn.close()
    text = board(client, slot[:10])
    assert "سارة فؤاد" not in text
    assert "[unreadable]" in text


def test_staff_login_compares_through_the_hash(client):
    token = csrf_of(client.get("/staff/login"))
    wrong = client.post("/staff/login", data={"csrf": token, "username": "staff", "password": "nope"})
    assert wrong.status_code == 200 and "غلط" in wrong.get_data(as_text=True)
    assert login_staff(client).status_code == 302
    assert client.get("/staff").status_code == 200


def test_staff_password_is_not_kept_as_plaintext():
    assert clinic.STAFF_PASSWORD_HASH.startswith("$argon2id$")
    assert not hasattr(clinic, "STAFF_PASSWORD")


def test_a_visit_is_sealed_and_reads_back(client):
    response, _ = book(client)
    appt = db.connect().execute("SELECT id FROM appointments WHERE code=?",
                                (code_of(response),)).fetchone()
    assert login_staff(client).status_code == 302
    token = csrf_of(client.get("/staff/visit/%d" % appt["id"]))
    posted = client.post("/staff/visit/%d" % appt["id"],
                         data={"csrf": token, "diagnosis": "ارتفاع ضغط متابعة",
                               "plan": "دواء صباحًا ومراجعة بعد أسبوعين"})
    assert posted.status_code == 302
    raw = raw_db(db.DB_PATH)
    assert "ارتفاع ضغط".encode("utf-8") not in raw
    page = client.get("/staff/visit/%d" % appt["id"]).get_data(as_text=True)
    assert "ارتفاع ضغط متابعة" in page and "مراجعة بعد أسبوعين" in page


def test_rows_from_before_encryption_still_read(client):
    doctor_id, slot = free_slot()
    conn = db.connect()
    conn.execute(
        "INSERT INTO appointments(doctor_id, slot_start, patient_name, patient_phone, note, status,"
        " code, created_at, updated_at) VALUES (?,?,?,?,?,'booked','OLD111','2026-12-15 10:00:00',"
        " '2026-12-15 10:00:00')", (doctor_id, slot, "اسم قديم", "01098765432", "ملاحظة قديمة"))
    conn.commit()
    conn.close()
    page = client.get("/t/OLD111").get_data(as_text=True)
    assert "432" in page


def test_migration_seals_what_is_there_and_the_app_reads_it_back(client):
    doctor_id, slot = free_slot()
    conn = db.connect()
    conn.execute(
        "INSERT INTO appointments(doctor_id, slot_start, patient_name, patient_phone, note, status,"
        " code, created_at, updated_at) VALUES (?,?,?,?,?,'attended','MIG111','2026-12-15 10:00:00',"
        " '2026-12-15 10:00:00')", (doctor_id, slot, "حالة قديمة", "01011112222", "ملاحظة قديمة"))
    appt_id = conn.execute("SELECT id FROM appointments WHERE code='MIG111'").fetchone()["id"]
    conn.execute("INSERT INTO visits(appointment_id, diagnosis, plan, created_at) VALUES (?,?,?,'x')",
                 (appt_id, "تشخيص قديم", "خطة قديمة"))
    conn.commit()
    conn.close()

    assert migrate_encrypt.migrate(db.DB_PATH, dry_run=True) == 0
    assert b"01011112222" in raw_db(db.DB_PATH)

    assert migrate_encrypt.migrate(db.DB_PATH) == 0
    raw = raw_db(db.DB_PATH)
    assert b"01011112222" not in raw and "تشخيص قديم".encode("utf-8") not in raw

    # Read back through the app itself, on the day the row is on: the ticket,
    # the staff board and the visit page.
    ticket = client.get("/t/MIG111").get_data(as_text=True)
    assert "222" in ticket and "01011112222" not in ticket
    staff_view = board(client, slot[:10])
    assert "حالة قديمة" in staff_view and "01011112222" in staff_view
    visit = client.get("/staff/visit/%d" % appt_id).get_data(as_text=True)
    assert "تشخيص قديم" in visit and "خطة قديمة" in visit
    assert migrate_encrypt.verify(db.DB_PATH) == 0


def test_migration_and_app_use_the_same_key(client):
    assert migrate_encrypt.secure.KEYRING.kid == clinic.secure.KEYRING.kid
    assert migrate_encrypt.secure.KEY_SOURCE == clinic.secure.KEY_SOURCE


def test_verify_reports_a_row_sealed_with_another_key(client):
    response, _ = book(client)
    conn = db.connect()
    row = conn.execute("SELECT id FROM appointments").fetchone()
    foreign = crypto_std.Keyring([crypto_std.decode_key(crypto_std.new_key())])
    conn.execute("UPDATE appointments SET patient_name_enc=? WHERE id=?",
                 (foreign.encrypt("اسم بمفتاح تاني", aad=clinic.secure.aad("appointments", row["id"],
                                                                        "patient_name")), row["id"]))
    conn.commit()
    conn.close()
    assert migrate_encrypt.verify(db.DB_PATH) == 1
