"""Service desk (pmo.hse.ru): SSO login, reading, writes with dry_run (create, comment, attach, transition,
approval); CLI and MCP."""

from __future__ import annotations

import asyncio
import base64
import io
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from hse_lms import Lms, LmsError, SdCall, ServiceDesk, SessionExpiredError, cli
from hse_lms.mcp_server import build_server
from tests.unit.fake_pmo import FakePmo, make_desk

API = "/rest/servicedeskapi"


def live() -> FakePmo:
    return FakePmo(pmo_alive=True, landed=True)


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


# ---------------------------------------------------------------- writing

FULL_VALUES: dict[str, Any] = {
    "summary": "Нужна справка",
    "кампус": "Пермь",
    "Документы": ["паспорт", "102"],
    "customfield_3": "Покровка / R",
    "Дата": "2026-12-01",
    "Когда": "2026-12-18T10:00",
    "Сумма": "1,5",
    "Метки": ["a", "b"],
    "Куратор": "boss",
    "Наблюдатели": "watcher",
    "Компоненты": ["Общежития"],
    "customfield_10": "",
}
FULL_BODY = {
    "summary": "Нужна справка",
    "customfield_1": {"id": "101"},
    "customfield_2": [{"id": "100"}, {"id": "102"}],
    "customfield_3": {"id": "1", "child": {"id": "11"}},
    "customfield_4": "2026-12-01",
    "customfield_5": "2026-12-18T10:00:00.000+0300",
    "customfield_6": 1.5,
    "labels": ["a", "b"],
    "customfield_7": {"name": "boss"},
    "customfield_8": [{"name": "watcher"}],
    "components": [{"name": "Общежития"}],
}


def test__create__dry_run__exact_body_and_nothing_sent(tmp_path: Path) -> None:
    # Arrange
    fake = live()
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"%PDF-1.4")

    # Act
    plan = make_desk(fake).create_request("186", 5000, FULL_VALUES, [scan], dry_run=True)

    # Assert
    assert fake.posted == []
    assert plan.sent is False
    assert [(c.method, c.path, c.files) for c in plan.calls] == [
        ("POST", f"{API}/servicedesk/186/attachTemporaryFile", ["scan.pdf"]),
        ("POST", f"{API}/request", []),
    ]
    assert plan.calls[1].json_body == {
        "serviceDeskId": "186",
        "requestTypeId": "5000",
        "requestFieldValues": {**FULL_BODY, "attachment": ["<temporary id of scan.pdf>"]},
    }
    assert "Кампус: Пермь" in plan.summary
    assert "Корпус: Покровка / R" in plan.summary
    assert "file: scan.pdf" in plan.summary
    assert [w.split(":")[0] for w in plan.warnings] == ["Скан"]


def test__create__sent__upload_then_request_with_temporary_ids() -> None:
    # Arrange
    fake = live()

    # Act
    done = make_desk(fake).create_request(186, 5000, FULL_VALUES, [("a.pdf", b"1"), ("b.png", b"2")])

    # Assert
    assert (done.sent, done.key, done.url) == (
        True,
        "EXTRA-9",
        "https://pmo.hse.ru/servicedesk/customer/portal/186/EXTRA-9",
    )
    assert fake.posted[0] == ("/servicedesk/186/attachTemporaryFile", ["a.pdf", "b.png"])
    assert fake.posted[1][0] == "/request"
    assert fake.posted[1][1]["requestFieldValues"]["attachment"] == ["temp0", "temp1"]
    assert len(fake.posted) == 2


