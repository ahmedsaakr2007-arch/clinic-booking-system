#!/usr/bin/env python3
"""Seal the clinic's existing personal data.

    python migrate_encrypt.py --dry-run          # what it would do
    python migrate_encrypt.py                    # do it, then read every row back
    python migrate_encrypt.py --verify           # only check that every row opens

Adds the sealed columns if they are missing, seals every plaintext patient
name, phone, note, cancellation reason, diagnosis and plan, and reads each row
back through the same function the app uses before clearing the plaintext. Safe
to run twice.

The key is resolved exactly as the app resolves it (CLINIC_KEY, then
CLINIC_KEYFILE, then clinic.key beside the code). The key id is printed so the
two lines can be compared: the app logs "encryption key: ... (id ...)" at
startup, and if the ids differ the migration and the app are using different
keys, which is the one mistake that makes sealed data unreadable.
"""
import argparse
import os
import sys

import db
import secure

FIELDS = {
    "appointments": ("patient_name", "patient_phone", "note", "cancel_reason"),
    "visits": ("diagnosis", "plan"),
}


def unreadable_rows(conn):
    """Every field the app's own read path cannot open, as (table, id, field)."""
    bad = []
    for table, fields in FIELDS.items():
        for row in conn.execute("SELECT * FROM %s" % table).fetchall():
            opened = secure.open_row(row, table)
            for field in fields:
                if opened[field] == secure.UNREADABLE:
                    bad.append((table, row["id"], field))
    return bad


def migrate(db_path, dry_run=False):
    db.DB_PATH = db_path
    conn = db.connect()
    try:
        db.ensure_encryption_columns(conn)
        print("key: %s (id %s)" % (secure.KEY_SOURCE, secure.KEYRING.kid))
        sealed = 0
        for table, fields in FIELDS.items():
            for row in conn.execute("SELECT * FROM %s" % table).fetchall():
                pending = {f: row[f] for f in fields if (row[f] or "") and not (row[f + "_enc"] or "")}
                if not pending:
                    continue
                if dry_run:
                    sealed += 1
                    continue
                before = secure.open_row(row, table)
                if table == "visits":
                    secure.seal_visit(conn, row["id"], row["diagnosis"], row["plan"])
                else:
                    secure.seal_appointment(conn, row["id"], pending)
                # Read back through the app's own function, not the crypto module:
                # a migration that seals data the app cannot reopen is worse than none.
                back = secure.open_row(
                    conn.execute("SELECT * FROM %s WHERE id=?" % table, (row["id"],)).fetchone(), table)
                for field in fields:
                    if back[field] != before[field]:
                        conn.rollback()
                        raise SystemExit("%s %s: %s did not read back; nothing cleared"
                                         % (table, row["id"], field))
                conn.commit()
                sealed += 1
        if dry_run:
            print("dry run: %d rows would be sealed, nothing written" % sealed)
            return 0
        left = sum(1 for table, fields in FIELDS.items()
                   for row in conn.execute("SELECT * FROM %s" % table).fetchall()
                   if any((row[f] or "") and not (row[f + "_enc"] or "") for f in fields))
        bad = unreadable_rows(conn)
        print("done: sealed %d rows, %d left to seal, %d unreadable" % (sealed, left, len(bad)))
        for table, row_id, field in bad:
            print("  cannot open %s %s %s" % (table, row_id, field), file=sys.stderr)
        return 0 if left == 0 and not bad else 1
    finally:
        conn.close()


def verify(db_path):
    db.DB_PATH = db_path
    conn = db.connect()
    try:
        print("key: %s (id %s)" % (secure.KEY_SOURCE, secure.KEYRING.kid))
        bad = unreadable_rows(conn)
        rows = sum(conn.execute("SELECT COUNT(*) FROM %s" % t).fetchone()[0] for t in FIELDS)
        print("verify: %d rows, %d fields cannot be opened" % (rows, len(bad)))
        for table, row_id, field in bad:
            print("  cannot open %s %s %s" % (table, row_id, field), file=sys.stderr)
        return 0 if not bad else 1
    finally:
        conn.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.environ.get("CLINIC_DB") or db.DB_PATH)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    if not os.path.isfile(args.db):
        raise SystemExit("database not found: %s" % args.db)
    if args.verify:
        sys.exit(verify(args.db))
    sys.exit(migrate(args.db, args.dry_run))
