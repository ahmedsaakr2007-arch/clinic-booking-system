#!/usr/bin/env python3
"""Export one clinic's bookings as a readable CSV.

Run it on the instance that holds the database, or anywhere the database file and
the clinic's key are together. The key is CLINIC_KEY in the environment, or the
0600 clinic.key file beside the code; it is never printed.

Every sealed field is opened through the app's own secure.open_row(), so a field
that will not verify is written as [unreadable] and the script exits non-zero.
It never prints a value it could not verify, and it never writes the key.

    python3 export_bookings.py --db /home/<account>/mysite/clinic.db --out bookings.csv
"""
from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys

import db
import secure

COLUMNS = [
    ("code", "booking code"),
    ("date", "date"),
    ("time", "time"),
    ("status", "status"),
    ("source", "source"),
    ("specialty", "specialty"),
    ("doctor", "doctor"),
    ("patient_name", "patient name"),
    ("patient_phone", "patient mobile"),
    ("note", "patient note"),
    ("created_at", "created at"),
]


def fetch(conn):
    return conn.execute(
        """
        SELECT a.*, d.name_ar AS doctor, s.name_ar AS specialty
        FROM appointments a
        JOIN doctors d ON d.id = a.doctor_id
        JOIN specialties s ON s.id = d.specialty_id
        ORDER BY a.slot_start, a.id
        """
    ).fetchall()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Export a clinic's bookings as CSV.")
    parser.add_argument("--db", default=os.environ.get("CLINIC_DB") or db.DB_PATH)
    parser.add_argument("--out", required=True)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    if not os.path.exists(args.db):
        sys.exit("no database at %s" % args.db)

    conn = sqlite3.connect(args.db)
    conn.row_factory = sqlite3.Row
    rows = fetch(conn)

    unreadable = 0
    counts = {}
    with open(args.out, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([label for _, label in COLUMNS])
        for raw in rows:
            row = secure.open_row(raw, "appointments")
            for field in ("patient_name", "patient_phone", "note"):
                if row[field] == secure.UNREADABLE:
                    unreadable += 1
            counts[row["status"]] = counts.get(row["status"], 0) + 1
            date, _, time = (row["slot_start"] or "").partition(" ")
            writer.writerow([
                row["code"], date, time, row["status"], row["source"],
                row["specialty"], row["doctor"], row["patient_name"],
                row["patient_phone"], row["note"], row["created_at"],
            ])

    if not args.quiet:
        print("exported %d bookings to %s" % (len(rows), args.out))
        print("by status: " + ", ".join("%s=%d" % kv for kv in sorted(counts.items())))
        print("key id %s (%s)" % (secure.KEYRING.kid, secure.KEY_SOURCE))
    if unreadable:
        print("REFUSED: %d fields could not be opened with this key and are marked %s"
              % (unreadable, secure.UNREADABLE), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
