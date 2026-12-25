"""The headers a page has to carry, checked on the response rather than the template.

A CSP in a meta tag cannot enforce frame-ancestors, so a booking page that
accepts form posts was framable even though the template said otherwise. These
tests fail if the header goes away again, and if the desk ever becomes
crawlable or linkable from the public side.
"""
import os
import sys
import tempfile

import pytest

os.environ.setdefault("CLINIC_SECRET", "test-secret-not-a-real-one")
os.environ.setdefault("CLINIC_STAFF_PASSWORD", "staff-test-pass")
os.environ.setdefault("CLINIC_OWNER_PASSWORD", "owner-test-pass")
os.environ.setdefault("CLINIC_KEYFILE", os.path.join(tempfile.mkdtemp(), "clinic.key"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as clinic
import db


@pytest.fixture()
def client():
    clinic.app.config.update(TESTING=True)
    return clinic.app.test_client()


def test_pages_carry_the_headers(client):
    for path in ("/", "/book", "/lookup", "/desk/login"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "frame-ancestors 'none'" in r.headers.get("Content-Security-Policy", ""), path
        assert r.headers.get("X-Frame-Options") == "DENY", path
        assert r.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin", path
        assert r.headers.get("X-Content-Type-Options") == "nosniff", path


def test_a_redirect_carries_them_too(client):
    r = client.get("/desk")
    assert r.status_code == 302
    assert r.headers.get("Content-Security-Policy"), "the redirect lost its policy"


def test_the_desk_is_not_indexable(client):
    r = client.get("/desk/login")
    assert "noindex" in r.headers.get("X-Robots-Tag", "")
    assert r.headers.get("Cache-Control") == "no-store"
    robots = client.get("/robots.txt").get_data(as_text=True)
    assert "Disallow: /desk" in robots and "Disallow: /demo" in robots


def test_the_public_pages_do_not_link_the_desk(client):
    for path in ("/", "/book", "/lookup"):
        page = client.get(path).get_data(as_text=True)
        assert "/desk" not in page, path