def test__create__form_without_attachment_field__attached_after_creation() -> None:
    # Arrange
    fake = live()

    # Act
    done = make_desk(fake).create_request(186, 4012, {"Кампус": "1", "Описание": "text"}, [("a.pdf", b"1")])

    # Assert
    assert [p for p, _ in fake.posted] == [
        "/servicedesk/186/attachTemporaryFile",
        "/request",
        "/request/EXTRA-9/attachment",
    ]
    assert fake.posted[1][1]["requestFieldValues"] == {"customfield_17102": {"id": "1"}, "description": "text"}
    assert fake.posted[2][1] == {"temporaryAttachmentIds": ["temp0"], "public": True}
    assert done.calls[-1].path == f"{API}/request/EXTRA-9/attachment"


def test__create__no_files__one_call() -> None:
    fake = live()
    plan = make_desk(fake).create_request(186, 4012, {"customfield_17102": {"id": "2"}}, dry_run=True)
    assert [c.path for c in plan.calls] == [f"{API}/request"]
    make_desk(fake).create_request(186, 4012, {"customfield_17102": "СПб"})
    assert fake.posted == [("/request", plan.calls[0].json_body)]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"Нет такого": "x"}, "no field 'Нет такого'"),
        ({"Тема": "x"}, "matches several fields"),
        ({"кампус": "Тверь"}, "Кампус: 'Тверь' is not an allowed value; allowed: Москва; Пермь"),
        ({"кампус": None}, "required fields are empty: Кампус$"),
        ({"кампус": ["Москва", "Пермь"]}, "takes one value"),
        ({"Вложения": "x"}, "pass files separately"),
        ({"Сумма": "много"}, "expected a number"),
        ({"Сумма": True}, "expected a number"),
        ({"Дата": "01.12.2026"}, "expected a date YYYY-MM-DD"),
        ({"Когда": "завтра"}, "expected a date and time"),
        ({"Куратор": {"name": "x"}}, "expected text"),
        ({"customfield_3": "Мясницкая / R"}, "not an allowed value"),
        ({"customfield_1": "Москва"}, "given twice"),
    ],
)
def test__create__checked_before_sending(change: dict[str, Any], message: str) -> None:
    # Arrange
    fake = live()
    values = {**FULL_VALUES, **change}

    # Act / Assert
    with pytest.raises(ValueError, match=message):
        make_desk(fake).create_request(186, 5000, values, [("a.pdf", b"1")])
    assert fake.posted == []


def test__create__values_of_other_shapes() -> None:
    # Act
    plan = make_desk(live()).create_request(
        186,
        5000,
        {
            "summary": 42,
            "Кампус": {"id": "100"},
            "Документы": "ИНН",
            "Корпус": ["Мясницкая"],
            "Дата": date(2026, 1, 2),
            "Когда": "2026-12-18T10:00:00Z",
            "Сумма": 3,
        },
        [("a.pdf", b"1")],
        dry_run=True,
    )

    # Assert
    got = plan.calls[1].json_body["requestFieldValues"]
    assert got["summary"] == "42"
    assert got["customfield_1"] == {"id": "100"}
    assert got["customfield_2"] == [{"id": "102"}]
    assert got["customfield_3"] == {"id": "2"}
    assert got["customfield_4"] == "2026-01-02"
    assert got["customfield_5"] == "2026-12-18T10:00:00.000+0000"
    assert got["customfield_6"] == 3


def test__create__required_files_missing() -> None:
    with pytest.raises(ValueError, match="requires files"):
        make_desk(live()).create_request(186, 5000, FULL_VALUES)


def test__create__jira_refuses__its_words_shown() -> None:
    # Arrange
    fake = live()
    fake.refuse = {"errorMessage": "Поле обязательно", "errors": {"customfield_1": "bad"}, "errorMessages": ["more"]}

    # Act / Assert
    with pytest.raises(LmsError, match="HTTP 400: Поле обязательно; customfield_1: bad; more"):
        make_desk(fake).create_request(186, 4012, {"Кампус": "1"})


def test__create__upload_lost__refused_before_creating() -> None:
    fake = live()
    fake.uploads_lost = True
    with pytest.raises(LmsError, match="returned 0 of 1 files"):
        make_desk(fake).create_request(186, 4012, {"Кампус": "1"}, [("a.pdf", b"1")])
    assert [p for p, _ in fake.posted] == ["/servicedesk/186/attachTemporaryFile"]


