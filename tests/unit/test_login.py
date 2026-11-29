"""Login chain: live session, SSO renewal, password, and the refusals around them."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from hse_lms import LoginError, SessionExpiredError, UnsafeRedirectError
from tests.unit.fake_lms import ROUTES, FakeLms, make_lms

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("HSE_LMS_USERNAME", "HSE_LMS_PASSWORD", "HSE_LMS_PASSWORD_FILE", "HSE_LMS_COOKIE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))


def test__login__live_session__reuses_it_without_password() -> None:
    # Arrange
    fake = FakeLms(moodle_alive=True)
    lms = make_lms(fake, cookie="MoodleSession=abc")

    # Act
    info = lms.login()

    # Assert
    assert (info.login_path, info.userid) == ("session", 7)
    assert fake.password_posts == 0


def test__login__dead_session_and_live_sso__renews_without_password() -> None:
    # Arrange
    fake = FakeLms(moodle_alive=False, sso_alive=True)

    # Act
    info = make_lms(fake).login()

    # Assert
    assert info.login_path == "sso"
    assert fake.password_posts == 0


def test__login__no_sso_and_right_password__logs_in_with_password() -> None:
    # Arrange
    fake = FakeLms(moodle_alive=False)

    # Act
    info = make_lms(fake, username="u@example.org", password="right").login()

    # Assert
    assert info.login_path == "password"
    assert fake.password_posts == 1


def test__login__password_prompt__used_when_nothing_is_stored() -> None:
    # Arrange
    fake = FakeLms(moodle_alive=False)
    lms = make_lms(fake, username="u@example.org")

    # Act
    info = lms.login(password_prompt=lambda user: "right")

    # Assert
    assert info.login_path == "password"


def test__login__wrong_password__tried_once_per_process() -> None:
    # Arrange
    fake = FakeLms(moodle_alive=False)
    lms = make_lms(fake, username="u@example.org", password="wrong")

    # Act / Assert
    with pytest.raises(LoginError, match="Invalid username"):
        lms.login()
    with pytest.raises(LoginError, match="not retrying"):
        lms.login()
    assert fake.password_posts == 1


def test__login__no_credentials__raises_session_expired() -> None:
    with pytest.raises(SessionExpiredError, match="no credentials"):
        make_lms(FakeLms(moodle_alive=False)).login()


def test__login__password_disallowed__never_posts_password() -> None:
    # Arrange
    fake = FakeLms(moodle_alive=False)

    # Act / Assert
    with pytest.raises(SessionExpiredError):
        make_lms(fake, username="u", password="right", allow_password=False).login()
    assert fake.password_posts == 0


def test__login__unknown_keycloak_page__raises_login_error(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    otp_page = lambda fake, req: httpx.Response(200, text="<title>OTP</title>")  # noqa: E731
    monkeypatch.setitem(ROUTES, ("saml.hse.ru", "/realms/hse/protocol/openid-connect/auth"), otp_page)

    # Act / Assert
    with pytest.raises(LoginError, match="second factor"):
        make_lms(FakeLms(moodle_alive=False), username="u", password="right").login()


def test__session__expires_mid_call__logs_in_again_and_retries() -> None:
    # Arrange
    fake = FakeLms(moodle_alive=True, sso_alive=True, expire_after_first_ajax=True)
    lms = make_lms(fake)

    # Act
    courses = lms.courses()

    # Assert
    assert [c.id for c in courses] == [10, 11]
    assert lms.login_path == "sso"


def test__session_file__after_login__is_private_and_holds_the_session(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "session.json"
    lms = make_lms(FakeLms(moodle_alive=False, sso_alive=True), session_file=path)

    # Act
    lms.login()

    # Assert
    assert path.stat().st_mode & 0o777 == 0o600
    assert "MoodleSession" in {c["name"] for c in json.loads(path.read_text())}


def test__session_file__saved_earlier__is_loaded_by_a_new_client(tmp_path: Path) -> None:
    # Arrange
    path = tmp_path / "session.json"
    path.write_text(
        json.dumps(
            [
                {"name": "MoodleSession", "value": "old", "domain": "edu.hse.ru", "path": "/"},
                {"name": "x", "value": "y", "domain": "example.org"},
            ]
        )
    )

    # Act
    lms = make_lms(FakeLms(), session_file=path)

    # Assert
    assert lms.http.cookies.get("MoodleSession", domain="edu.hse.ru") == "old"
    assert lms.http.cookies.get("x") is None


def test__get__redirect_to_other_port__is_refused() -> None:
    with pytest.raises(UnsafeRedirectError, match="8080"):
        make_lms(FakeLms()).get("/evil")


def test__get__foreign_host__is_refused() -> None:
    with pytest.raises(UnsafeRedirectError):
        make_lms(FakeLms()).get("https://example.com/")


def test__repr__never_shows_secrets() -> None:
    # Arrange
    lms = make_lms(FakeLms(), username="u", password="s3cret")

    # Act / Assert
    assert "s3cret" not in repr(lms)
    assert "s3cret" not in repr(lms.creds)
