"""Credentials, cookies and the config dir."""

from __future__ import annotations

from pathlib import Path

import keyring.errors
import pytest

from hse_lms import config
from hse_lms.config import CredentialProvider, config_dir, parse_cookie, private_write

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HSE_LMS_USERNAME", "HSE_LMS_PASSWORD", "HSE_LMS_PASSWORD_FILE", "HSE_LMS_HOME", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("cookie", "expected"),
    [
        ("abc", {"MoodleSession": "abc"}),
        ("MoodleSession=abc; MOODLEID1_=x", {"MoodleSession": "abc", "MOODLEID1_": "x"}),
        ("  ", {}),
        ("=x; a=b", {"a": "b"}),
    ],
)
def test__parse_cookie__formats__parsed(cookie: str, expected: dict[str, str]) -> None:
    assert parse_cookie(cookie) == expected


def test__config_dir__env_overrides__applied(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Arrange / Act / Assert
    assert config_dir() == Path.home() / ".config" / "hse-lms"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config_dir() == tmp_path / "hse-lms"
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path / "x"))
    assert config_dir() == tmp_path / "x"


def test__private_write__new_file__mode_600(tmp_path: Path) -> None:
    # Act
    private_write(tmp_path / "d" / "f.json", "{}")

    # Assert
    assert (tmp_path / "d" / "f.json").stat().st_mode & 0o777 == 0o600


def test__credentials__file_then_env_then_arguments__first_hit_wins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange
    (tmp_path / "credentials.json").write_text('{"username": "file-user", "password": "file-pw"}')
    (tmp_path / "credentials.json").chmod(0o644)
    prov = CredentialProvider(home=tmp_path, use_keyring=False)

    # Act / Assert
    assert (prov.username(), prov.password("file-user")) == ("file-user", "file-pw")
    assert (tmp_path / "credentials.json").stat().st_mode & 0o777 == 0o600
    assert prov.password("someone-else") is None
    monkeypatch.setenv("HSE_LMS_USERNAME", "env-user")
    monkeypatch.setenv("HSE_LMS_PASSWORD", "env-pw")
    assert (prov.username(), prov.password("env-user")) == ("env-user", "env-pw")
    explicit = CredentialProvider("arg-user", "arg-pw", home=tmp_path, use_keyring=False)
    assert (explicit.username(), explicit.password("arg-user")) == ("arg-user", "arg-pw")
    assert "arg-pw" not in repr(explicit)


def test__credentials__password_file__read_without_newline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Arrange
    secret = tmp_path / "pw"
    secret.write_text("from-file\n")
    monkeypatch.setenv("HSE_LMS_PASSWORD_FILE", str(secret))

    # Act / Assert
    assert CredentialProvider(home=tmp_path, use_keyring=False).password("u") == "from-file"


def test__credentials__keyring__used_before_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Arrange
    monkeypatch.setattr(config.keyring, "get_password", lambda service, user: f"{service}:{user}")

    # Act / Assert
    assert CredentialProvider(home=tmp_path).password("u") == "hse-lms:u"


def test__keyring__no_backend__treated_as_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    def broken(*args: object) -> None:
        raise keyring.errors.NoKeyringError

    monkeypatch.setattr(config.keyring, "get_password", broken)
    monkeypatch.setattr(config.keyring, "set_password", broken)

    # Act / Assert
    assert config.keyring_get("u") is None
    assert config.keyring_set("u", "p") is False


def test__keyring__backend_present__stores_password(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    stored: dict[str, str] = {}
    monkeypatch.setattr(config.keyring, "set_password", lambda service, user, pw: stored.update({user: pw}))

    # Act / Assert
    assert config.keyring_set("u", "p") is True
    assert stored == {"u": "p"}


def test__remember_username__saved_and_used(tmp_path: Path) -> None:
    # Arrange
    prov = CredentialProvider(home=tmp_path, use_keyring=False)

    # Act
    prov.remember_username("me@example.org")

    # Assert
    assert CredentialProvider(home=tmp_path, use_keyring=False).username() == "me@example.org"