def test__create__no_key_in_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    desk = make_desk(live())
    monkeypatch.setattr(desk, "_write", lambda call, files=None: None)
    with pytest.raises(LmsError, match="did not return the key"):
        desk.create_request(186, 4012, {"Кампус": "1"})


def test__comment__dry_run_then_sent() -> None:
    # Arrange
    fake = live()
    desk = make_desk(fake)

    # Act
    plan = desk.comment("itsupp-1", "  Спасибо  ", dry_run=True)
    done = desk.comment("ITSUPP-1", "Спасибо")

    # Assert
    assert plan.calls[0].json_body == {"body": "Спасибо", "public": True}
    assert (plan.sent, done.sent, plan.key) == (False, True, "ITSUPP-1")
    assert fake.posted == [("/request/ITSUPP-1/comment", {"body": "Спасибо", "public": True})]


@pytest.mark.parametrize(
    ("key", "text", "error"), [("ITSUPP-1", " ", ValueError), ("NOPE-1", "x", LmsError), ("", "x", ValueError)]
)
def test__comment__refused(key: str, text: str, error: type[Exception]) -> None:
    with pytest.raises(error):
        make_desk(live()).comment(key, text)


def test__attach__with_comment() -> None:
    # Arrange
    fake = live()
    desk = make_desk(fake)

    # Act
    plan = desk.attach("ITSUPP-1", [("a.pdf", b"1")], comment="см. файл", dry_run=True)
    desk.attach("ITSUPP-1", [("a.pdf", b"1")], comment="см. файл")

    # Assert
    assert plan.calls[1].json_body == {
        "temporaryAttachmentIds": ["<temporary id of a.pdf>"],
        "public": True,
        "additionalComment": {"body": "см. файл"},
    }
    assert plan.calls[0].path == f"{API}/servicedesk/81/attachTemporaryFile"
    assert fake.posted == [
        ("/servicedesk/81/attachTemporaryFile", ["a.pdf"]),
        ("/request/ITSUPP-1/attachment", {**plan.calls[1].json_body, "temporaryAttachmentIds": ["temp0"]}),
    ]


def test__attach__request_without_desk__refused() -> None:
    with pytest.raises(LmsError, match="which service desk"):
        make_desk(live()).attach("NOSD-1", [("a.pdf", b"1")])


def test__transitions_and_approvals__read() -> None:
    # Arrange
    desk = make_desk(live())

    # Act
    moves = desk.transitions("ITSUPP-1")
    steps = desk.approvals("ITSUPP-1")

    # Assert
    assert [(t.id, t.name) for t in moves] == [("11", "Отменить запрос")]
    assert [(a.id, a.decision, a.can_answer) for a in steps] == [("5", "pending", True), ("6", "approved", False)]
    assert [(x.name, x.decision) for x in steps[0].approvers] == [("Test Boss", "pending")]
    assert steps[0].created is not None
    assert steps[1].completed is not None


@pytest.mark.parametrize("which", ["11", "отменить запрос"])
def test__transition__by_id_or_name(which: str) -> None:
    # Arrange
    fake = live()

    # Act
    done = make_desk(fake).transition("ITSUPP-1", which, comment="Уже не нужно")

    # Assert
    assert done.sent is True
    assert fake.posted == [
        ("/request/ITSUPP-1/transition", {"id": "11", "additionalComment": {"body": "Уже не нужно"}})
    ]
    assert done.summary == ["transition: Отменить запрос", "comment: Уже не нужно"]


def test__transition__unknown__lists_available() -> None:
    with pytest.raises(ValueError, match=r"available: 11 \(Отменить запрос\)"):
        make_desk(live()).transition("ITSUPP-1", "Закрыть")


