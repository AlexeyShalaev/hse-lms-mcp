"""Service desk (pmo.hse.ru): SSO login, requests, comments, desks, request types and fields; CLI and MCP."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from hse_lms import Lms, LmsError, ServiceDesk, SessionExpiredError, cli
from hse_lms.mcp_server import build_server
from tests.unit.fake_pmo import FakePmo, make_desk

pytestmark = pytest.mark.unit


def test__login__sso__lands_on_portal_page() -> None:
    # Arrange
    fake = FakePmo(sso_alive=True)
    desk = make_desk(fake)

    # Act
    reqs = desk.requests()

    # Assert
    assert [r.key for r in reqs] == ["ITSUPP-1", "DOOP-2", "REQUEST-3"]
    assert fake.password_posts == 0
    assert ("GET", "pmo.hse.ru", "/servicedesk/customer/portals") in fake.log
    assert desk.user == "student@edu.hse.ru"
    assert "student@edu.hse.ru" in repr(desk)


def test__login__sso_dead__password_once() -> None:
    fake = FakePmo()
    assert make_desk(fake, username="s@edu.hse.ru", password="right").login() == "password"
    assert fake.password_posts == 1


def test__login__sso_dead_no_credentials__session_expired(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("HSE_LMS_USERNAME", "HSE_LMS_PASSWORD", "HSE_LMS_PASSWORD_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))
    with pytest.raises(SessionExpiredError):
        make_desk(FakePmo()).desks()


def test__default_lms_created(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))
    assert isinstance(ServiceDesk(session_file=None, use_keyring=False).lms, Lms)


def test__requests__fields_flattened_and_dates() -> None:
    # Act
    first, second, third = make_desk(FakePmo(pmo_alive=True, landed=True)).requests()

    # Assert
    assert first.summary == "Cannot upload"
    assert first.status == "Выполнено"
    assert first.status_date is None
    assert first.created is not None
    assert (first.created.year, first.created.hour) == (2023, 10)
    assert first.fields == {"Тема": "Cannot upload", "Формат": "PDF / A4", "Список": "a, b, 3"}
    assert first.url == "https://pmo.hse.ru/servicedesk/customer/portal/81/ITSUPP-1"
    assert "student@edu.hse.ru" not in first.model_dump_json()
    assert (second.key, second.status, second.created, second.request_type) == ("DOOP-2", None, None, None)
    assert (third.summary, third.request_type) == ("Выписка из зачетки", "Выписка из зачетки")


def test__requests__paginated_and_limited() -> None:
    fake = FakePmo(pmo_alive=True, landed=True, page_size=1)
    desk = make_desk(fake)
    assert len(desk.requests()) == 3
    assert len(desk.requests(limit=1)) == 1


def test__requests__search_and_params() -> None:
    # Arrange
    fake = FakePmo(pmo_alive=True, landed=True)

    # Act
    found = make_desk(fake).requests(status="OPEN_REQUESTS", search="second")

    # Assert
    assert [r.key for r in found] == ["DOOP-2"]


@pytest.mark.parametrize(("kwargs", "message"), [({"status": "x"}, "status"), ({"ownership": "x"}, "ownership")])
def test__requests__bad_filters(kwargs: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make_desk(FakePmo(pmo_alive=True, landed=True)).requests(**kwargs)


def test__request__with_comments() -> None:
    detail = make_desk(FakePmo(pmo_alive=True, landed=True)).request(" itsupp-1 ")
    assert detail.key == "ITSUPP-1"
    assert [(c.author, c.body) for c in detail.comments] == [("Test Student", "Please help"), ("Support", "Fixed")]


@pytest.mark.parametrize("key", ["../x", "A B"])
def test__request__bad_key(key: str) -> None:
    with pytest.raises(ValueError, match="bad request key"):
        make_desk(FakePmo(pmo_alive=True, landed=True)).request(key)


def test__desks_types_fields() -> None:
    # Arrange
    desk = make_desk(FakePmo(pmo_alive=True, landed=True))

    # Act
    desks = desk.desks()
    types = desk.request_types(186)
    dorm = desk.request_types("186", search="ОБЩЕЖИТ")
    fields = desk.request_type_fields(186, 4012)

    # Assert
    assert [(d.id, d.name, d.url) for d in desks] == [("186", "EXTRA", "https://pmo.hse.ru/p/186")]
    assert [t.id for t in types] == ["3124", "4012"]
    assert [t.name for t in dorm] == ["Получение места в общежитии"]
    assert [(f.id, f.required, [o.label for o in f.options], f.type) for f in fields] == [
        ("customfield_17102", True, ["Москва", "СПб"], "option"),
        ("description", False, [], None),
    ]


@pytest.mark.parametrize(
    ("path", "message"),
    [
        ("/rest/servicedeskapi/missing", "not found"),
        ("/rest/servicedeskapi/broken", "not JSON"),
        ("/rest/servicedeskapi/forbidden", "HTTP 403"),
    ],
)
def test__get__errors(path: str, message: str) -> None:
    with pytest.raises(LmsError, match=message):
        make_desk(FakePmo(pmo_alive=True, landed=True)).get(path)


def test__get__rate_limited_while_logged_in() -> None:
    with pytest.raises(LmsError, match="rate limit"):
        make_desk(FakePmo(pmo_alive=True, landed=True, limit_hits=1)).desks()


def test__get__other_host_refused() -> None:
    with pytest.raises(Exception, match="evil"):
        make_desk(FakePmo(pmo_alive=True, landed=True)).get("https://evil.example/rest")


# ---------------------------------------------------------------- CLI


@pytest.fixture
def cli_fake(monkeypatch: pytest.MonkeyPatch) -> FakePmo:
    fake = FakePmo(pmo_alive=True, landed=True)

    def factory(**kwargs: Any) -> Lms:
        kwargs["session_file"] = None
        return Lms(transport=fake.transport(), min_interval=0, use_keyring=False, **kwargs)

    monkeypatch.setattr(cli, "Lms", factory)
    return fake


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["desk", "requests"], "ITSUPP-1         16.01.2023 Выполнено      Cannot upload"),
        (["--json", "desk", "requests", "--status", "OPEN_REQUESTS"], '"key": "DOOP-2"'),
        (["desk", "request", "ITSUPP-1"], '"Fixed"'),
        (["desk", "desks"], "186  EXTRA"),
        (["--json", "desk", "desks"], '"key": "EXTRA"'),
        (["desk", "types", "186", "--search", "стипенд"], "4012  Социальная стипендия"),
        (["--json", "desk", "types", "186"], '"3124"'),
        (["desk", "fields", "186", "4012"], '"Москва"'),
    ],
)
def test__cli__desk(cli_fake: FakePmo, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str) -> None:
    cli.main(argv)
    assert expected in capsys.readouterr().out


# ---------------------------------------------------------------- MCP


def test__mcp__servicedesk_tools_read_only_and_work() -> None:
    # Arrange
    server = build_server(lms=make_desk(FakePmo(pmo_alive=True, landed=True)).lms)

    # Act
    tools = {t.name: t for t in asyncio.run(server.list_tools()) if t.name.startswith("servicedesk_")}
    calls = {
        "servicedesk_list_requests": {},
        "servicedesk_get_request": {"key": "ITSUPP-1"},
        "servicedesk_list_desks": {},
        "servicedesk_list_request_types": {"service_desk_id": 186},
        "servicedesk_get_request_type_fields": {"service_desk_id": 186, "request_type_id": 4012},
    }
    out = {name: asyncio.run(server.call_tool(name, args)).content[0].text for name, args in calls.items()}

    # Assert
    assert set(tools) == set(calls)
    assert all(t.annotations.read_only_hint is True for t in tools.values())
    assert "Cannot upload" in out["servicedesk_list_requests"]
    assert "Support" in out["servicedesk_get_request"]
    assert "EXTRA" in out["servicedesk_list_desks"]
    assert "общежитии" in out["servicedesk_list_request_types"]
    assert "Москва" in out["servicedesk_get_request_type_fields"]
    assert json.loads(out["servicedesk_get_request"])["key"] == "ITSUPP-1"
