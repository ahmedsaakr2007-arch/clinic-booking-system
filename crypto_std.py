"""crypto_std.py - the shared encryption layer for our projects.

Copy this file into a project unchanged. The rules it implements are written in
docs/crypto-standard.md of ahmedsaakr2007-arch/dev-standards; this file is the
executable half of those rules.

    passwords        Argon2id, OWASP minimum (19 MiB, t=2, p=1)
    fields at rest   AES-256-GCM, a fresh 96-bit nonce for every value
    lookup values    HMAC-SHA256 blind index (equality only, no plaintext)
    session tokens   SHA-256 hash, so a stolen database is not a stolen session
    keys             environment variable first, then a 0600 keyfile beside the data

Two things this module never does: it never writes a key into a database or a
repository, and it never returns a value it could not verify.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ENVELOPE = "enc:v1:"
KEY_BYTES = 32
NONCE_BYTES = 12
KDF_SALT = b"crypto-std-v1"


class CryptoError(Exception):
    """Every failure this module raises."""


class MissingKey(CryptoError):
    """No key is configured and none may be created here."""


class BadKey(CryptoError):
    """A key was found but it is not 32 bytes of base64 or hex."""


class TamperedValue(CryptoError):
    """A stored value failed its integrity check: wrong key, or it was changed."""


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def decode_key(text: str) -> bytes:
    """Accept a 32-byte key as base64 or hex, the two forms we hand out."""
    text = (text or "").strip()
    for reader in (lambda s: _b64d(s), lambda s: bytes.fromhex(s)):
        try:
            raw = reader(text)
        except Exception:
            continue
        if len(raw) == KEY_BYTES:
            return raw
    raise BadKey("a key must be 32 bytes written as base64 or hex")


def new_key() -> str:
    """A fresh key, in the form we put in an environment variable."""
    return _b64e(secrets.token_bytes(KEY_BYTES))


def _subkey(master: bytes, info: bytes) -> bytes:
    """Separate keys for separate jobs, derived from the one key we hand out."""
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=KDF_SALT, info=info).derive(master)


def _kid(key: bytes) -> str:
    return hashlib.sha256(key).hexdigest()[:8]


class Keyring:
    """One primary key plus any older keys still needed to read old values."""

    def __init__(self, keys):
        keys = list(keys)
        if not keys:
            raise MissingKey("no encryption key")
        for key in keys:
            if len(key) != KEY_BYTES:
                raise BadKey("a key must be 32 bytes")
        self._primary = keys[0]
        self._by_kid = {_kid(k): k for k in keys}
        self._aead = {kid: AESGCM(_subkey(k, b"aes-256-gcm")) for kid, k in self._by_kid.items()}
        self._index_key = _subkey(self._primary, b"blind-index")

    @property
    def kid(self) -> str:
        return _kid(self._primary)

    def encrypt(self, plaintext, aad=b"") -> str:
        """Encrypt text or bytes into one storable string."""
        raw = plaintext.encode("utf-8") if isinstance(plaintext, str) else bytes(plaintext)
        nonce = secrets.token_bytes(NONCE_BYTES)
        sealed = self._aead[self.kid].encrypt(nonce, raw, _aad(aad))
        return ENVELOPE + self.kid + ":" + _b64e(nonce + sealed)

    def decrypt(self, value, aad=b"") -> str:
        return self.decrypt_bytes(value, aad).decode("utf-8")

    def decrypt_bytes(self, value, aad=b"") -> bytes:
        """Decrypt, refusing anything that does not verify.

        A value with no envelope is returned unchanged: that is a row written
        before the field was encrypted, and the migration script converts it.
        """
        if value is None:
            raise TamperedValue("nothing stored")
        if isinstance(value, bytes):
            try:
                value = value.decode("ascii")
            except UnicodeDecodeError as exc:
                raise TamperedValue("stored value is not a sealed value") from exc
        if not value.startswith(ENVELOPE):
            return value.encode("utf-8")
        try:
            kid, body = value[len(ENVELOPE):].split(":", 1)
        except ValueError as exc:
            raise TamperedValue("sealed value is truncated") from exc
        aead = self._aead.get(kid)
        if aead is None:
            raise TamperedValue("sealed with a key this machine does not have")
        raw = _b64d(body)
        if len(raw) <= NONCE_BYTES:
            raise TamperedValue("sealed value is truncated")
        try:
            return aead.decrypt(raw[:NONCE_BYTES], raw[NONCE_BYTES:], _aad(aad))
        except InvalidTag as exc:
            raise TamperedValue("value failed its integrity check") from exc

    def blind_index(self, value: str) -> str:
        """A stable index for a value that must be looked up, never reversed."""
        return hmac.new(self._index_key, value.strip().encode("utf-8"), hashlib.sha256).hexdigest()


def _aad(aad) -> bytes:
    if isinstance(aad, str):
        return aad.encode("utf-8")
    return bytes(aad or b"")


def is_sealed(value) -> bool:
    return isinstance(value, str) and value.startswith(ENVELOPE)


def load_keyring(env_var: str, keyfile: str | None = None, create: bool = True,
                 previous_env_var: str | None = None):
    """Find the key: environment first, then a keyfile beside the data.

    Returns (keyring, description). The description is for one startup line, so
    whoever runs the app can see which key it is using and where it came from.
    """
    raw = (os.environ.get(env_var) or "").strip()
    if raw:
        keys = [decode_key(part) for part in raw.split(",") if part.strip()]
        if previous_env_var:
            older = (os.environ.get(previous_env_var) or "").strip()
            keys += [decode_key(part) for part in older.split(",") if part.strip()]
        return Keyring(keys), "environment variable %s" % env_var

    if keyfile and os.path.exists(keyfile):
        with open(keyfile, "r", encoding="utf-8") as handle:
            keys = [decode_key(part) for part in handle.read().split() if part.strip()]
        return Keyring(keys), "keyfile %s" % keyfile

    if not (keyfile and create):
        raise MissingKey(
            "no key: set %s (32 bytes, base64) or create %s" % (env_var, keyfile or "a keyfile"))

    key = new_key()
    folder = os.path.dirname(os.path.abspath(keyfile))
    if folder:
        os.makedirs(folder, exist_ok=True)
    fd = os.open(keyfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        os.write(fd, (key + "\n").encode("ascii"))
        os.fsync(fd)
    finally:
        os.close(fd)
    return Keyring([decode_key(key)]), "new keyfile %s (created now)" % keyfile


def hash_password(password: str) -> str:
    """Argon2id at the OWASP minimum. The hash carries its own parameters."""
    from argon2 import PasswordHasher

    return _argon2().hash(password)


def verify_password(stored: str, password: str) -> bool:
    """True only for a match. Accepts Argon2id and the older werkzeug formats."""
    if not stored or password is None:
        return False
    if stored.startswith("$argon2"):
        from argon2 import PasswordHasher
        from argon2.exceptions import InvalidHashError, VerificationError

        try:
            return _argon2().verify(stored, password)
        except (VerificationError, InvalidHashError):
            return False
    if stored.startswith(("scrypt:", "pbkdf2:")):
        try:
            from werkzeug.security import check_password_hash

            return bool(check_password_hash(stored, password))
        except Exception:
            return False
    return False


def needs_rehash(stored: str) -> bool:
    """True when a password that verified should be hashed again with today's rule."""
    if not stored or not stored.startswith("$argon2"):
        return True
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError

    try:
        return _argon2().check_needs_rehash(stored)
    except InvalidHashError:
        return True


def _argon2():
    from argon2 import PasswordHasher, Type

    return PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1,
                          hash_len=32, salt_len=16, type=Type.ID)


def token_hash(token: str) -> str:
    """What a session token looks like at rest. Fast hash: the token is 32 random bytes."""
    return "sha256:" + hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def constant_time_eq(left: str, right: str) -> bool:
    return hmac.compare_digest((left or "").encode("utf-8"), (right or "").encode("utf-8"))
