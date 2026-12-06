"""Encryption at rest for third-party credentials (GitHub installation tokens).

AES-256-GCM (authenticated encryption, via ``cryptography``). Format of a stored value::

    v1.<key id>.<base64url(12-byte nonce || ciphertext || 16-byte tag)>

* Keys come only from server configuration: ``FORGE_CREDENTIAL_ENCRYPTION_KEY`` = ``<key id>:<base64url
  32-byte key>`` is the active key; ``FORGE_CREDENTIAL_DECRYPTION_KEYS`` lists retired keys still accepted
  for decryption (rotation: add the new key as active, move the old one to the decryption list, re-encrypt,
  then drop it). There is no built-in or default key: without one, features that store credentials stay
  disabled (and production refuses to start if GitHub is enabled).
* Every ciphertext is bound to a context string (associated data), e.g. ``github_installation_token:<id>``,
  so a ciphertext copied onto another row or purpose fails to decrypt.
* Tampering, a wrong key or a wrong context all raise ``CredentialError``; plaintext never appears in
  errors, reprs or logs.
"""

from __future__ import annotations

import base64
import binascii
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VERSION = "v1"
_KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_NONCE_BYTES = 12


class CredentialError(Exception):
    """Encryption/decryption failure or invalid key configuration (never includes secret material)."""


def _b64decode(value: str) -> bytes:
    padded = value + "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError, UnicodeEncodeError):
        raise CredentialError("invalid base64") from None


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def parse_key_spec(spec: str) -> tuple[str, bytes]:
    """Parse ``<key id>:<base64url key>`` into (key id, 32-byte key)."""
    key_id, sep, encoded = spec.strip().partition(":")
    if not sep or not _KEY_ID.match(key_id):
        raise CredentialError("encryption key must look like '<key id>:<base64url 32-byte key>'")
    key = _b64decode(encoded)
    if len(key) != 32:
        raise CredentialError(f"encryption key '{key_id}' must decode to 32 bytes (AES-256)")
    return key_id, key


def generate_key_spec(key_id: str = "k1") -> str:
    """A fresh random key spec, for operators setting up an environment (never stored by ForgeOS)."""
    if not _KEY_ID.match(key_id):
        raise CredentialError("invalid key id")
    return f"{key_id}:{_b64encode(AESGCM.generate_key(bit_length=256))}"


class CredentialCipher:
    def __init__(self, active: str, retired: list[str] | tuple[str, ...] = ()) -> None:
        self.active_key_id, active_key = parse_key_spec(active)
        self._keys: dict[str, AESGCM] = {self.active_key_id: AESGCM(active_key)}
        for spec in retired:
            key_id, key = parse_key_spec(spec)
            if key_id in self._keys:
                raise CredentialError(f"duplicate encryption key id '{key_id}'")
            self._keys[key_id] = AESGCM(key)

    def __repr__(self) -> str:
        return f"CredentialCipher(active={self.active_key_id!r}, keys={len(self._keys)})"

    def encrypt(self, plaintext: str, *, context: str) -> str:
        nonce = os.urandom(_NONCE_BYTES)
        sealed = self._keys[self.active_key_id].encrypt(nonce, plaintext.encode("utf-8"), context.encode("utf-8"))
        return f"{VERSION}.{self.active_key_id}.{_b64encode(nonce + sealed)}"

    def decrypt(self, token: str, *, context: str) -> str:
        version, _, rest = token.partition(".")
        key_id, _, payload = rest.partition(".")
        if version != VERSION or not key_id or not payload:
            raise CredentialError("unrecognised credential format")
        key = self._keys.get(key_id)
        if key is None:
            raise CredentialError(f"no decryption key with id '{key_id}' is configured")
        raw = _b64decode(payload)
        if len(raw) < _NONCE_BYTES + 16:
            raise CredentialError("credential ciphertext too short")
        try:
            plaintext = key.decrypt(raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], context.encode("utf-8"))
        except InvalidTag:
            raise CredentialError("credential failed authentication (tampered, wrong key or wrong context)") from None
        return plaintext.decode("utf-8")

    def needs_reencryption(self, token: str) -> bool:
        """True if ``token`` was sealed with a key other than the active one (rotation)."""
        parts = token.split(".", 2)
        return len(parts) == 3 and parts[1] != self.active_key_id
