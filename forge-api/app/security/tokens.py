"""Session token generation. The raw token lives only in the browser cookie; the DB stores its hash."""

from __future__ import annotations

import hashlib
import secrets


def new_session_token() -> str:
    return secrets.token_urlsafe(32)  # 256 bits of CSPRNG output


def hash_token(token: str) -> str:
    # A fast hash is appropriate here: the token is high-entropy random data, not a password.
    return hashlib.sha256(token.encode("ascii", "ignore")).hexdigest()
