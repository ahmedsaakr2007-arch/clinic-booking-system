import argparse
import os
import secrets
import tempfile
from pathlib import Path
from urllib.request import urlopen


DOCTOR = "/book/doctor/2"
LIVE = "https://sakrclinic.pythonanywhere.com"
MARKERS = {
    "/": ("ضوء وهدوء", 'href="/book"'),
    DOCTOR: ("ضوء وهدوء", 'data-requires-slot="1"', 'name="slot"'),
}


def verify(path, status, kind, html):
    if status != 200 or kind != "text/html":
        raise RuntimeError(f"{path}: expected rendered HTML (200), got {status} {kind}")
    for marker in MARKERS[path]:
        if marker not in html:
            raise RuntimeError(f"{path}: missing page marker {marker!r}")
    print(f"{path}: rendered HTML verified", flush=True)


def cold():
    with tempfile.TemporaryDirectory(prefix="clinic-release-") as directory:
        db = Path(directory) / "clinic.db"
        for key in ("CLINIC_KEY", "CLINIC_STAFF_PASSWORD", "CLINIC_STAFF_PASSWORD_HASH", "SENTRY_DSN"):
            os.environ.pop(key, None)
        os.environ.update(CLINIC_DB=str(db), CLINIC_KEYFILE=str(db.with_suffix(".key")),
                          CLINIC_SECRET=secrets.token_urlsafe(32), CLINIC_DEMO_MODE="0")
        from app import app

        assert not db.exists()
        with app.test_client() as client:
            for path in MARKERS:
                r = client.get(path, base_url="https://clinic-preflight.invalid")
                verify(path, r.status_code, r.mimetype, r.get_data(as_text=True))
            redirect = client.get("/", base_url="http://clinic-preflight.invalid")
            if redirect.status_code != 301 or redirect.headers.get("Location") != "https://clinic-preflight.invalid/":
                raise RuntimeError(f"HTTP storefront must redirect to HTTPS; got {redirect.status_code}")
            r = client.get("/healthz", base_url="https://clinic-preflight.invalid")
            if not db.is_file() or r.status_code != 200 or r.json.get("doctors", 0) < 1:
                raise RuntimeError("fresh database did not initialize with doctors")


def live():
    for path in MARKERS:
        with urlopen(LIVE + path, timeout=15) as r:
            if r.geturl() != LIVE + path:
                raise RuntimeError(f"{path}: redirected to an unexpected page")
            verify(path, r.status, r.headers.get_content_type(), r.read().decode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    live() if parser.parse_args().live else cold()
