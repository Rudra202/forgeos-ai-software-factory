"""Installation access tokens: minted on demand, cached encrypted, never exposed.

* Cached only as AES-256-GCM ciphertext bound to ``github_installation_token:<connection id>``.
* Reused until 5 minutes before expiry, then re-minted (always with read-only permissions).
* If GitHub refuses to mint one (installation deleted or suspended), the connection is marked ``revoked``
  and the cached token deleted; callers get ``ConnectionRevoked``.
* The plaintext token lives only in memory for the duration of one GitHub call.

Both an async variant (API requests) and a sync variant (ingestion worker threads) are provided; provider
calls in the async path run in a worker thread so they never block the event loop.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from app.integrations.github import GitHubAuthError, GitHubNotFound, GitHubProvider, InstallationToken
from app.models import GitHubConnection, GitHubInstallationToken
from app.security.credentials import CredentialCipher, CredentialError

REFRESH_MARGIN = timedelta(minutes=5)


class ConnectionRevoked(Exception):
    """The GitHub connection is revoked or no longer authorized; reconnect GitHub."""


def _context(connection_id: uuid.UUID) -> str:
    return f"github_installation_token:{connection_id}"


class InstallationTokens:
    def __init__(self, cipher: CredentialCipher, provider: GitHubProvider) -> None:
        self.cipher, self.provider = cipher, provider

    def _usable(self, row: GitHubInstallationToken | None, connection_id: uuid.UUID) -> str | None:
        if row is None or row.expires_at <= datetime.now(UTC) + REFRESH_MARGIN:
            return None
        try:
            return self.cipher.decrypt(row.ciphertext, context=_context(connection_id))
        except CredentialError:
            return None  # e.g. key rotated away or row tampered with: mint a fresh token instead

    def _seal(self, connection_id: uuid.UUID, minted: InstallationToken) -> dict:
        return {"connection_id": connection_id, "ciphertext": self.cipher.encrypt(minted.token, context=_context(connection_id)),
                "key_id": self.cipher.active_key_id, "expires_at": minted.expires_at}

    @staticmethod
    def _upsert(values: dict):
        stmt = insert(GitHubInstallationToken).values(**values)
        return stmt.on_conflict_do_update(
            index_elements=[GitHubInstallationToken.connection_id],
            set_={"ciphertext": stmt.excluded.ciphertext, "key_id": stmt.excluded.key_id,
                  "expires_at": stmt.excluded.expires_at, "updated_at": datetime.now(UTC)})

    @staticmethod
    def _revoke_statements(connection_id: uuid.UUID):
        return (
            update(GitHubConnection).where(GitHubConnection.id == connection_id)
            .values(status="revoked", revoked_at=datetime.now(UTC)),
            delete(GitHubInstallationToken).where(GitHubInstallationToken.connection_id == connection_id),
        )

    # -- async (API) ------------------------------------------------------------------------------------

    async def get(self, db: AsyncSession, connection: GitHubConnection) -> str:
        if connection.status != "active":
            raise ConnectionRevoked("This GitHub connection was disconnected; reconnect GitHub")
        row = await db.get(GitHubInstallationToken, connection.id)
        if (token := self._usable(row, connection.id)) is not None:
            return token
        try:
            minted = await asyncio.to_thread(self.provider.create_installation_token, connection.installation_id)
        except (GitHubAuthError, GitHubNotFound):
            for stmt in self._revoke_statements(connection.id):
                await db.execute(stmt)
            await db.commit()
            raise ConnectionRevoked("GitHub no longer authorizes this installation; reconnect GitHub") from None
        await db.execute(self._upsert(self._seal(connection.id, minted)))
        await db.commit()
        return minted.token

    # -- sync (ingestion worker) ------------------------------------------------------------------------

    def get_sync(self, s: Session, connection_id: uuid.UUID) -> str:
        connection = s.get(GitHubConnection, connection_id)
        if connection is None or connection.status != "active":
            raise ConnectionRevoked("This GitHub connection was disconnected; reconnect GitHub")
        row = s.scalar(select(GitHubInstallationToken).where(GitHubInstallationToken.connection_id == connection_id))
        if (token := self._usable(row, connection_id)) is not None:
            return token
        try:
            minted = self.provider.create_installation_token(connection.installation_id)
        except (GitHubAuthError, GitHubNotFound):
            for stmt in self._revoke_statements(connection_id):
                s.execute(stmt)
            s.commit()
            raise ConnectionRevoked("GitHub no longer authorizes this installation; reconnect GitHub") from None
        s.execute(self._upsert(self._seal(connection_id, minted)))
        s.commit()
        return minted.token

    async def forget(self, db: AsyncSession, connection: GitHubConnection) -> None:
        """Drop the cached token (GitHub rejected it early, e.g. 401); the next ``get`` mints a fresh one."""
        await db.execute(delete(GitHubInstallationToken).where(GitHubInstallationToken.connection_id == connection.id))
        await db.commit()

    def forget_sync(self, s: Session, connection_id: uuid.UUID) -> None:
        s.execute(delete(GitHubInstallationToken).where(GitHubInstallationToken.connection_id == connection_id))
        s.commit()

    async def discard(self, db: AsyncSession, connection: GitHubConnection) -> None:
        """Best-effort revoke at GitHub, then delete the cached ciphertext (used when disconnecting)."""
        row = await db.get(GitHubInstallationToken, connection.id)
        token = self._usable(row, connection.id) if row else None
        if token is not None:
            await asyncio.to_thread(self.provider.revoke_installation_token, token)
        await db.execute(delete(GitHubInstallationToken).where(GitHubInstallationToken.connection_id == connection.id))
