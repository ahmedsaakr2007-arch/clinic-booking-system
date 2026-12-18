"""The headers a page has to carry, checked on the response rather than the template.

A CSP in a meta tag cannot enforce frame-ancestors, so a booking page that
accepts form posts was framable even though the template said otherwise. These
tests fail if the header goes away again.
"""
import os
import sys
import tempfile

import pytest

os.environ.setdefault("CLINIC_SECRET", "test-secret-not-a-real-one")
os.environ.setdefault("CLINIC_STAFF_PASSWORD", "staff-test-pass")
os.environ.setdefault("CLINIC_KEYFILE", os.path.join(tempfile.mkdtemp(), "clinic.key"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as clinic
import db


@pytest.fixture()
def client():
    clinic.app.config.update(TESTING=True)
    return clinic.app.test_client()


def test_pages_carry_the_headers(client):
    for path in ("/", "/book", "/lookup", "/staff/login"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "frame-ancestors 'none'" in r.headers.get("Content-Security-Policy", ""), path
        assert r.headers.get("X-Frame-Options") == "DENY", path
        assert r.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin", path
        assert r.headers.get("X-Content-Type-Options") == "nosniff", path


def test_a_redirect_carries_them_too(client):
    r = client.get("/staff")
    assert r.status_code == 302
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert "frame-ancestors 'none'" in r.headers.get("Content-Security-Policy", "")


def test_an_error_page_carries_them_too(client):
    r = client.get("/t/NOSUCHCODE")
    assert r.status_code == 404
    assert r.headers.get("X-Frame-Options") == "DENY"
