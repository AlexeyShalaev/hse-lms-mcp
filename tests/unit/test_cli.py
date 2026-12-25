"""The hse-lms command line over the fake LMS."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from hse_lms import Lms, cli
from tests.unit.fake_lms import PDF, FakeLms, make_lms

pytestmark = pytest.mark.unit


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> FakeLms:
    server = FakeLms()
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))

    def factory(**kwargs: Any) -> Lms:
        kwargs["session_file"] = None
        return make_lms(server, **kwargs)

    monkeypatch.setattr(cli, "Lms", factory)
    return server


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    cli.main(list(argv))
    return capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["login"], "OK: session is alive; userid 7"),
        (["courses"], "Systems Analysis"),
        (["course", "10", "--text"], "Welcome to the course"),
        (["deadlines"], "Homework 1 is due [can submit]"),
        (["grades", "10"], "Homework 1"),
        (["module", "102", "--type", "assign"], '"title": "Homework 1"'),
        (["forum", "101"], "First news"),
        (["quiz", "107"], "#2  902  Finished | 7.50 out of 10.00 (75%)"),
        (["--json", "quiz", "107"], '"attempt_id": 902'),
        (["quiz", "107", "--review"], "Pick the enabled transitions."),
        (["quiz", "107", "--attempt", "901"], '"attempt_id": 901'),
    ],
)
def test__cli__read_commands__print_results(
    fake: FakeLms, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str
) -> None:
    assert expected in run(capsys, *argv)


@pytest.mark.parametrize("argv", [["courses"], ["deadlines"], ["grades", "10"], ["course", "10"], ["login"]])
def test__cli__json_flag__prints_valid_json(fake: FakeLms, capsys: pytest.CaptureFixture[str], argv: list[str]) -> None:
    json.loads(run(capsys, "--json", *argv))


def test__cli__download__prints_saved_path(fake: FakeLms, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert run(capsys, "download", "104", "-o", str(tmp_path)).strip() == str(tmp_path / "slides.pdf")


def test__cli__submit_confirmed__submits(
    fake: FakeLms, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange
    report = tmp_path / "report.pdf"
    report.write_bytes(PDF)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")

    # Act
    out = run(capsys, "submit", "102", str(report))

    # Assert
    assert "submitted and verified: report.pdf" in out


def test__cli__submit_declined__exits_without_upload(
    fake: FakeLms, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange
    monkeypatch.setattr("builtins.input", lambda prompt: "n")

    # Act / Assert
    with pytest.raises(SystemExit, match="cancelled"):
        cli.main(["submit", "102", str(tmp_path / "x.pdf")])
    assert fake.uploads == {}


def test__cli__lms_error__exits_with_message(fake: FakeLms) -> None:
    with pytest.raises(SystemExit, match="ValueError: module type unknown"):
        cli.main(["module", "999"])


def test__cli__login_setup__stores_username_and_password(
    fake: FakeLms, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Arrange
    monkeypatch.setattr("builtins.input", lambda prompt: "me@example.org")
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: "pw")
    monkeypatch.setattr(cli, "keyring_set", lambda user, pw: False)

    # Act
    out = run(capsys, "login", "--setup")

    # Assert
    assert "credentials.json" in out
    saved = json.loads((tmp_path / "credentials.json").read_text())
    assert saved == {"username": "me@example.org", "password": "pw"}


def test__cli__mcp_subcommand__delegates_to_server(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    seen: list[list[str]] = []
    monkeypatch.setattr("hse_lms.mcp_server.run", lambda argv: seen.append(list(argv)))

    # Act
    cli.main(["mcp", "--transport", "http"])

    # Assert
    assert seen == [["--transport", "http"]]


def test__cli__submit_replace__shows_old_files_and_replaces(
    fake: FakeLms, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange
    fake.submitted = {"old.pdf": PDF}
    report = tmp_path / "report.pdf"
    report.write_bytes(PDF)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")

    # Act
    out = run(capsys, "submit", "102", str(report), "--replace")

    # Assert
    assert "Replaces: old.pdf" in out
    assert fake.submitted == {"report.pdf": PDF}
