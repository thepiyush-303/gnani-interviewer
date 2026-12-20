"""Envelope encryption for personal data (decisions.md Q1, ADR 0005).

* Each organisation has its own 256-bit data key (DEK).
* The DEK is stored only in wrapped form, encrypted by a key-encryption key
  (KEK) held by a ``KeyProvider`` (an env var locally; a cloud KMS later).
* Fields are encrypted with AES-256-GCM. The associated data binds each
  ciphertext to its organisation and field, so a value copied into another
  org's row or another column fails to decrypt.
* Deleting an org's wrapped DEK makes all of its encrypted data unreadable
  ("crypto-shredding").
* ``blind_index`` gives a keyed, deterministic hash for equality lookups
  (e.g. "does this email already exist?") without decrypting.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import uuid
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
NONCE_BYTES = 12
_FORMAT_V1 = b"\x01"


class CryptoError(Exception):
    """Raised when data cannot be decrypted (wrong key, tampered, or shredded)."""


class KeyNotFoundError(CryptoError):
    """The organisation has no data key (never created, or shredded)."""


def generate_key() -> bytes:
    return os.urandom(KEY_BYTES)


def decode_key(b64: str) -> bytes:
    key = base64.b64decode(b64, validate=True)
    if len(key) != KEY_BYTES:
        raise ValueError(f"key must be {KEY_BYTES} bytes, got {len(key)}")
    return key


def encode_key(key: bytes) -> str:
    return base64.b64encode(key).decode("ascii")


class KeyProvider(Protocol):
    """Wraps and unwraps data keys with a key-encryption key."""

    @property
    def kek_id(self) -> str: ...

    def wrap(self, dek: bytes) -> bytes: ...

    def unwrap(self, wrapped: bytes) -> bytes: ...


class LocalKeyProvider:
    """KEK held in process memory (from an env var). For development and tests only."""

    def __init__(self, kek: bytes) -> None:
        if len(kek) != KEY_BYTES:
            raise ValueError(f"KEK must be {KEY_BYTES} bytes")
        self._aead = AESGCM(kek)
        self._kek_id = "local:" + hashlib.sha256(kek).hexdigest()[:12]

    @property
    def kek_id(self) -> str:
        return self._kek_id

    def wrap(self, dek: bytes) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        return _FORMAT_V1 + nonce + self._aead.encrypt(nonce, dek, b"dek")

    def unwrap(self, wrapped: bytes) -> bytes:
        if not wrapped.startswith(_FORMAT_V1):
            raise CryptoError("unknown wrapped-key format")
        nonce = wrapped[1 : 1 + NONCE_BYTES]
        try:
            return self._aead.decrypt(nonce, wrapped[1 + NONCE_BYTES :], b"dek")
        except InvalidTag as exc:
            raise CryptoError("data key was wrapped by a different KEK") from exc


def field_aad(org_id: uuid.UUID, field: str) -> bytes:
    """Associated data that binds a ciphertext to one org and one field."""
    return f"org:{org_id}|field:{field}".encode()


class FieldCipher:
    """Encrypts individual text fields with one organisation's data key."""

    def __init__(self, org_id: uuid.UUID, dek: bytes) -> None:
        if len(dek) != KEY_BYTES:
            raise ValueError(f"DEK must be {KEY_BYTES} bytes")
        self.org_id = org_id
        self._aead = AESGCM(dek)

    def encrypt(self, plaintext: str, *, field: str) -> bytes:
        return self.encrypt_bytes(plaintext.encode(), field=field)

    def decrypt(self, blob: bytes, *, field: str) -> str:
        return self.decrypt_bytes(blob, field=field).decode()

    def encrypt_bytes(self, plaintext: bytes, *, field: str) -> bytes:
        """Binary data such as a recording piece; same format as text fields."""
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = self._aead.encrypt(nonce, plaintext, field_aad(self.org_id, field))
        return _FORMAT_V1 + nonce + ciphertext

    def decrypt_bytes(self, blob: bytes, *, field: str) -> bytes:
        if not blob.startswith(_FORMAT_V1):
            raise CryptoError("unknown ciphertext format")
        nonce = blob[1 : 1 + NONCE_BYTES]
        try:
            return self._aead.decrypt(nonce, blob[1 + NONCE_BYTES :], field_aad(self.org_id, field))
        except InvalidTag as exc:
            raise CryptoError("cannot decrypt: wrong org, wrong field or tampered data") from exc


class KeyStore(Protocol):
    """Where wrapped data keys live (the ``org_keys`` table in production)."""

    def get(self, org_id: uuid.UUID) -> tuple[bytes, str] | None: ...

    def put(self, org_id: uuid.UUID, wrapped: bytes, kek_id: str) -> None: ...

    def delete(self, org_id: uuid.UUID) -> None: ...


class InMemoryKeyStore:
    def __init__(self) -> None:
        self._rows: dict[uuid.UUID, tuple[bytes, str]] = {}

    def get(self, org_id: uuid.UUID) -> tuple[bytes, str] | None:
        return self._rows.get(org_id)

    def put(self, org_id: uuid.UUID, wrapped: bytes, kek_id: str) -> None:
        self._rows[org_id] = (wrapped, kek_id)

    def delete(self, org_id: uuid.UUID) -> None:
        self._rows.pop(org_id, None)


def create_org_key(provider: KeyProvider, store: KeyStore, org_id: uuid.UUID) -> FieldCipher:
    if store.get(org_id) is not None:
        raise CryptoError(f"org {org_id} already has a data key")
    dek = generate_key()
    store.put(org_id, provider.wrap(dek), provider.kek_id)
    return FieldCipher(org_id, dek)


def load_org_cipher(provider: KeyProvider, store: KeyStore, org_id: uuid.UUID) -> FieldCipher:
    row = store.get(org_id)
    if row is None:
        raise KeyNotFoundError(f"no data key for org {org_id}")
    wrapped, _kek_id = row
    return FieldCipher(org_id, provider.unwrap(wrapped))


def shred_org_key(store: KeyStore, org_id: uuid.UUID) -> None:
    """Crypto-shred: every value encrypted under this org's key becomes unreadable."""
    store.delete(org_id)


def normalise_email(email: str) -> str:
    return email.strip().lower()


def blind_index(key: bytes, value: str, *, field: str) -> bytes:
    """Keyed hash for equality lookups. Domain-separated by field."""
    return hmac.new(key, f"{field}:{value}".encode(), hashlib.sha256).digest()
