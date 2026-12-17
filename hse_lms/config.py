"""Where credentials and the session come from, and where the session is kept.

Credentials are resolved in this order, first hit wins:

1. arguments passed to ``Lms(username=..., password=...)``;
2. environment: ``HSE_LMS_USERNAME``, ``HSE_LMS_PASSWORD`` or ``HSE_LMS_PASSWORD_FILE`` (Docker/k8s secrets);
3. the OS keyring (service ``hse-lms``, account = username), if the ``keyring`` package finds a backend;
4. ``<config dir>/credentials.json`` with ``{"username": "...", "password": "..."}``, mode 600.

The config dir is ``$HSE_LMS_HOME``, else ``$XDG_CONFIG_HOME/hse-lms``, else ``~/.config/hse-lms``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import httpx
import keyring
import keyring.errors

KEYRING_SERVICE = "hse-lms"
COOKIE_HOSTS = frozenset({"edu.hse.ru", "saml.hse.ru", "lms.hse.ru", "lk.hse.ru", "pmo.hse.ru"})


def config_dir() -> Path:
    """``$HSE_LMS_HOME``, else ``$XDG_CONFIG_HOME/hse-lms``, else ``~/.config/hse-lms``."""
    if os.environ.get("HSE_LMS_HOME"):
        return Path(os.environ["HSE_LMS_HOME"]).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    return (Path(xdg).expanduser() if xdg else Path.home() / ".config") / "hse-lms"


def private_write(path: Path, text: str) -> None:
    """Write a file readable only by the current user (0600) inside a 0700 directory."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    path.chmod(0o600)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        if os.name == "posix" and path.stat().st_mode & 0o077:
            path.chmod(0o600)
        data = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    return data if isinstance(data, dict) else {}


class CredentialProvider:
    """Finds the username and password without ever logging them."""

    def __init__(
        self,
        username: str | None = None,
        password: str | None = None,
        *,
        home: Path | None = None,
        use_keyring: bool = True,
    ) -> None:
        self._username = username
        self._password = password
        self.home = home or config_dir()
        self.use_keyring = use_keyring

    def __repr__(self) -> str:
        return f"CredentialProvider(username={self.username()!r}, home={str(self.home)!r})"

    @property
    def credentials_file(self) -> Path:
        return self.home / "credentials.json"

    @property
    def config_file(self) -> Path:
        return self.home / "config.json"

    def remember_username(self, username: str) -> None:
        """Save the login to ``config.json`` and use it from now on."""
        private_write(self.config_file, json.dumps({"username": username}))
        self._username = username

    def username(self) -> str | None:
        found = (
            self._username
            or os.environ.get("HSE_LMS_USERNAME")
            or _read_json(self.config_file).get("username")
            or _read_json(self.credentials_file).get("username")
        )
        return str(found) if found else None

    def password(self, user: str) -> str | None:
        if self._password:
            return self._password
        if os.environ.get("HSE_LMS_PASSWORD"):
            return os.environ["HSE_LMS_PASSWORD"]
        if os.environ.get("HSE_LMS_PASSWORD_FILE"):
            return Path(os.environ["HSE_LMS_PASSWORD_FILE"]).read_text().rstrip("\r\n") or None
        if self.use_keyring:
            pw = keyring_get(user)
            if pw:
                return pw
        creds = _read_json(self.credentials_file)
        if creds.get("username") in (None, "", user) and creds.get("password"):
            return str(creds["password"])
        return None


def keyring_get(user: str) -> str | None:
    """Password from the OS keyring, or ``None`` when there is none or no keyring backend at all."""
    try:
        return keyring.get_password(KEYRING_SERVICE, user)
    except keyring.errors.KeyringError:  # no backend (headless Linux, containers) or a locked keychain
        return None


def keyring_set(user: str, password: str) -> bool:
    """Store the password in the OS keyring. ``False`` when there is no usable backend."""
    try:
        keyring.set_password(KEYRING_SERVICE, user, password)
    except keyring.errors.KeyringError:
        return False
    return True


def parse_cookie(cookie: str) -> dict[str, str]:
    """``"MoodleSession=abc; x=y"`` or a bare MoodleSession value to ``{name: value}``."""
    cookie = cookie.strip()
    if "=" not in cookie:
        return {"MoodleSession": cookie} if cookie else {}
    out = {}
    for part in cookie.split(";"):
        if "=" in part:
            name, value = part.strip().split("=", 1)
            if name:
                out[name] = value
    return out


class SessionStore:
    """Cookie jar of the HSE sites on disk (mode 600). ``path=None`` keeps it in memory only."""

    def __init__(self, path: Path | None) -> None:
        self.path = path

    def load(self, jar: httpx.Cookies) -> bool:
        if not self.path or not self.path.exists():
            return False
        for c in json.loads(self.path.read_text()):
            if c.get("domain") in COOKIE_HOSTS:
                jar.set(c["name"], c["value"], domain=c["domain"], path=c.get("path", "/"))
        return True

    def save(self, jar: httpx.Cookies) -> None:
        if not self.path:
            return
        keep = [
            {"name": c.name, "value": c.value, "domain": c.domain.lstrip("."), "path": c.path}
            for c in jar.jar
            if c.domain.lstrip(".") in COOKIE_HOSTS
        ]
        private_write(self.path, json.dumps(keep, indent=1))
