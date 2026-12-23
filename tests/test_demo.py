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


def test_the_public_page_offers_the_demo(client):
    page = client.get("/").get_data(as_text=True)
    assert "جرّب النظام من غير تسجيل" in page
    assert "/demo/start" in page


def test_one_click_walks_into_the_staff_board(client):
    response = start_demo(client)
    assert response.status_code == 302
    assert "/staff" in response.headers["Location"]
    page = client.get("/staff").get_data(as_text=True)
    assert "إنهاء الجلسة" in page
    assert "demo-bar" not in page
    assert "تجريبي" in page


def test_the_first_screen_is_full_not_empty(client):
    """The demo opens on the day with the most appointments, so a buyer sees
    a working board instead of an empty state."""
    response = start_demo(client)
    page = client.get(response.headers["Location"]).get_data(as_text=True)
    assert "مفيش مواعيد" not in page
    assert page.count("(تجريبي)") >= 5


def test_nothing_a_visitor_does_reaches_the_live_database(client, tmp_path):
    before = live_appointments(tmp_path)
    start_demo(client)
    board = client.get("/staff").get_data(as_text=True)
    appointment_id = int(re.search(r'/staff/appt/(\d+)/confirm', board).group(1))
    token = csrf_of(client.get("/staff"))
    response = client.post("/staff/appt/%d/confirm" % appointment_id, data={"csrf": token})
    assert response.status_code == 302
    assert live_appointments(tmp_path) == before


def test_two_visitors_get_two_copies(client, tmp_path):
    other = clinic.app.test_client()
    start_demo(client)
    start_demo(other)
    board = client.get("/staff").get_data(as_text=True)
    appointment_id = int(re.search(r'/staff/appt/(\d+)/confirm', board).group(1))
    token = csrf_of(client.get("/staff"))
    client.post("/staff/appt/%d/confirm" % appointment_id, data={"csrf": token})
    theirs = other.get("/staff").get_data(as_text=True)
    assert "مؤكد" in theirs
    assert "تجريبي" in theirs
    assert live_appointments(tmp_path) == 0


def test_closing_the_demo_deletes_the_copy(client):
    start_demo(client)
    token = client.get("/staff")
    assert token.status_code == 200
    made = list(os.listdir(demo.DIR))
    assert len(made) == 1
    csrf = csrf_of(client.get("/staff"))
    client.post("/demo/exit", data={"csrf": csrf})
    assert list(os.listdir(demo.DIR)) == []
    assert demo.count() == 0
    assert client.get("/staff").status_code == 302


def test_an_expired_copy_is_not_replaced_by_the_live_one(client, tmp_path, monkeypatch):
    start_demo(client)
    monkeypatch.setattr(demo, "LIFETIME", -1)
    response = client.get("/staff")
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/")
    assert client.get("/staff").status_code == 302
    assert live_appointments(tmp_path) == 0


def test_the_door_has_a_ceiling(client, monkeypatch):
    monkeypatch.setattr(demo, "MAX_STARTS", 2)
    demo._starts.clear()
    assert start_demo(client).status_code == 302
    assert start_demo(client).status_code == 302
    assert start_demo(client).status_code == 429


def test_the_number_of_live_copies_is_capped(client, monkeypatch):
    monkeypatch.setattr(demo, "MAX_LIVE", 1)
    assert start_demo(client).status_code == 302
    other = clinic.app.test_client()
    assert start_demo(other).status_code == 429


def test_the_staff_login_still_needs_its_password(client):
    page = client.get("/staff/login")
    assert page.status_code == 200
    assert "جرّب لوحة العيادة من غير تسجيل" in page.get_data(as_text=True)
    assert client.get("/staff").status_code == 302
