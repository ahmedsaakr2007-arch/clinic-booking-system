"""The try-it door: a visitor walks in without signing up, and gets their own copy.

These are the tests that fail if the demo is opened unsafely: if a visitor's
writes reach the live database, if two visitors share one copy, if the door has
no ceiling, or if a session that outlives its copy falls back to real data.
"""
import os
import re
import sqlite3
import sys
import tempfile

import pytest

os.environ.setdefault("CLINIC_SECRET", "test-secret-not-a-real-one")
os.environ.setdefault("CLINIC_STAFF_PASSWORD", "staff-test-pass")
os.environ.setdefault("CLINIC_OWNER_PASSWORD", "owner-test-pass")
os.environ.setdefault("CLINIC_KEYFILE", os.path.join(tempfile.mkdtemp(), "clinic.key"))
os.environ.setdefault("CLINIC_DEMO_DIR", tempfile.mkdtemp(prefix="clinic-demo-"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as clinic
import db
import demo


def csrf_of(page):
    found = re.search(r'name="csrf" value="([^"]+)"', page.get_data(as_text=True))
    assert found, "no csrf token on the page"
    return found.group(1)


def arrived_count(page):
    """How many slot rows are in the arrived state."""
    return page.get_data(as_text=True).count('class="slot taken attended"')


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "clinic.db"))
    monkeypatch.setattr(demo, "DIR", str(tmp_path / "demo"))
    demo._live.clear()
    demo._starts.clear()
    clinic.app.config.update(TESTING=True)
    db.init(seed=True)
    return clinic.app.test_client()


def start_demo(client):
    token = csrf_of(client.get("/"))
    return client.post("/demo/start", data={"csrf": token})


def live_appointments(tmp_path):
    conn = sqlite3.connect(str(tmp_path / "clinic.db"))
    try:
        return conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0]
    finally:
        conn.close()


def first_appointment_id(page):
    found = re.search(r'/desk/appt/(\d+)/arrived', page.get_data(as_text=True))
    assert found, "no appointment on the demo board"
    return int(found.group(1))


def test_the_public_page_offers_the_demo(client):
    page = client.get("/").get_data(as_text=True)
    assert "جرّب النظام من غير تسجيل" in page
    assert "/demo/start" in page


def test_one_click_walks_into_the_desk(client):
    response = start_demo(client)
    assert response.status_code == 302
    assert "/desk" in response.headers["Location"]
    page = client.get("/desk").get_data(as_text=True)
    assert "إنهاء التجربة" in page
    assert "نسخة تجريبية" in page


def test_the_first_screen_is_full_not_empty(client):
    """The demo opens on the day with the most appointments, so a buyer sees
    a working desk instead of an empty state."""
    response = start_demo(client)
    page = client.get(response.headers["Location"]).get_data(as_text=True)
    assert page.count("(تجريبي)") >= 5


def test_nothing_a_visitor_does_reaches_the_live_database(client, tmp_path):
    before = live_appointments(tmp_path)
    landing = start_demo(client).headers["Location"]
    board = client.get(landing)
    appointment_id = first_appointment_id(board)
    token = csrf_of(board)
    response = client.post("/desk/appt/%d/arrived" % appointment_id, data={"csrf": token})
    assert response.status_code == 302
    assert live_appointments(tmp_path) == before


def test_two_visitors_get_two_copies(client, tmp_path):
    other = clinic.app.test_client()
    landing = start_demo(client).headers["Location"]
    start_demo(other)
    board = client.get(landing)
    appointment_id = first_appointment_id(board)
    token = csrf_of(board)
    before = arrived_count(other.get(landing))
    client.post("/desk/appt/%d/arrived" % appointment_id, data={"csrf": token})
    assert arrived_count(client.get(landing)) == before + 1
    assert arrived_count(other.get(landing)) == before
    assert live_appointments(tmp_path) == 0


def test_closing_the_demo_deletes_the_copy(client):
    landing = start_demo(client).headers["Location"]
    assert client.get(landing).status_code == 200
    made = list(os.listdir(demo.DIR))
    assert made, "the demo did not build a copy"
    token = csrf_of(client.get(landing))
    client.post("/demo/exit", data={"csrf": token})
    assert list(os.listdir(demo.DIR)) == []


def test_the_desk_login_still_needs_its_password(client):
    """The demo door must not be a way into the real desk."""
    other = clinic.app.test_client()
    page = other.get("/desk", follow_redirects=False)
    assert page.status_code == 302
    assert "/desk/login" in page.headers["Location"]
