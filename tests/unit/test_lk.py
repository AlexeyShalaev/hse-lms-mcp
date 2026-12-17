"""Personal cabinet (lk.hse.ru): SSO token, profile, timetable, grants, notifications, claims; CLI and MCP."""

from __future__ import annotations

import asyncio
import json
import stat
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from hse_lms import Lk, Lms, LmsError, LoginError, SessionExpiredError, cli
from hse_lms.lk import _claims
from hse_lms.mcp_server import build_server
from tests.unit.fake_lk import D0, EMAIL, FakeLk, jwt, make_lk

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------- session


def test__login__sso__token_from_landing_page() -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    lk = make_lk(fake)

    # Act
    grants = lk.grants()

    # Assert
    assert grants[0].name == "Академическая стипендия"
    assert fake.password_posts == 0
    assert fake.lk_logins == 1
    assert lk.email == EMAIL
    assert repr(lk) == f"Lk(email={EMAIL!r})"


def test__login__sso_dead__password_once() -> None:
    fake = FakeLk()
    assert make_lk(fake, username="s@edu.hse.ru", password="right").login() == "password"
    assert fake.password_posts == 1


def test__login__no_credentials__session_expired(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("HSE_LMS_USERNAME", "HSE_LMS_PASSWORD", "HSE_LMS_PASSWORD_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))
    with pytest.raises(SessionExpiredError):
        make_lk(FakeLk()).grants()


def test__token_file__saved_600_and_reused(tmp_path: Path) -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    session = tmp_path / "session.json"

    # Act
    make_lk(fake, session_file=session).grants()
    again = make_lk(fake, session_file=session)
    again.grants()

    # Assert
    token_file = tmp_path / "lk.json"
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert fake.lk_logins == 1
    assert again.email == EMAIL


def test__token_file__stale_token_ignored(tmp_path: Path) -> None:
    (tmp_path / "lk.json").write_text(json.dumps({"access_token": jwt(ttl=-10)}))
    fake = FakeLk(sso_alive=True)
    make_lk(fake, session_file=tmp_path / "session.json").grants()
    assert fake.lk_logins == 1


def test__token__rejected__new_one_via_sso_once() -> None:
    # Arrange: a token the server does not know (revoked)
    fake = FakeLk(sso_alive=True)
    lms = Lms(transport=fake.transport(), min_interval=0, session_file=None, use_keyring=False)
    lk = Lk(lms, token=f" {jwt()} ")

    # Act
    lk.grants()

    # Assert
    assert fake.lk_logins == 1


def test__default_lms_created(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))
    lk = Lk(session_file=None, use_keyring=False)
    assert isinstance(lk.lms, Lms)
    assert lk.email is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"land_path": "/"}, "unexpected landing page"),
        ({"land_html": "<html>no token</html>"}, "no access token"),
    ],
)
def test__login__bad_landing__login_error(change: dict[str, Any], message: str) -> None:
    fake = FakeLk(sso_alive=True, **change)
    with pytest.raises(LoginError, match=message):
        make_lk(fake).login()


def test__claims__garbage_token() -> None:
    assert _claims("not-a-jwt") == {}
    assert _claims("a.!!!.c") == {}
    assert _claims("a.WzFd.c") == {}  # payload is a list


# ---------------------------------------------------------------- reading


def test__profile__harmless_fields_and_programs() -> None:
    # Act
    p = make_lk(FakeLk(sso_alive=True)).profile()

    # Assert
    assert p.name == "Студентов Тест"
    assert p.email == EMAIL
    assert p.roles == ["dpo", "stud"]
    assert "+7" not in p.model_dump_json()
    current, past = p.programs
    assert (current.group, current.gpa, current.place, current.campus) == ("МТСТ261", "8.5", "3 / 40", "Москва")
    assert (past.course, past.place, past.status) == (None, "7", "Выпуск")


def test__schedule__weeks_joined_filtered_sorted() -> None:
    # Act
    lessons = make_lk(FakeLk(sso_alive=True)).schedule(D0, days=14)

    # Assert
    assert [(x.day.day, x.begin, x.name) for x in lessons] == [
        (17, "19:40", "Seminar"),
        (19, "11:10", "Formal methods"),
        (19, "13:00", "Formal methods"),
        (26, "11:10", "Formal methods"),
    ]
    assert lessons[1].links == ["Zoom: https://z.example/1"]
    assert (lessons[0].room, lessons[0].lecturer, lessons[0].stream) == ("D510", "Иванов Иван Иванович", "СПИ 1 курс")


def test__schedule__defaults_and_clamp() -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    lk = make_lk(fake)

    # Act
    lk.schedule(days=0)
    lk.schedule(D0, days=1000)

    # Assert
    calls = [p for _, h, p in fake.log if h == "lk.hse.ru" and p == "/api/get-myschedule"]
    assert len(calls) == 1 + 9  # one week, then 62 days in 7-day steps


def test__grants() -> None:
    (g,) = make_lk(FakeLk(sso_alive=True)).grants()
    assert (g.order, g.expires) == ("Приказ 1 от 01.09.2026", date(2027, 1, 1))


def test__notifications__text_links_unread() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    all_ = lk.notifications()
    unread = lk.notifications(unread_only=True)
    two = lk.notifications(limit=2)

    # Assert
    first, plain, old = all_.items
    assert (all_.total, all_.unread) == (3, 1)
    assert first.text == "Изменился статус заявки №2514837."
    assert first.links == ["https://bpm.hse.ru/Runtime/Form/X/?RequestGUID=g"]
    assert (first.important, first.read, first.day) == (True, False, date(2026, 12, 1))
    assert (plain.text, plain.day) == ("just text & more", None)
    assert old.text == ""
    assert [n.id for n in unread.items] == [3]
    assert len(two.items) == 2


