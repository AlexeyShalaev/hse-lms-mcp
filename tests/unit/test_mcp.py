"""MCP server: tools, opt-in writes, errors the model can read, HTTP auth."""

from __future__ import annotations

import asyncio
import base64
from pathlib import Path
from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from hse_lms import mcp_server
from hse_lms.mcp_server import BearerAuth, build_server, http_app
from tests.unit.fake_lms import PDF, FakeLms, make_lms
from tests.unit.fake_quiz import FakeQuiz

pytestmark = pytest.mark.unit


def tools(server: Any) -> dict[str, Any]:
    return {t.name: t for t in asyncio.run(server.list_tools())}


def call(server: Any, name: str, args: dict[str, Any]) -> Any:
    return asyncio.run(server.call_tool(name, args))


@pytest.fixture
def no_tool_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("HSE_LMS_ALLOW_SUBMIT", "HSE_LMS_ALLOW_SOP_SUBMIT", "HSE_LMS_DISABLED_TOOLS", "HSE_LMS_READ_ONLY"):
        monkeypatch.delenv(name, raising=False)


WRITE_TOOLS = {
    "submit_assignment",
    "start_quiz_attempt",
    "set_quiz_answer",
    "clear_quiz_answer",
    "attach_quiz_files",
    "set_quiz_flag",
    "next_quiz_page",
    "finish_quiz_attempt",
    "sop_submit",
    "electives_apply",
    "electives_choose_schedule",
    "electives_withdraw",
    "servicedesk_create_request",
    "servicedesk_add_comment",
    "servicedesk_add_attachments",
    "servicedesk_transition_request",
    "servicedesk_answer_approval",
    "lk_mark_notification_read",
    "lk_mark_announcement_read",
    "lk_add_contact",
    "lk_remove_contact",
    "lk_add_favorite_service",
    "lk_remove_favorite_service",
    "lk_send_feedback",
}


def test__tools__writes_on_by_default__destructive(no_tool_env: None) -> None:
    # Act
    found = {t.name: t for t in asyncio.run(build_server().list_tools())}

    # Assert
    assert set(found) >= WRITE_TOOLS
    assert all(found[n].annotations.destructive_hint is True for n in WRITE_TOOLS)


