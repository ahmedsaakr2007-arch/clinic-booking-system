"""Test setup shared by every module.

The app redirects plain HTTP to HTTPS before anything else runs, which is what
the live host needs. The test client speaks HTTP, so every request would come
back a 301 and nothing would be exercised. The redirect is removed here, for
the tests only; the redirect itself is covered in test_headers.py.
"""
import os
import sys
import tempfile

import pytest

os.environ.setdefault("CLINIC_SECRET", "test-secret-not-a-real-one")
os.environ.setdefault("CLINIC_STAFF_PASSWORD", "staff-test-pass")
os.environ.setdefault("CLINIC_STAFF_USER", "staff")
os.environ.setdefault("CLINIC_OWNER_PASSWORD", "owner-test-pass")
os.environ.setdefault("CLINIC_OWNER_USER", "owner")
os.environ.setdefault("CLINIC_KEYFILE", os.path.join(tempfile.mkdtemp(), "clinic.key"))

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as clinic


@pytest.fixture(autouse=True)
def no_https_redirect():
    funcs = clinic.app.before_request_funcs.get(None, [])
    if clinic.force_https in funcs:
        funcs.remove(clinic.force_https)
    yield
    if clinic.force_https not in funcs:
        funcs.append(clinic.force_https)
