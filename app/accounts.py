"""Users, sessions and their encrypted credentials, in SQLite."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional

from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings
from app.errors import AuthError, ConflictError, NotFoundError, RateLimitedError, SDLCError
from app.bridge.clients import CLIENTS
from app.llm.providers import DEMO, PROVIDERS, Connection

MIN_PASSWORD = 10
LOCAL = "terminal@localhost"  # who works in the terminal before anyone signed up. Nobody can sign in as this.
MAX_FAILURES, FAILURE_WINDOW = 10, 900


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)


_DUMMY = hash_password("no such account")


def _cipher(settings: Settings, folder: Path) -> Fernet:
    if settings.app_secret_key:
        return Fernet(base64.urlsafe_b64encode(hashlib.sha256(settings.app_secret_key.encode()).digest()))
    path = folder / "secret.key"
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as file:
            file.write(Fernet.generate_key())
    except FileExistsError:
        pass
    return Fernet(path.read_bytes())


class Accounts:
    def __init__(self, settings: Settings):
        self.settings = settings
        folder = Path(settings.data_dir)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)  # also holds traces, which contain code
        self._cipher = _cipher(settings, folder)
        self._lock = threading.Lock()
        self._local_token = settings.local_token
        self._failures: Dict[str, List[float]] = defaultdict(list)
        self._db = sqlite3.connect(folder / "accounts.db", check_same_thread=False)
        os.chmod(folder / "accounts.db", 0o600)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY, email TEXT UNIQUE, password TEXT, is_owner INTEGER,
                    default_provider TEXT, created_at REAL);
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY, user_id TEXT REFERENCES users ON DELETE CASCADE, expires_at REAL);
                CREATE TABLE IF NOT EXISTS credentials (
                    user_id TEXT REFERENCES users ON DELETE CASCADE, name TEXT, secret BLOB, public TEXT,
                    PRIMARY KEY (user_id, name));
                CREATE TABLE IF NOT EXISTS identities (
                    subject TEXT PRIMARY KEY, user_id TEXT REFERENCES users ON DELETE CASCADE);
                """
            )
            self._db.execute("DELETE FROM sessions WHERE expires_at < ?", (time.time(),))

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _one(self, query: str, *values) -> Optional[dict]:
        with self._lock:
            row = self._db.execute(query, values).fetchone()
        return dict(row) if row else None

    def _run(self, query: str, *values) -> int:
        with self._lock, self._db:
            return self._db.execute(query, values).rowcount

    # -- users and sessions ------------------------------------------------

    @property
    def is_empty(self) -> bool:
        """Nobody has signed up yet."""
        return self._one("SELECT 1 FROM users WHERE email != ?", LOCAL) is None

    def owner_id(self) -> Optional[str]:
        row = self._one("SELECT id FROM users WHERE is_owner = 1")
        return row["id"] if row else None

    def local_user(self) -> dict:
        """Whoever has a shell here is the owner. Their sessions and keys are the same in the terminal and the browser."""
        if not self.owner_id():
            self._run("INSERT OR IGNORE INTO users VALUES (?, ?, '00$00', 1, NULL, ?)", secrets.token_hex(8), LOCAL, time.time())
        return self.user(self.owner_id())

    @staticmethod
    def _check_password(password: str) -> None:
        if len(password) < MIN_PASSWORD:
            raise SDLCError(f"Use a password with at least {MIN_PASSWORD} characters.")

    def sign_up(self, email: str, password: str) -> dict:
        email = email.strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or len(email) > 254:
            raise SDLCError("Enter a valid email address.")
        self._check_password(password)
        if not self.settings.allow_signup and not self.is_empty:
            raise SDLCError("Sign-up is closed on this server.")
        if self.settings.local_token:  # `sdlc web`: the owner is whoever has the terminal, and any program or page may reach this port
            raise SDLCError("This app runs on your own computer and signs you in by itself. Use the link that `sdlc web` opens.")
        user_id, hashed = secrets.token_hex(8), hash_password(password)
        if self._run("UPDATE users SET email = ?, password = ? WHERE email = ?", email, hashed, LOCAL):
            return self._one("SELECT * FROM users WHERE email = ?", email)  # the first account takes over from the terminal
        try:
            self._run(
                "INSERT INTO users SELECT ?, ?, ?, NOT EXISTS (SELECT 1 FROM users), NULL, ?",
                user_id, email, hashed, time.time(),
            )  # fmt: skip
        except sqlite3.IntegrityError:
            raise ConflictError("There is already an account with this email address.") from None
        return self._one("SELECT * FROM users WHERE id = ?", user_id)

    def sign_in_with(self, subject: str, email: str, service: str = "GitHub") -> dict:
        """For someone whom another service vouches for. `subject` names them there for good, `email` is one it has checked."""
        known = self._one("SELECT users.* FROM users JOIN identities ON user_id = users.id WHERE subject = ?", subject)
        if known:
            return known
        if not email:
            raise SDLCError(f"{service} did not confirm your email address, and a new account here needs one. Use an email address and a password.")
        if self._one("SELECT 1 FROM users WHERE email = ?", email.strip().lower()):  # addresses here are not checked, so it may be someone else's account
            raise ConflictError("There is already an account with your email address here. Sign in with its password.")
        user = self.sign_up(email, secrets.token_urlsafe(32))
        try:
            self._run("INSERT INTO identities VALUES (?, ?)", subject, user["id"])
        except sqlite3.Error:  # without this row nobody could ever get into that account
            self._run("DELETE FROM users WHERE id = ?", user["id"])
            raise ConflictError("Signing in did not work. Try again.") from None
        return user

    def use_local_token(self, token: str) -> bool:
        """Whether this is the link that `sdlc web` opened. It is right once."""
        with self._lock:
            expected, right = self._local_token, False
            if expected and secrets.compare_digest(token.encode(), expected.encode()):
                self._local_token, right = "", True
        return right

    def sign_in(self, email: str, password: str) -> dict:
        email, now = email.strip().lower(), time.time()
        with self._lock:  # counted before the slow part, or attempts sent at the same time would not see each other
            recent = [t for t in self._failures.pop(email, []) if now - t < FAILURE_WINDOW]
            if len(self._failures) > 10_000:
                self._failures.clear()
            self._failures[email] = recent if len(recent) >= MAX_FAILURES else recent + [now]
        if len(recent) >= MAX_FAILURES:
            raise RateLimitedError("Too many failed attempts. Try again in 15 minutes.")
        user = self._one("SELECT * FROM users WHERE email = ?", email)
        # Always hash, so the time taken does not reveal which addresses have accounts.
        if not password_matches(password, user["password"] if user else _DUMMY) or not user:
            raise AuthError("The email address or password is wrong.")
        with self._lock:
            self._failures.pop(email, None)
        return user

    def open_session(self, user_id: str) -> str:
        token = secrets.token_urlsafe(32)
        expires = time.time() + self.settings.session_days * 86400
        self._run("INSERT INTO sessions VALUES (?, ?, ?)", self._digest(token), user_id, expires)
        return token

    @staticmethod
    def _digest(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def user_of_session(self, token: Optional[str]) -> dict:
        user = token and self._one(
            "SELECT users.* FROM users JOIN sessions ON user_id = users.id WHERE token = ? AND expires_at > ?",
            self._digest(token), time.time(),
        )  # fmt: skip
        if not user:
            raise AuthError("Sign in to continue.")
        return user

    def close_session(self, token: str) -> None:
        self._run("DELETE FROM sessions WHERE token = ?", self._digest(token))

    def change_password(self, user: dict, current: str, new: str) -> None:
        """Also signs out every session of the account."""
        self.sign_in(user["email"], current)
        self._check_password(new)
        self._run("UPDATE users SET password = ? WHERE id = ?", hash_password(new), user["id"])
        self._run("DELETE FROM sessions WHERE user_id = ?", user["id"])

    def reset_password(self, email: str, new: str) -> None:
        """For the server's administrator: there is no email to send a reset link with."""
        self._check_password(new)
        user = self._one("SELECT id FROM users WHERE email = ?", email.strip().lower())
        if not user:
            raise NotFoundError("There is no account with this email address.")
        self._run("UPDATE users SET password = ? WHERE id = ?", hash_password(new), user["id"])
        self._run("DELETE FROM sessions WHERE user_id = ?", user["id"])

    # -- credentials -------------------------------------------------------

    def save_credential(self, user_id: str, name: str, secret: str, public: dict) -> None:
        """`public` is shown in the interface. `secret` never leaves the server again."""
        self._run(
            "INSERT OR REPLACE INTO credentials VALUES (?, ?, ?, ?)",
            user_id, name, self._cipher.encrypt(secret.encode()), json.dumps(public),
        )  # fmt: skip

    def update_public(self, user_id: str, name: str, **changes) -> None:
        public = {**self.credential(user_id, name)[1], **changes}
        self._run("UPDATE credentials SET public = ? WHERE user_id = ? AND name = ?", json.dumps(public), user_id, name)

    def credential(self, user_id: str, name: str):
        row = self._one("SELECT * FROM credentials WHERE user_id = ? AND name = ?", user_id, name)
        if not row:
            raise NotFoundError(f"{name} is not connected.")
        try:
            return self._cipher.decrypt(row["secret"]).decode(), json.loads(row["public"])
        except InvalidToken:
            raise SDLCError(
                f"The stored key for {name} cannot be read: the server's secret key changed. Connect it again."
            ) from None

    def delete_credential(self, user_id: str, name: str) -> None:
        if not self._run("DELETE FROM credentials WHERE user_id = ? AND name = ?", user_id, name):
            raise NotFoundError(f"{name} is not connected.")

    def credentials(self, user_id: str) -> Dict[str, dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT name, public FROM credentials WHERE user_id = ? ORDER BY name", (user_id,)
            ).fetchall()
        return {row["name"]: json.loads(row["public"]) for row in rows}

    # -- what a user can use -----------------------------------------------

    def settings_for(self, user: dict) -> Settings:
        """The server's settings with this user's own access in place of the server's."""
        update: dict = {"is_owner": bool(user["is_owner"])}
        if not user["is_owner"] and not self.settings.share_server_credentials:
            blank = (
                "openai_api_key",
                "openai_base_url",
                "anthropic_api_key",
                "github_token",
                "jira_url",
                "jira_email",
                "jira_api_token",
                "clickup_token",
                "spannercg_command",
            )
            update.update(dict.fromkeys(blank, ""), enable_pr_creation=False)
        connected = self.credentials(user["id"])
        if "github" in connected:
            # Their own token: opening a pull request with it is their decision.
            update.update(github_token=self.credential(user["id"], "github")[0], enable_pr_creation=True)
        if "jira" in connected:
            secret, public = self.credential(user["id"], "jira")
            update.update(jira_url=public["url"], jira_email=public["email"], jira_api_token=secret)
        if "clickup" in connected:
            update["clickup_token"] = self.credential(user["id"], "clickup")[0]
        update["git_tokens"] = {name[4:]: self.credential(user["id"], name)[0] for name in connected if name.startswith("git:")}
        update["mcp_servers"] = [
            {
                "name": public["name"],
                "url": public["url"],
                "token": self.credential(user["id"], name)[0],
                "tools": [t["name"] for t in public["tools"] if t["enabled"]],
                "allow_private": bool(user["is_owner"]),
            }
            for name, public in connected.items()
            if name.startswith("mcp:")
        ]
        return self.settings.model_copy(update=update)

    def connections(self, user: dict) -> Dict[str, dict]:
        """Model providers this user can run with, by id. Without keys."""
        found = {
            name: {**public, "name": PROVIDERS[name].name}
            for name, public in self.credentials(user["id"]).items()
            if name in PROVIDERS
        }
        settings = self.settings_for(user)
        if settings.anthropic_ready:
            found["server"] = {"name": "This server", "model": settings.anthropic_model, "hint": "Claude, from the server's settings"}
        elif settings.llm_provider != "demo" and (settings.openai_api_key or settings.openai_base_url):
            found["server"] = {"name": "This server", "model": settings.openai_model, "hint": "from .env"}
        return found

    def choose_agent(self, user_id: str, agent: str) -> None:
        """An agent installed on this machine that answers in place of a model key. Empty: none."""
        if agent:
            self.save_credential(user_id, "agent", "", {"id": agent})
        else:
            self._run("DELETE FROM credentials WHERE user_id = ? AND name = 'agent'", user_id)

    def agent(self, user: dict) -> str:
        settings = self.settings_for(user)
        return self.credentials(user["id"]).get("agent", {}).get("id", "") if settings.local_agents and settings.is_owner else ""

    def default_provider(self, user: dict) -> str:
        connected = self.connections(user)
        chosen = self._one("SELECT default_provider FROM users WHERE id = ?", user["id"])["default_provider"]
        return chosen if chosen in connected else next(iter(connected), "demo")

    def set_default_provider(self, user: dict, provider: str) -> None:
        if provider not in self.connections(user):
            raise NotFoundError(f"{provider} is not connected.")
        self._run("UPDATE users SET default_provider = ? WHERE id = ?", provider, user["id"])

    def connection(self, user: dict, provider: Optional[str] = None, model: Optional[str] = None, agents: bool = False) -> Connection:
        """`agents`: the caller can also work with a coding agent on this machine, as `agent:claude`."""
        chosen = self.agent(user) if agents else ""
        if provider and provider.startswith("agent:") or chosen and not provider and not self.connections(user):
            name = (provider or f"agent:{chosen}").split(":", 1)[1]
            if not chosen or name != chosen:
                raise ConflictError("Choose that agent under My agents first.")
            return Connection(f"agent:{name}", "agent", model=CLIENTS[name].name)
        provider = provider or self.default_provider(user)
        if provider == "demo":
            return DEMO
        connected = self.connections(user)
        if provider not in connected:
            raise ConflictError(f"The model provider '{provider}' is not connected. Add it in Settings.")
        model = model or connected[provider]["model"]
        if provider == "server":
            settings = self.settings_for(user)
            if settings.anthropic_ready:
                spec = PROVIDERS["anthropic"]
                return Connection("server", spec.kind, settings.anthropic_api_key, spec.base_url, model, False)
            return Connection("server", "openai", settings.openai_api_key, settings.openai_base_url, model, True)
        secret, public = self.credential(user["id"], provider)
        spec = PROVIDERS[provider]
        return Connection(
            provider, spec.kind, secret, public.get("base_url") or spec.base_url, model, bool(user["is_owner"])
        )

    def user(self, user_id: str) -> dict:
        user = self._one("SELECT * FROM users WHERE id = ?", user_id)
        if not user:
            raise NotFoundError("This account no longer exists.")
        return user


if __name__ == "__main__":  # python -m app.accounts reset-password someone@example.com
    import getpass
    import sys

    from app.config import get_settings

    if len(sys.argv) != 3 or sys.argv[1] != "reset-password":
        sys.exit("Usage: python -m app.accounts reset-password EMAIL")
    try:
        Accounts(get_settings()).reset_password(sys.argv[2], getpass.getpass("New password: "))
    except SDLCError as error:
        sys.exit(str(error))
    print("Password changed.")
