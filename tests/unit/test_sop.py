"""СОП (lms.hse.ru/rt): SSO login through lk.hse.ru, list, form parsing, gated submit, CLI and MCP tools."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from hse_lms import Lms, LmsError, SessionExpiredError, Sop, SubmissionError, WriteNotAllowedError, cli
from hse_lms.mcp_server import build_server
from hse_lms.sop import build_answers, parse_events, parse_form
from tests.unit.fake_rt import EVENT, EVENT_LIST, FORM, OPEN, FakeRt, make_sop

pytestmark = pytest.mark.unit

GOOD = {"q[11]": "4", "q[12]": "81–100%", "c[21]": "Clear lectures", "s[1]": "a"}


# ---------------------------------------------------------------- login


def test__login__sso_alive__through_lk_without_password() -> None:
    # Arrange
    fake = FakeRt(sso_alive=True)

    # Act
    how = make_sop(fake).login()

    # Assert
    assert how == "sso"
    assert fake.password_posts == 0
    hosts = [h for _, h, _ in fake.log]
    assert "lk.hse.ru" in hosts
    assert set(hosts) <= {"lms.hse.ru", "lk.hse.ru", "saml.hse.ru"}


def test__login__live_session__no_sso() -> None:
    # Arrange
    fake = FakeRt(rt_alive=True)

    # Act / Assert
    assert make_sop(fake).login() == "session"
    assert all(h == "lms.hse.ru" for _, h, _ in fake.log)


def test__login__sso_dead__password_once() -> None:
    # Arrange
    fake = FakeRt()

    # Act
    how = make_sop(fake, username="student@edu.hse.ru", password="right").login()

    # Assert
    assert how == "password"
    assert fake.password_posts == 1


def test__login__sso_dead_no_credentials__session_expired(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Arrange
    for name in ("HSE_LMS_USERNAME", "HSE_LMS_PASSWORD", "HSE_LMS_PASSWORD_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))

    # Act / Assert
    with pytest.raises(SessionExpiredError):
        make_sop(FakeRt()).events()


def test__page__not_logged_in__logs_in_and_retries() -> None:
    # Arrange
    fake = FakeRt(sso_alive=True)

    # Act
    events = make_sop(fake).events()

    # Assert
    assert len(events.events) == 2
    assert ("GET", "lms.hse.ru", "/elk_auth.php") in fake.log


def test__page__rt_session_dead_while_app_alive__sso_walked_again() -> None:
    # Arrange: /api/me says logged in, the Yii /rt app has lost its own session
    fake = FakeRt(rt_alive=True, legacy_alive=False, sso_alive=True)

    # Act
    events = make_sop(fake).events()

    # Assert
    assert len(events.events) == 2
    assert ("GET", "lk.hse.ru", "/signin") in fake.log
    assert fake.password_posts == 0


def test__sop__default_lms_created(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))
    sop = Sop(session_file=None, use_keyring=False)
    assert isinstance(sop.lms, Lms)
    assert "allow_submit=False" in repr(sop)


# ---------------------------------------------------------------- list


def test__events__open_round__event_id_and_dates() -> None:
    # Act
    res = make_sop(FakeRt(rt_alive=True)).events()

    # Assert
    assert res.program == "М 09.04.04 Test Programme"
    done, open_ = res.events
    assert (done.number, done.event_id, done.status) == (1, None, "СОП завершен, анкета заполнена")
    assert open_.event_id == EVENT
    assert open_.url and open_.url.startswith("https://lms.hse.ru/rt/hse-rt-student-vote-item/lt2t-list")
    assert open_.ends is not None
    assert (open_.ends.day, open_.ends.hour, open_.ends.minute, str(open_.ends.tzinfo)) == (20, 23, 59, "Europe/Moscow")


def test__parse_events__no_table__empty() -> None:
    assert parse_events("<html><h1>СОП</h1></html>").events == []


def test__parse_events__odd_dates__none() -> None:
    html = EVENT_LIST.replace("23:59 20.12.2026 по московскому времени", "скоро").replace("{status}", OPEN)
    assert parse_events(html).events[1].ends is None


# ---------------------------------------------------------------- form


def test__form__questions_by_field_name() -> None:
    # Act
    form = make_sop(FakeRt(rt_alive=True)).form(EVENT)

    # Assert
    by = {q.name: q for q in form.questions}
    assert [q.name for q in form.questions] == ["q[11]", "q[12]", "c[21]", "c[22]", "s[1]"]
    assert form.notes == ["Заполните анкету за 2 часа, держите открытой одну вкладку."]
    likert = by["q[11]"]
    assert likert.kind == "choice"
    assert likert.question == "Мне интересно изучать данный учебный курс"
    assert likert.context[-1] == "Software Architecture"
    assert [(o.value, o.label) for o in likert.options] == [
        ("8", "1"),
        ("9", "2"),
        ("10", "3"),
        ("11", "4"),
        ("12", "5"),
        ("13", "Затрудняюсь ответить"),
    ]
    attendance = by["q[12]"]
    assert attendance.question == "Как часто вы посещали лекции?"
    assert [o.label for o in attendance.options] == ["1–20%", "81–100%", "не посещал"]
    assert by["c[21]"].kind == "text"
    assert by["c[21]"].question == "Что вам нравится в работе преподавателя?"
    assert by["c[21]"].context[-1] == "Преподаватель: Test Teacher"
    assert by["c[22]"].question == "Что вы предложили бы изменить?"
    assert by["s[1]"].required
    assert [o.label for o in by["s[1]"].options] == ["Да", "Нет"]


def test__form__csrf_not_exposed() -> None:
    form = make_sop(FakeRt(rt_alive=True)).form(EVENT)
    assert "CSRF" not in form.model_dump_json()


def test__form__already_voted__error() -> None:
    with pytest.raises(LmsError, match="already submitted"):
        make_sop(FakeRt(rt_alive=True, voted=True)).form(EVENT)


def test__form__no_form__error() -> None:
    with pytest.raises(LmsError, match="no questionnaire form"):
        make_sop(FakeRt(rt_alive=True, form_html="<h1>Пусто</h1>")).form(EVENT)


@pytest.mark.parametrize(
    ("snippet", "question"),
    [
        ('<b>Ясность требований</b><div><input type="radio" name="r" value="1"></div>', "Ясность требований"),
        ('<div>Контакт с аудиторией <input type="radio" name="r" value="1" id="x"></div>', "Контакт с аудиторией"),
    ],
)
def test__parse_form__question_text_fallbacks(snippet: str, question: str) -> None:
    form = parse_form(f'<form method="post">{snippet}</form>', 1).form
    assert form.questions[0].question == question


def test__parse_form__option_label_fallbacks() -> None:
    html = (
        '<form method="post"><div>Q <input type="radio" name="r" value="1">One '
        '<input type="radio" name="r" value="2"></div></form>'
    )
    assert [o.label for o in parse_form(html, 1).form.questions[0].options] == ["One", "2"]


# ---------------------------------------------------------------- answers


def test__build_answers__labels_and_values_accepted() -> None:
    form = parse_form(FORM, EVENT).form
    assert build_answers(form, GOOD) == [("q[11]", "11"), ("q[12]", "19"), ("c[21]", "Clear lectures"), ("s[1]", "a")]


@pytest.mark.parametrize(
    ("answers", "message"),
    [
        ({**GOOD, "zzz": "1"}, "unknown question"),
        ({**GOOD, "q[11]": "7"}, "not an option"),
        ({"c[21]": "only a comment"}, "no answer for 3"),
    ],
)
def test__build_answers__bad__value_error(answers: dict[str, str], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        build_answers(parse_form(FORM, EVENT).form, answers)


def test__build_answers__partial_allowed() -> None:
    assert build_answers(parse_form(FORM, EVENT).form, {"q[11]": "5"}, allow_partial=True) == [("q[11]", "12")]


# ---------------------------------------------------------------- submit


def test__submit__read_only_client__refused_before_any_request() -> None:
    # Arrange
    fake = FakeRt(rt_alive=True)

    # Act / Assert
    with pytest.raises(WriteNotAllowedError):
        make_sop(fake).submit(EVENT, GOOD)
    assert fake.log == []


def test__submit__posts_form_fields_like_browser() -> None:
    # Arrange
    fake = FakeRt(rt_alive=True)

    # Act
    res = make_sop(fake, allow_submit=True).submit(EVENT, GOOD)

    # Assert
    assert res.accepted
    assert res.message.startswith("Спасибо")
    assert res.status_after == "Анкета заполнена"
    assert fake.posted == [
        ("_csrf", "CSRF"),
        ("event_id", "647"),
        ("q[11]", "11"),
        ("q[12]", "19"),
        ("c[21]", "Clear lectures"),
        ("s[1]", "a"),
        ("finish", "1"),
    ]
    assert fake.emails == 1


def test__submit__bad_answers__nothing_posted() -> None:
    # Arrange
    fake = FakeRt(rt_alive=True)

    # Act / Assert
    with pytest.raises(ValueError, match="not an option"):
        make_sop(fake, allow_submit=True).submit(EVENT, {**GOOD, "q[11]": "9000"})
    assert fake.posted == []


def test__submit__round_not_open__error() -> None:
    with pytest.raises(LmsError, match="not open"):
        make_sop(FakeRt(rt_alive=True, voted=True), allow_submit=True).submit(EVENT, GOOD)


def test__submit__no_thank_you_page__submission_error() -> None:
    with pytest.raises(SubmissionError, match="no confirmation"):
        make_sop(FakeRt(rt_alive=True, accept_vote=False), allow_submit=True).submit(EVENT, GOOD)


# ---------------------------------------------------------------- CLI


@pytest.fixture
def cli_fake(monkeypatch: pytest.MonkeyPatch) -> FakeRt:
    fake = FakeRt(rt_alive=True)

    def factory(**kwargs: Any) -> Lms:
        kwargs["session_file"] = None
        return Lms(transport=fake.transport(), min_interval=0, use_keyring=False, **kwargs)

    monkeypatch.setattr(cli, "Lms", factory)
    return fake


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    cli.main(list(argv))
    return capsys.readouterr().out


def test__cli__sop_list(cli_fake: FakeRt, capsys: pytest.CaptureFixture[str]) -> None:
    out = run(capsys, "sop", "list")
    assert "programme: М 09.04.04 Test Programme" in out
    assert "until 20.12.2026 23:59 | Анкета доступна | event_id 647" in out


def test__cli__sop_list_json(cli_fake: FakeRt, capsys: pytest.CaptureFixture[str]) -> None:
    assert json.loads(run(capsys, "--json", "sop", "list"))["events"][1]["event_id"] == EVENT


def test__cli__sop_form(cli_fake: FakeRt, capsys: pytest.CaptureFixture[str]) -> None:
    out = run(capsys, "sop", "form", str(EVENT))
    assert "[q[11]] Software Architecture" in out
    assert "13 = Затрудняюсь ответить" in out
    assert json.loads(run(capsys, "--json", "sop", "form", str(EVENT)))["event_id"] == EVENT


def test__cli__sop_submit__confirmed(
    cli_fake: FakeRt, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange
    answers = tmp_path / "a.json"
    answers.write_text(json.dumps(GOOD, ensure_ascii=False))
    monkeypatch.setattr("builtins.input", lambda _: "y")

    # Act
    out = run(capsys, "sop", "submit", str(EVENT), str(answers))

    # Assert
    assert "Мне интересно изучать данный учебный курс: 4" in out
    assert "sent: Спасибо" in out
    assert cli_fake.voted


def test__cli__sop_submit__declined(cli_fake: FakeRt, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    # Arrange
    answers = tmp_path / "a.json"
    answers.write_text(json.dumps(GOOD))
    monkeypatch.setattr("builtins.input", lambda _: "n")

    # Act / Assert
    with pytest.raises(SystemExit, match="cancelled"):
        cli.main(["sop", "submit", str(EVENT), str(answers)])
    assert cli_fake.posted == []


def test__cli__sop_submit__yes_and_json(cli_fake: FakeRt, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    answers = tmp_path / "a.json"
    answers.write_text(json.dumps(GOOD))
    assert json.loads(run(capsys, "--json", "sop", "submit", str(EVENT), str(answers), "--yes"))["accepted"]


def test__cli__sop_submit__not_an_object(cli_fake: FakeRt, tmp_path: Path) -> None:
    answers = tmp_path / "a.json"
    answers.write_text("[1, 2]")
    with pytest.raises(SystemExit, match="TypeError"):
        cli.main(["sop", "submit", str(EVENT), str(answers), "--yes"])


# ---------------------------------------------------------------- MCP


def mcp_tools(server: Any) -> dict[str, Any]:
    return {t.name: t for t in asyncio.run(server.list_tools())}


def test__mcp__sop_submit__on_unless_switched_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HSE_LMS_ALLOW_SOP_SUBMIT", raising=False)
    monkeypatch.delenv("HSE_LMS_DISABLED_TOOLS", raising=False)
    found = mcp_tools(build_server())
    assert {"sop_list_events", "sop_get_form"} <= set(found)
    assert found["sop_get_form"].annotations.read_only_hint is True
    assert found["sop_submit"].annotations.destructive_hint is True
    assert "sop_submit" not in mcp_tools(build_server(allow_sop_submit=False))
    monkeypatch.setenv("HSE_LMS_ALLOW_SOP_SUBMIT", "0")
    assert "sop_submit" not in mcp_tools(build_server())


def test__mcp__sop_read_tools() -> None:
    # Arrange
    server = build_server(lms=make_sop(FakeRt(rt_alive=True)).lms)

    # Act
    listed = asyncio.run(server.call_tool("sop_list_events", {}))
    form = asyncio.run(server.call_tool("sop_get_form", {"event_id": EVENT}))

    # Assert
    assert '"event_id": 647' in listed.content[0].text
    assert "Затрудняюсь ответить" in form.content[0].text


def test__mcp__sop_submit__needs_confirm() -> None:
    # Arrange
    fake = FakeRt(rt_alive=True)
    server = build_server(lms=make_sop(fake).lms, allow_sop_submit=True)

    # Act / Assert
    with pytest.raises(ToolError, match="confirm=true"):
        asyncio.run(server.call_tool("sop_submit", {"event_id": EVENT, "answers": GOOD, "confirm": False}))
    assert fake.posted == []
    res = asyncio.run(server.call_tool("sop_submit", {"event_id": EVENT, "answers": GOOD, "confirm": True}))
    assert '"accepted": true' in res.content[0].text