def test__answer_approval__approve_with_comment() -> None:
    # Arrange
    fake = live()
    desk = make_desk(fake)

    # Act
    plan = desk.answer_approval("ITSUPP-1", 5, "approve", comment="ок", dry_run=True)
    desk.answer_approval("ITSUPP-1", "5", "decline")

    # Assert
    assert plan.calls[0].json_body == {"decision": "approve", "comment": "ок", "commentPublic": True}
    assert fake.posted == [("/request/ITSUPP-1/approval/5", {"decision": "decline"})]


@pytest.mark.parametrize(
    ("approval", "decision", "message"),
    [("6", "approve", "cannot answer"), ("7", "approve", "no approval 7"), ("5", "maybe", "decision must be")],
)
def test__answer_approval__refused(approval: str, decision: Any, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        make_desk(live()).answer_approval("ITSUPP-1", approval, decision)


def test__write__session_expired__logs_in_and_sends_once() -> None:
    # Arrange
    fake = FakePmo(sso_alive=True)

    # Act
    make_desk(fake)._write(SdCall(method="POST", path=f"{API}/request/ITSUPP-1/comment", json_body={"body": "x"}))

    # Assert
    assert fake.posted == [("/request/ITSUPP-1/comment", {"body": "x"})]
    assert fake.password_posts == 0


def test__write__rate_limited() -> None:
    with pytest.raises(LmsError, match="nothing was done"):
        make_desk(FakePmo(pmo_alive=True, landed=True, limit_hits=1))._write(SdCall(method="POST", path=f"{API}/x"))


def test__write__refused_or_not_json() -> None:
    desk = make_desk(live())
    with pytest.raises(LmsError, match="HTTP 403"):
        desk._write(SdCall(method="PUT", path=f"{API}/forbidden"))
    assert desk._write(SdCall(method="PUT", path=f"{API}/broken")) is None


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


def desk_cli(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    cli.main(list(argv))
    return capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["desk", "transitions", "ITSUPP-1"], "11  Отменить запрос"),
        (["desk", "transitions", "DOOP-2"], "no transitions"),
        (["--json", "desk", "transitions", "ITSUPP-1"], '"name": "Отменить запрос"'),
        (["desk", "approvals", "ITSUPP-1"], '"can_answer": true'),
    ],
)
def test__cli__desk_reads(
    cli_fake: FakePmo, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str
) -> None:
    assert expected in desk_cli(capsys, *argv)