def test__tools__submit__switched_off(no_tool_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "submit_assignment" not in tools(build_server(allow_submit=False))
    monkeypatch.setenv("HSE_LMS_ALLOW_SUBMIT", "0")
    assert "submit_assignment" not in tools(build_server())


@pytest.mark.parametrize(
    ("kwargs", "env", "gone", "kept"),
    [
        ({"read_only": True}, {}, WRITE_TOOLS, {"whoami", "download_file", "electives_list_courses"}),
        ({}, {"HSE_LMS_READ_ONLY": "1"}, WRITE_TOOLS, {"whoami"}),
        (
            {"disabled_tools": "electives_*, whoami"},
            {},
            {"electives_apply", "electives_whoami", "whoami"},
            {"sop_submit"},
        ),
        ({"disabled_tools": ["lk_get_schedule"]}, {}, {"lk_get_schedule"}, {"lk_list_news", "electives_apply"}),
        ({}, {"HSE_LMS_DISABLED_TOOLS": "sop_*,submit_assignment"}, {"sop_submit", "sop_get_form"}, {"lk_get_profile"}),
        ({"disabled_tools": ""}, {"HSE_LMS_DISABLED_TOOLS": "whoami"}, set(), {"whoami"}),
    ],
)
def test__tools__switched_off_by_config(
    no_tool_env: None,
    monkeypatch: pytest.MonkeyPatch,
    kwargs: dict[str, Any],
    env: dict[str, str],
    gone: set[str],
    kept: set[str],
) -> None:
    # Arrange
    for k, v in env.items():
        monkeypatch.setenv(k, v)

    # Act
    names = tools(build_server(**kwargs))

    # Assert
    assert not (gone & set(names))
    assert kept <= set(names)


def test__cli__disable_tools_flag(no_tool_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    seen: dict[str, Any] = {}
    monkeypatch.setattr(mcp_server, "build_server", lambda **kw: seen.update(kw) or _Stop())

    # Act
    with pytest.raises(SystemExit):
        mcp_server.run(["--disable-tools", "electives_apply", "--read-only"])

    # Assert
    assert seen["disabled_tools"] == "electives_apply"
    assert seen["read_only"] is True


class _Stop:
    def run(self, transport: str) -> None:
        raise SystemExit(0)


def test__drop_unset_settings__empty_and_unexpanded__dropped() -> None:
    # Arrange
    env = {
        "HSE_LMS_USERNAME": "${user_config.username}",
        "HSE_LMS_PASSWORD": "",
        "HSE_LMS_DISABLED_TOOLS": "  ",
        "HSE_LMS_READ_ONLY": "false",
        "HSE_LMS_DOWNLOAD_DIR": "~/x${HOME}",
        "PATH": "",
    }

    # Act
    gone = mcp_server.drop_unset_settings(env)

    # Assert
    assert sorted(gone) == ["HSE_LMS_DISABLED_TOOLS", "HSE_LMS_PASSWORD", "HSE_LMS_USERNAME"]
    assert env == {"HSE_LMS_READ_ONLY": "false", "HSE_LMS_DOWNLOAD_DIR": "~/x${HOME}", "PATH": ""}


def test__run__plugin_placeholders__not_used_as_settings(no_tool_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("HSE_LMS_DISABLED_TOOLS", "${user_config.disabled_tools}")
    monkeypatch.setenv("HSE_LMS_READ_ONLY", "${user_config.read_only}")
    seen: dict[str, Any] = {}
    monkeypatch.setattr(mcp_server, "build_server", lambda **kw: seen.update(kw) or _Stop())

    # Act
    with pytest.raises(SystemExit):
        mcp_server.run([])

    # Assert
    assert "HSE_LMS_DISABLED_TOOLS" not in mcp_server.os.environ
    assert "HSE_LMS_READ_ONLY" not in mcp_server.os.environ
    assert len(tools(build_server())) >= len(WRITE_TOOLS)


def test__tools__read_tools__annotated_read_only() -> None:
    # Act
    found = tools(build_server())

    # Assert
    for name in ("whoami", "list_courses", "get_course", "get_deadlines", "get_module", "get_grades", "get_forum"):
        assert found[name].annotations.read_only_hint is True


@pytest.mark.parametrize(
    ("name", "args", "needle"),
    [
        ("whoami", {}, "7"),
        ("list_courses", {}, "Systems Analysis"),
        ("get_course", {"course_id": 10}, "Homework 1"),
        ("get_deadlines", {}, "Homework 1 is due"),
        ("get_module", {"cmid": 102, "type": "assign"}, "Upload a PDF."),
        ("get_grades", {"course_id": 10}, "9,00"),
        ("get_forum", {"cmid": 101}, "First news"),
        ("get_quiz_info", {"cmid": 107}, "Attempts allowed: 3"),
        ("list_quiz_attempts", {"cmid": 107}, "Not permitted"),
        ("get_quiz_review", {"cmid": 107}, "Pick the enabled transitions."),
    ],
)
def test__tools__read_calls__return_lms_data(name: str, args: dict[str, Any], needle: str) -> None:
    # Arrange
    server = build_server(lms=make_lms(FakeLms()))

    # Act
    result = call(server, name, args)

    # Assert
    assert not result.is_error
    assert needle in result.content[0].text


def test__tools__quiz__taken_from_start_to_finish() -> None:
    # Arrange
    fake = FakeQuiz()
    server = build_server(lms=make_lms(fake))
    where = {"cmid": 107, "attempt_id": 900}
    file = {"name": "proof.png", "content_base64": base64.b64encode(b"png").decode()}

    # Act / Assert
    assert '"sent": false' in call(server, "start_quiz_attempt", {"cmid": 107}).content[0].text
    assert fake.posts == []
    for name, args, needle in (
        ("start_quiz_attempt", {"cmid": 107, "confirm": True}, "900"),
        ("get_quiz_questions", where, "One?"),
        ("set_quiz_answer", {**where, "slot": 1, "answer": "1"}, '"answersaved"'),
        ("set_quiz_answer", {**where, "slot": 2, "answer": ["0", "2"]}, '"answersaved"'),
        ("set_quiz_answer", {**where, "slot": 4, "answer": {"sub0": "1"}}, '"answersaved"'),
        ("clear_quiz_answer", {**where, "slot": 1}, '"notyetanswered"'),
        ("attach_quiz_files", {**where, "slot": 6, "files": [file]}, "proof.png"),
        ("set_quiz_flag", {**where, "slot": 1}, "flagged"),
        ("get_quiz_attempt_status", where, '"answered": 2'),
        ("finish_quiz_attempt", where, '"sent": false'),
        ("finish_quiz_attempt", {**where, "confirm": True}, '"sent": true'),
    ):
        result = call(server, name, args)
        assert not result.is_error, (name, result.content[0].text)
        assert needle in result.content[0].text, name
    assert fake.closed


def test__tools__next_quiz_page__sequential() -> None:
    fake = FakeQuiz(sequential=True)
    result = call(build_server(lms=make_lms(fake)), "next_quiz_page", {"cmid": 107, "attempt_id": 900, "confirm": True})
    assert '"page": 1' in result.content[0].text


def test__tools__download_file__saved_into_download_dir(tmp_path: Path) -> None:
    # Arrange
    server = build_server(lms=make_lms(FakeLms()), download_dir=tmp_path)

    # Act
    result = call(server, "download_file", {"target": "104"})

    # Assert
    assert not result.is_error
    assert (tmp_path / "slides.pdf").read_bytes() == PDF


def test__tools__submit_inline_base64__submitted() -> None:
    # Arrange
    fake = FakeLms()
    server = build_server(lms=make_lms(fake, allow_write=True), allow_submit=True)
    payload = {"name": "r.pdf", "content_base64": base64.b64encode(PDF).decode()}

    # Act
    result = call(server, "submit_assignment", {"cmid": 102, "files": [payload]})

    # Assert
    assert not result.is_error
    assert fake.submitted == {"r.pdf": PDF}


def test__tools__submit_replace__replaces_existing_files() -> None:
    # Arrange
    fake = FakeLms(submitted={"old.pdf": PDF})
    server = build_server(lms=make_lms(fake, allow_write=True), allow_submit=True)
    payload = {"name": "r.pdf", "content_base64": base64.b64encode(PDF).decode()}

    # Act
    result = call(server, "submit_assignment", {"cmid": 102, "files": [payload], "replace": True})

    # Assert
    assert not result.is_error
    assert fake.submitted == {"r.pdf": PDF}


def test__tools__submit_bad_base64__error_explains() -> None:
    # Arrange
    server = build_server(lms=make_lms(FakeLms(), allow_write=True), allow_submit=True)
    bad = {"cmid": 102, "files": [{"name": "r.pdf", "content_base64": "@@"}]}

    # Act / Assert
    with pytest.raises(ToolError, match="not valid base64"):
        call(server, "submit_assignment", bad)


def test__tools__lms_error__message_reaches_the_model() -> None:
    # Arrange
    server = build_server(lms=make_lms(FakeLms()))

    # Act / Assert
    with pytest.raises(ToolError, match="module type unknown"):
        call(server, "get_module", {"cmid": 999})


@pytest.mark.parametrize(("header", "status"), [(None, 401), (b"Bearer nope", 401), (b"Bearer s3cret", 200)])
def test__bearer_auth__header__decides_access(header: bytes | None, status: int) -> None:
    # Arrange
    sent: list[dict[str, Any]] = []

    async def app(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def send(message: Any) -> None:
        sent.append(message)

    async def receive() -> Any:
        return {}

    headers = [(b"authorization", header)] if header else []

    # Act
    asyncio.run(BearerAuth(app, "s3cret")({"type": "http", "headers": headers}, receive, send))

    # Assert
    assert sent[0]["status"] == status


def test__http_app__public_host_without_token__refused() -> None:
    with pytest.raises(SystemExit, match="HSE_LMS_MCP_TOKEN"):
        http_app(build_server(), "0.0.0.0", "")


def test__http_app__token__wrapped_in_bearer_auth() -> None:
    # Act / Assert
    assert isinstance(http_app(build_server(), "0.0.0.0", "t0k"), BearerAuth)
    assert not isinstance(http_app(build_server(), "127.0.0.1", ""), BearerAuth)


def test__run__http_transport__serves_with_uvicorn(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    served: dict[str, Any] = {}
    monkeypatch.setenv("HSE_LMS_MCP_TOKEN", "t0k")
    monkeypatch.setattr(mcp_server.uvicorn, "run", lambda app, **kw: served.update(kw, app=app))

    # Act
    mcp_server.run(["--transport", "http", "--port", "9999"])

    # Assert
    assert served["port"] == 9999
    assert isinstance(served["app"], BearerAuth)
