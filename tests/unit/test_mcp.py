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

pytestmark = pytest.mark.unit


def tools(server: Any) -> dict[str, Any]:
    return {t.name: t for t in asyncio.run(server.list_tools())}


def call(server: Any, name: str, args: dict[str, Any]) -> Any:
    return asyncio.run(server.call_tool(name, args))


def test__tools__submit__only_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.delenv("HSE_LMS_ALLOW_SUBMIT", raising=False)

    # Act / Assert
    assert "submit_assignment" not in tools(build_server())
    assert "submit_assignment" in tools(build_server(allow_submit=True))
    monkeypatch.setenv("HSE_LMS_ALLOW_SUBMIT", "1")
    assert "submit_assignment" in tools(build_server())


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