def test__cli__create__dry_run__fields_and_files(
    cli_fake: FakePmo, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # Arrange
    scan = tmp_path / "scan.pdf"
    scan.write_bytes(b"%PDF")
    argv = ["desk", "create", "186", "5000", "--field", "summary=Справка", "--field", "Кампус=Москва"]
    argv += ["--field", "Документы=Паспорт", "--field", "Документы=ИНН", "--file", str(scan), "--dry-run"]

    # Act
    out = desk_cli(capsys, *argv)

    # Assert
    assert out.startswith("dry run, nothing sent. create 186/5000:\n  Тема: Справка\n  Кампус: Москва")
    assert "Документы: Паспорт, ИНН" in out
    assert "warning: Скан:" in out
    assert '"<temporary id of scan.pdf>"' in out
    assert cli_fake.posted == []


def test__cli__create__values_file__yes__sent(
    cli_fake: FakePmo, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    # Arrange
    values = tmp_path / "v.json"
    values.write_text(json.dumps({"Кампус": "СПб", "Описание": "из файла"}), encoding="utf-8")

    # Act
    out = desk_cli(
        capsys, "desk", "create", "186", "4012", "--values", str(values), "--field", "Описание=поверх", "--yes"
    )

    # Assert
    assert out.startswith("sent. create 186/4012:")
    assert "EXTRA-9 https://pmo.hse.ru/servicedesk/customer/portal/186/EXTRA-9" in out
    assert cli_fake.posted[0][1]["requestFieldValues"]["description"] == "поверх"


@pytest.mark.parametrize(
    ("extra", "message"),
    [(["--field", "no-equals-sign"], "name=value"), (["--values", "LIST"], "JSON object")],
)
def test__cli__create__bad_input(cli_fake: FakePmo, tmp_path: Path, extra: list[str], message: str) -> None:
    listing = tmp_path / "list.json"
    listing.write_text("[1]", encoding="utf-8")
    argv = ["desk", "create", "186", "4012", *[str(listing) if x == "LIST" else x for x in extra], "--yes"]
    with pytest.raises(SystemExit, match=message):
        cli.main(argv)


@pytest.mark.parametrize(
    ("argv", "path"),
    [
        (["desk", "comment", "ITSUPP-1", "Спасибо"], "/request/ITSUPP-1/comment"),
        (["desk", "attach", "ITSUPP-1", "FILE", "--comment", "c"], "/request/ITSUPP-1/attachment"),
        (["desk", "transition", "ITSUPP-1", "Отменить запрос"], "/request/ITSUPP-1/transition"),
        (["desk", "approve", "ITSUPP-1", "5"], "/request/ITSUPP-1/approval/5"),
        (["desk", "decline", "ITSUPP-1", "5", "--comment", "нет"], "/request/ITSUPP-1/approval/5"),
    ],
)
def test__cli__desk_writes__dry_run_then_yes(
    cli_fake: FakePmo, capsys: pytest.CaptureFixture[str], tmp_path: Path, argv: list[str], path: str
) -> None:
    # Arrange
    doc = tmp_path / "doc.txt"
    doc.write_text("x", encoding="utf-8")
    argv = [str(doc) if x == "FILE" else x for x in argv]

    # Act
    dry = desk_cli(capsys, *argv, "--dry-run")
    nothing = list(cli_fake.posted)
    out = desk_cli(capsys, *argv, "--yes")

    # Assert
    assert dry.startswith("dry run, nothing sent.")
    assert nothing == []
    assert out.startswith("sent.")
    assert cli_fake.posted[-1][0] == path


def test__cli__desk_write__json(cli_fake: FakePmo, capsys: pytest.CaptureFixture[str]) -> None:
    assert '"sent": false' in desk_cli(capsys, "--json", "desk", "comment", "ITSUPP-1", "x", "--dry-run")
    assert '"sent": true' in desk_cli(capsys, "--json", "desk", "comment", "ITSUPP-1", "x", "--yes")


def test__cli__desk_write__no_terminal_without_yes__refused(cli_fake: FakePmo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    with pytest.raises(SystemExit, match="pass --yes"):
        cli.main(["desk", "comment", "ITSUPP-1", "x"])
    assert cli_fake.posted == []


@pytest.mark.parametrize(("answer", "sent"), [("n", 0), ("y", 1)])
def test__cli__desk_write__asks_in_terminal(
    cli_fake: FakePmo, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, answer: str, sent: int
) -> None:
    # Arrange
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)

    # Act
    out = desk_cli(capsys, "desk", "transition", "ITSUPP-1", "11")

    # Assert
    assert len(cli_fake.posted) == sent
    assert ("not sent" in out) == (sent == 0)


# ---------------------------------------------------------------- MCP


READ_TOOLS = {
    "servicedesk_list_requests": {},
    "servicedesk_get_request": {"key": "ITSUPP-1"},
    "servicedesk_list_desks": {},
    "servicedesk_list_request_types": {"service_desk_id": 186},
    "servicedesk_get_request_type_fields": {"service_desk_id": 186, "request_type_id": 4012},
    "servicedesk_list_transitions": {"key": "ITSUPP-1"},
    "servicedesk_list_approvals": {"key": "ITSUPP-1"},
}
WRITE_TOOLS = {
    "servicedesk_create_request": {
        "service_desk_id": 186,
        "request_type_id": 4012,
        "values": {"Кампус": "СПб"},
        "files": [{"name": "a.pdf", "content_base64": base64.b64encode(b"%PDF").decode()}],
    },
    "servicedesk_add_comment": {"key": "ITSUPP-1", "body": "Спасибо"},
    "servicedesk_add_attachments": {"key": "ITSUPP-1", "files": [{"name": "a.pdf", "content_base64": "JVBERg=="}]},
    "servicedesk_transition_request": {"key": "ITSUPP-1", "transition": "11"},
    "servicedesk_answer_approval": {"key": "ITSUPP-1", "approval_id": "5", "decision": "decline"},
}


def test__mcp__servicedesk_tools__reads_read_only_writes_submit() -> None:
    # Arrange
    fake = live()
    server = build_server(lms=make_desk(fake).lms, read_only=False, disabled_tools="")

    # Act
    tools = {t.name: t for t in asyncio.run(server.list_tools()) if t.name.startswith("servicedesk_")}
    out = {name: asyncio.run(server.call_tool(name, args)).content[0].text for name, args in READ_TOOLS.items()}
    dry = {
        name: json.loads(asyncio.run(server.call_tool(name, {**args, "dry_run": True})).content[0].text)
        for name, args in WRITE_TOOLS.items()
    }

    # Assert
    assert set(tools) == set(READ_TOOLS) | set(WRITE_TOOLS)
    assert all(tools[n].annotations.read_only_hint is True for n in READ_TOOLS)
    assert all(tools[n].annotations.destructive_hint is True for n in WRITE_TOOLS)
    assert "Cannot upload" in out["servicedesk_list_requests"]
    assert "Support" in out["servicedesk_get_request"]
    assert "EXTRA" in out["servicedesk_list_desks"]
    assert "общежитии" in out["servicedesk_list_request_types"]
    assert "Москва" in out["servicedesk_get_request_type_fields"]
    assert "Отменить запрос" in out["servicedesk_list_transitions"]
    assert "Test Boss" in out["servicedesk_list_approvals"]
    assert json.loads(out["servicedesk_get_request"])["key"] == "ITSUPP-1"
    assert all(d["sent"] is False for d in dry.values())
    assert fake.posted == []


def test__mcp__servicedesk_create__sent_with_inline_file() -> None:
    # Arrange
    fake = live()
    server = build_server(lms=make_desk(fake).lms, read_only=False, disabled_tools="")

    # Act
    res = json.loads(
        asyncio.run(server.call_tool("servicedesk_create_request", WRITE_TOOLS["servicedesk_create_request"]))
        .content[0]
        .text
    )

    # Assert
    assert (res["sent"], res["key"]) == (True, "EXTRA-9")
    assert [p for p, _ in fake.posted] == [
        "/servicedesk/186/attachTemporaryFile",
        "/request",
        "/request/EXTRA-9/attachment",
    ]


@pytest.mark.parametrize(
    ("kwargs", "gone", "kept"),
    [
        ({"read_only": True}, set(WRITE_TOOLS), set(READ_TOOLS)),
        ({"disabled_tools": "servicedesk_*"}, set(READ_TOOLS) | set(WRITE_TOOLS), {"whoami"}),
    ],
)
def test__mcp__servicedesk_writes__switched_off(kwargs: dict[str, Any], gone: set[str], kept: set[str]) -> None:
    names = {t.name for t in asyncio.run(build_server(lms=make_desk(live()).lms, **kwargs).list_tools())}
    assert not names & gone
    assert kept <= names


def test__mcp__servicedesk_bad_value__tool_error() -> None:
    server = build_server(lms=make_desk(live()).lms, read_only=False, disabled_tools="")
    args = {"service_desk_id": 186, "request_type_id": 4012, "values": {"Кампус": "Тверь"}, "dry_run": True}
    with pytest.raises(ToolError, match="not an allowed value"):
        asyncio.run(server.call_tool("servicedesk_create_request", args))