def test__news__entities_decoded_and_limited() -> None:
    news = make_lk(FakeLk(sso_alive=True)).news()
    assert news[0].title == "«Научная инициатива»"
    assert news[0].day == date(2026, 12, 16)
    assert news[1].url is None
    assert make_lk(FakeLk(sso_alive=True)).news(limit=1)[0].url == "https://www.hse.ru/news/1.html"


def test__claims__own_username_system_and_extra() -> None:
    # Act
    bpm, pmo = make_lk(FakeLk(sso_alive=True)).claims()

    # Assert
    assert (bpm.number, bpm.state, bpm.active, bpm.system) == ("2514837", "Удалено", False, "bpm.hse.ru")
    assert bpm.url == "https://bpm.hse.ru/Runtime/Runtime/Form/ARMY__f__RequestByStudentView/?RequestGUID=g"
    assert bpm.created is not None
    assert bpm.updated is None
    assert bpm.executor is None
    assert bpm.extra == {"priority": "high"}
    assert (pmo.title, pmo.active, pmo.system) == ("Выписка", True, "pmo.hse.ru")


def test__tasks__other_shape() -> None:
    (t,) = make_lk(FakeLk(sso_alive=True)).tasks(limit=1)
    assert (t.number, t.title, t.active, t.system, t.extra) == ("5", "Согласовать", True, None, {"step": "2"})


def test__claims__token_without_email__error() -> None:
    with pytest.raises(LmsError, match="no e-mail"):
        make_lk(FakeLk(sso_alive=True, token_email=None)).claims()


def test__sections__pages_only_dpo_hidden() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    pages = lk.sections()
    everything = lk.sections(include_dpo=True)

    # Assert
    assert [(s.id, s.name, s.in_menu) for s in pages] == [(1, "Главная", True), (29, "Расписание", True)]
    assert pages[0].widgets == ["Баннер", "elk.main.schedule"]
    assert [s.id for s in everything] == [1, 29, 529]


@pytest.mark.parametrize(
    ("path", "message"),
    [("nope", "not found"), ("boom", "HTTP 500"), ("broken", "did not return JSON")],
)
def test__get__errors(path: str, message: str) -> None:
    with pytest.raises(LmsError, match=message):
        make_lk(FakeLk(sso_alive=True)).get(path)


# ---------------------------------------------------------------- CLI


@pytest.fixture
def cli_fake(monkeypatch: pytest.MonkeyPatch) -> FakeLk:
    fake = FakeLk(sso_alive=True)

    def factory(**kwargs: Any) -> Lms:
        kwargs["session_file"] = None
        return Lms(transport=fake.transport(), min_interval=0, use_keyring=False, **kwargs)

    monkeypatch.setattr(cli, "Lms", factory)
    return fake


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["lk", "profile"], '"group": "МТСТ261"'),
        (["lk", "schedule", "--from", "2026-12-17", "--days", "3"], "Sat 19.12 11:10-12:30 | D510   | Лекция"),
        (["--json", "lk", "schedule", "--from", "2026-12-17"], '"name": "Seminar"'),
        (["lk", "grants"], "Академическая стипендия"),
        (["lk", "notifications", "--unread"], '"total": 1'),
        (["lk", "news", "--limit", "1"], "2026-12-16 «Научная инициатива»"),
        (["--json", "lk", "news"], '"title": "Second"'),
        (["lk", "claims"], "2514837    26.08.2026 Удалено      bpm.hse.ru"),
        (["--json", "lk", "tasks"], '"number": "5"'),
        (["lk", "sections"], "   29  Расписание  (schedule)"),
        (["--json", "lk", "sections", "--all"], '"Корзина"'),
    ],
)
def test__cli__lk(cli_fake: FakeLk, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str) -> None:
    cli.main(argv)
    assert expected in capsys.readouterr().out


# ---------------------------------------------------------------- MCP


def test__mcp__lk_tools_read_only_and_work() -> None:
    # Arrange
    server = build_server(lms=make_lk(FakeLk(sso_alive=True)).lms)

    # Act
    tools = {t.name: t for t in asyncio.run(server.list_tools()) if t.name.startswith("lk_")}
    calls: dict[str, dict[str, Any]] = {
        "lk_get_profile": {},
        "lk_get_schedule": {"start": "2026-12-17", "days": 3},
        "lk_list_grants": {},
        "lk_list_notifications": {"unread_only": True},
        "lk_list_news": {"limit": 1},
        "lk_list_claims": {},
        "lk_list_tasks": {},
        "lk_list_sections": {},
    }
    out = {
        name: "\n".join(c.text for c in asyncio.run(server.call_tool(name, args)).content)
        for name, args in calls.items()
    }

    # Assert
    assert set(tools) == set(calls)
    assert all(t.annotations.read_only_hint is True for t in tools.values())
    assert "МТСТ261" in out["lk_get_profile"]
    assert "Formal methods" in out["lk_get_schedule"]
    assert "Академическая" in out["lk_list_grants"]
    assert "2514837" in out["lk_list_notifications"]
    assert "Научная" in out["lk_list_news"]
    assert "bpm.hse.ru" in out["lk_list_claims"]
    assert "Согласовать" in out["lk_list_tasks"]
    assert "Расписание" in out["lk_list_sections"]
