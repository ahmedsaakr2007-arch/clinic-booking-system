"""Sealing of the clinic's personal data, on top of crypto_std.

The rules are in dev-standards/docs/crypto-standard.md. Here the sealed fields
are the ones that describe a person or their health:

    appointments  patient_name, patient_phone, note, cancel_reason
    visits        diagnosis, plan

Everything the app sorts, filters or joins on (doctor, slot, status, code,
timestamps) stays plain, because encrypting it would break the booking rules.
"""
import os

import crypto_std

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# CLINIC_KEY in the environment wins (that is how it is set on the host); with
# nothing set, clinic.key is created beside the code with mode 0600. The key is
# never in the database and never in the repository.
KEYRING, KEY_SOURCE = crypto_std.load_keyring(
    "CLINIC_KEY", os.environ.get("CLINIC_KEYFILE") or os.path.join(BASE_DIR, "clinic.key"))

SEALED = {
    "appointments": ("patient_name", "patient_phone", "note", "cancel_reason"),
    "visits": ("diagnosis", "plan"),
}

UNREADABLE = "[unreadable]"


def aad(table, row_id, column):
    return "clinic:%s:%s:%s" % (table, row_id, column)


def seal(table, row_id, column, value):
    return KEYRING.encrypt(value or "", aad=aad(table, row_id, column))


def open_row(row, table):
    """A database row as a dict, with its sealed fields readable again.

    A field that will not open is shown as [unreadable]: a wrong key and a
    changed value both need to be visible, never passed off as plaintext.
    """
    out = dict(row)
    row_id = out.get("id")
    for column in SEALED[table]:
        sealed = out.pop(column + "_enc", None)
        if not sealed:
            out[column] = out.get(column) or ""
            continue
        try:
            out[column] = KEYRING.decrypt(sealed, aad=aad(table, row_id, column))
        except crypto_std.CryptoError:
            out[column] = UNREADABLE
    return out


def seal_appointment(conn, appt_id, values):
    """Seal the fields of one appointment. The row must exist: the id is the seal."""
    sets, args = [], []
    for column, value in values.items():
        sets.append(column + "_enc=?")
        args.append(seal("appointments", appt_id, column, value))
        sets.append(column + "=?")
        args.append("")
    conn.execute("UPDATE appointments SET " + ", ".join(sets) + " WHERE id=?", args + [appt_id])


def seal_visit(conn, visit_id, diagnosis, plan):
    conn.execute(
        "UPDATE visits SET diagnosis_enc=?, plan_enc=?, diagnosis='', plan='' WHERE id=?",
        (seal("visits", visit_id, "diagnosis", diagnosis),
         seal("visits", visit_id, "plan", plan), visit_id))

# Passwords: one place, so the app never reaches for werkzeug or hashlib itself.
hash_password = crypto_std.hash_password
verify_password = crypto_std.verify_password
