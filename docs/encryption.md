# Encryption in the clinic app

The rules are in `dev-standards/docs/crypto-standard.md`. This is what they mean
here.

## What is sealed, and what is not

| Stored | How |
| --- | --- |
| `appointments.patient_name_enc`, `patient_phone_enc`, `note_enc`, `cancel_reason_enc` | AES-256-GCM, one random nonce per value, bound to the row id and the column |
| `visits.diagnosis_enc`, `plan_enc` | same |
| Staff password | Argon2id. `CLINIC_STAFF_PASSWORD_HASH` on a real deployment; `CLINIC_STAFF_PASSWORD` (demo) is hashed in memory at boot and the plaintext is not kept |
| Doctor, slot, status, booking code, timestamps, fees | plain, because the double-booking rule, the board and the lookups depend on them |

The old plaintext columns are kept so a database written by an older build still
reads. `migrate_encrypt.py` seals those rows and then clears the plaintext
columns.

## Where the key lives

One 32-byte key, from the first of these that exists:

1. `CLINIC_KEY` in the environment. This is the one to use on the host: put it in
   the PythonAnywhere WSGI file next to `CLINIC_SECRET`, or in the host's own
   environment settings.
2. `clinic.key` beside the code, created on first run with mode `0600`.
   `CLINIC_KEYFILE` overrides its path.

Generate one with:

    python3 -c "import crypto_std;print(crypto_std.new_key())"

A fresh machine with no key makes one and runs: new rows are sealed with it.
Rows sealed with a different key show `[unreadable]` in the board and the visit
page, and are never shown as if they were fine.

**Copy the key with the database.** The key is deliberately not in the database
and not in the database dump: a backup that carries the key next to the
ciphertext is not an encrypted backup.

## Deploying this to the live demo, in order

1. Generate a key and set `CLINIC_KEY` in the PythonAnywhere WSGI file.
2. Deploy the code, which adds the new columns on the first request.
3. Run `python3 migrate_encrypt.py --dry-run`, then `python3 migrate_encrypt.py`.
   It prints the key it used and its id, and reads every row back through the
   app's own function before clearing the plaintext.
4. Reload the web app and check one ticket and the staff board. The app logs
   `encryption key: ... (id ...)` at startup: if that id is not the one the
   migration printed, the two are using different keys and the sealed rows will
   read as `[unreadable]`. `python3 migrate_encrypt.py --verify` answers the same
   question at any time, and exits non-zero if any row cannot be opened.

If the key is lost between steps 1 and 3, the sealed rows written after step 2
cannot be read. Steps 1 and 2 are one deploy for that reason.

## Proving it

    python -m pytest tests -q

`tests/test_clinic_crypto.py` fails if a name, a phone number, a note or a
diagnosis is stored as itself, if a changed value is shown as the patient's, if
the staff password is compared as plaintext, or if the migration does not seal
what is already there.

## Rotation: not possible today, and it has to be

One key, one generation. `secure.py` calls `crypto_std.load_keyring("CLINIC_KEY", ...)`
and passes no previous-key slot, so replacing `CLINIC_KEY` with a new key makes
every row already written read as `[unreadable]`. A system holding patients'
names and phones with a key that can never be changed has no answer if that key
is ever exposed, and re-sealing by hand is not an answer either.

`crypto_std.load_keyring` already accepts `previous_env_var`, so the first half
is small: pass `CLINIC_PREVIOUS_KEY` through `secure.py` and hand it to
`load_keyring`, so old rows stay readable while new writes use the new key.

The second half is a re-seal migration: walk every appointment, decrypt each
sealed field with whichever key opens it, rewrite it under the current key,
print how many rows moved and how many could not be opened, and offer a
`--verify` pass that exits non-zero if anything is left under a retired key —
the same shape as `migrate_encrypt.py`.

Both belong to the per-clinic instance template, not to a live clinic. Until
they exist: the key is generated once per clinic, stored in the vault the same
day the account is made, and never replaced.
