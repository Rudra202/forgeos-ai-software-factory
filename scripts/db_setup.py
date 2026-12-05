"""Create ForgeOS's dedicated PostgreSQL role and databases (idempotent, non-destructive).

Run interactively (it prompts for a PostgreSQL *administrator* login; nothing is echoed or stored):

    .venv\\Scripts\\python.exe scripts\\db_setup.py [--status-file PATH]

What it does:
  * Verifies the server on 127.0.0.1:5432 is PostgreSQL 19.
  * Creates role ``forgeos_app`` (LOGIN, no superuser/createdb/createrole) with a freshly generated
    password, plus databases ``forgeos`` and ``forgeos_test`` owned by it — only if missing.
  * Sends the server a SCRAM-SHA-256 *verifier*, never the plaintext password, so it cannot appear
    in server logs.
  * Writes FORGE_DATABASE_URL / FORGE_TEST_DATABASE_URL / FORGE_SECRET_KEY to the git-ignored .env,
    adding missing keys only (never overwriting).

It never drops, alters or reuses any existing database or role. If state is ambiguous (e.g. the role
exists but no local credentials exist), it stops and explains.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import hmac
import json
import os
import secrets
import sys
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"
HOST, PORT = "127.0.0.1", 5432
ROLE = "forgeos_app"
DATABASES = ("forgeos", "forgeos_test")
EXPECTED_MAJOR = 19


class SetupAbort(Exception):
    pass


def scram_verifier(password: str, iterations: int = 4096) -> str:
    """Compute a PostgreSQL SCRAM-SHA-256 verifier client-side (RFC 5802 / RFC 7677)."""
    salt = os.urandom(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"SCRAM-SHA-256${iterations}:{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                values[k.strip()] = v.strip()
    return values


def append_env(new: dict[str, str]) -> list[str]:
    existing = read_env()
    to_add = {k: v for k, v in new.items() if k not in existing}
    if to_add:
        prefix = "" if not ENV_FILE.exists() or ENV_FILE.read_text(encoding="utf-8").endswith("\n") else "\n"
        with ENV_FILE.open("a", encoding="utf-8") as fh:
            fh.write(prefix + "".join(f"{k}={v}\n" for k, v in to_add.items()))
    return sorted(to_add)


def app_url(password: str, db: str) -> str:
    return f"postgresql+psycopg://{ROLE}:{password}@localhost:{PORT}/{db}"


def password_from_env(env: dict[str, str]) -> str | None:
    url = env.get("FORGE_DATABASE_URL")
    if not url:
        return None
    parts = urlsplit(url)
    return parts.password if parts.username == ROLE else None


def run(status: dict, admin_user: str | None = None, no_admin_password: bool = False) -> None:
    admin_user = admin_user or input("PostgreSQL admin role [postgres]: ").strip() or "postgres"
    # --no-admin-password is only for a supervised, temporary localhost `trust` window.
    admin_pw = None if no_admin_password else getpass.getpass(f"Password for '{admin_user}' (not echoed): ")
    try:
        admin = psycopg.connect(
            host=HOST, port=PORT, dbname="postgres", user=admin_user, password=admin_pw,
            autocommit=True, connect_timeout=10,
        )
    except psycopg.OperationalError as exc:
        raise SetupAbort(f"Could not connect as admin: {type(exc).__name__} (check role/password)") from None
    finally:
        admin_pw = None  # drop reference

    with admin:
        version_num = admin.execute("SHOW server_version_num").fetchone()[0]
        major = int(version_num) // 10000
        status["server_version_num"] = version_num
        if major != EXPECTED_MAJOR:
            raise SetupAbort(f"Server on port {PORT} is PostgreSQL {major}, expected {EXPECTED_MAJOR}.")

        dbs = {r[0]: r[1] for r in admin.execute(
            "SELECT d.datname, pg_get_userbyid(d.datdba) FROM pg_database d WHERE NOT d.datistemplate"
        )}
        roles = {r[0]: r[1] for r in admin.execute(
            "SELECT rolname, rolsuper FROM pg_roles WHERE rolname NOT LIKE 'pg\\_%'"
        )}
        status["existing_databases"] = sorted(dbs)
        status["existing_roles"] = sorted(roles)

        env = read_env()
        env_password = password_from_env(env)
        actions: list[str] = []

        # --- role ---
        if ROLE in roles:
            if roles[ROLE]:
                raise SetupAbort(f"Role {ROLE} exists and is SUPERUSER; refusing to use it.")
            if not env_password:
                raise SetupAbort(
                    f"Role {ROLE} already exists but .env has no credentials for it. Not modifying the "
                    "existing role. Restore the original .env or decide how to handle the role manually."
                )
            password = env_password
            actions.append(f"role {ROLE}: exists, reused with .env credentials")
        else:
            if env_password:
                raise SetupAbort(f".env has credentials for {ROLE} but the role does not exist; inspect .env.")
            password = secrets.token_urlsafe(32)
            admin.execute(
                sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD {}").format(
                    sql.Identifier(ROLE), sql.Literal(scram_verifier(password))
                )
            )
            actions.append(f"role {ROLE}: created")

        # --- databases ---
        for db in DATABASES:
            if db in dbs:
                if dbs[db] != ROLE:
                    raise SetupAbort(f"Database {db} exists but is owned by {dbs[db]!r}, not {ROLE}; not touching it.")
                actions.append(f"database {db}: exists (owner {ROLE}), left unchanged")
                continue
            admin.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8' TEMPLATE template0").format(
                sql.Identifier(db), sql.Identifier(ROLE)))
            admin.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(db)))
            admin.execute(sql.SQL("GRANT CONNECT, TEMPORARY ON DATABASE {} TO {}").format(
                sql.Identifier(db), sql.Identifier(ROLE)))
            actions.append(f"database {db}: created (owner {ROLE})")
        status["actions"] = actions

    # --- .env ---
    added = append_env({
        "FORGE_DATABASE_URL": app_url(password, "forgeos"),
        "FORGE_TEST_DATABASE_URL": app_url(password, "forgeos_test"),
        "FORGE_SECRET_KEY": secrets.token_urlsafe(48),
    })
    status["env_keys_added"] = added

    # --- verify as the app role ---
    checks = {}
    for db in DATABASES:
        with psycopg.connect(host=HOST, port=PORT, dbname=db, user=ROLE, password=password, connect_timeout=10) as c:
            who, is_super = c.execute(
                "SELECT current_user, rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()
            can_create = c.execute("SELECT has_schema_privilege('public', 'CREATE')").fetchone()[0]
            checks[db] = {"login": True, "user": who, "superuser": is_super, "can_create_in_public": can_create}
    status["verification"] = checks
    status["ok"] = True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--status-file", type=Path)
    parser.add_argument("--admin-user", help="Admin role (skips the prompt)")
    parser.add_argument("--no-admin-password", action="store_true",
                        help="Connect without a password (only during a temporary localhost trust window)")
    args = parser.parse_args()
    status: dict = {"ok": False}
    try:
        run(status, args.admin_user, args.no_admin_password)
        print("\nForgeOS database setup complete.")
    except SetupAbort as exc:
        status["error"] = str(exc)
        print(f"\nSTOPPED: {exc}")
    except Exception as exc:  # noqa: BLE001 - report type only; messages may contain connection details
        status["error"] = f"Unexpected {type(exc).__name__}"
        print(f"\nFAILED: unexpected {type(exc).__name__}")
    if args.status_file:
        args.status_file.write_text(json.dumps(status, indent=2), encoding="utf-8")
    if sys.stdin.isatty():
        input("Press Enter to close this window...")
    return 0 if status["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
