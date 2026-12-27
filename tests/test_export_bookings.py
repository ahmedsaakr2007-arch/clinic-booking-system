"""The export that the exit promise rests on.

Two things have to be true before a clinic can be told its bookings will be
handed over: the file must carry the real values, decrypted with the clinic's
own key, and a machine without that key must refuse rather than print something
that looks like a name.

The exporter is run as a subprocess, the way it is run on a host, so the test
covers the command line and the environment as well as the code.
"""
import csv
import os
import re
import subprocess
import sys

import pytest

from test_clinic_crypto import book, code_of  # the same fixtures, same way of booking

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXPORTER = os.path.join(ROOT, "export_bookings.py")

NAME = "منى عبد الرحمن"
PHONE = "01234567890"
NOTE = "متابعة ضغط"


def run_export(db_path, out_path, env_extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLINIC_KEY", "CLINIC_KEYFILE")}
    env.update(env_extra)
    env["CLINIC_DB"] = str(db_path)
    return subprocess.run(
        [sys.executable, EXPORTER, "--db", str(db_path), "--out", str(out_path)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


@pytest.fixture()
def booked(tmp_path, monkeypatch):
    """One live booking and one cancelled, made through the public pages."""
    import db
    import app as clinic

    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "clinic.db"))
    clinic.app.config.update(TESTING=True)
    db.init(seed=True)
    client = clinic.app.test_client()

    response, slot = book(client, name=NAME, phone=PHONE, note=NOTE)
    assert response.status_code == 302, response.status_code
    keep = code_of(response)

    response2, _ = book(client, name="سامح فؤاد", phone="01555667788", note="")
    assert response2.status_code == 302
    drop = code_of(response2)
    page = client.get("/t/%s" % drop).get_data(as_text=True)
    token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
    cancelled = client.post("/t/%s/cancel" % drop, data={"csrf": token})
    assert cancelled.status_code in (200, 302), cancelled.status_code

    return {"db": str(tmp_path / "clinic.db"), "keep": keep, "drop": drop, "slot": slot}


def test_export_writes_the_real_values(booked, tmp_path):
    out = tmp_path / "bookings.csv"
    keyfile = os.environ["CLINIC_KEYFILE"]
    result = run_export(booked["db"], out, {"CLINIC_KEYFILE": keyfile})
    assert result.returncode == 0, result.stderr
    assert "exported 2 bookings" in result.stdout

    with open(out, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    by_code = {row["booking code"]: row for row in rows}
    assert set(by_code) == {booked["keep"], booked["drop"]}

    live = by_code[booked["keep"]]
    assert live["patient name"] == NAME
    assert live["patient mobile"] == PHONE
    assert live["patient note"] == NOTE
    assert live["status"] == "booked"
    assert live["date"] + " " + live["time"] == booked["slot"]
    assert by_code[booked["drop"]]["status"] == "cancelled"


def test_export_refuses_a_key_that_does_not_open_the_rows(booked, tmp_path):
    import crypto_std

    out = tmp_path / "wrong.csv"
    result = run_export(booked["db"], out, {"CLINIC_KEY": crypto_std.new_key()})
    assert result.returncode == 1, "a wrong key must not look like success"
    assert "REFUSED" in result.stderr

    with open(out, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert rows, "the file is still written, so the operator can see what happened"
    for row in rows:
        assert row["patient name"] == "[unreadable]"
        assert row["patient mobile"] == "[unreadable]"
        assert NAME not in row["patient name"]


def test_the_database_holds_no_plaintext_of_the_patient(booked):
    raw = open(booked["db"], "rb").read()
    for value in (NAME, PHONE, NOTE):
        assert value.encode("utf-8") not in raw, "%s is stored as itself" % value
