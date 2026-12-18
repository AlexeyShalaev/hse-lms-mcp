"""Public catalog of graduation theses (www.hse.ru/edu/vkr): search, one work, filters, suggestions, full text;
CLI and MCP."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

import tests.unit.fake_vkr as fv
from hse_lms import LmsError, UnsafeRedirectError, Vkr, cli
from hse_lms.mcp_server import build_server
from tests.unit.fake_vkr import DOCX, FakeVkr, make_vkr

pytestmark = pytest.mark.unit


@pytest.fixture
def fake() -> FakeVkr:
    return FakeVkr()


@pytest.fixture
def vkr(fake: FakeVkr) -> Vkr:
    return make_vkr(fake)


# ---------------------------------------------------------------- search


def test__search__all_filters__sent_as_site_params(fake: FakeVkr, vkr: Vkr) -> None:
    # Act
    page = vkr.search(
        title="модель",
        student="Тестов",
        supervisor="Руководителев",
        faculty=1001,
        program="p13",
        year=2024,
        level="master",
        min_rating=9,
        full_text=True,
        language="ru",
        page=2,
    )

    # Assert
    _, params, lang = fake.calls[-1]
    assert params == {
        "title": "модель",
        "author": "Тестов",
        "supervisor": "Руководителев",
        "faculty": "1001",
        "program": "p13",
        "year": "2024",
        "level": "2",
        "rating": "9",
        "text_available": "yes",
        "language": "ru",
        "page": "2",
    }
    assert lang == "ru"
    assert (page.total, page.page, page.pages) == (12, 2, 2)
    assert [w.id for w in page.works] == [101, 102]


def test__search__defaults__no_params_and_parsed_works(fake: FakeVkr, vkr: Vkr) -> None:
    # Act
    page = vkr.search(full_text=False, level="bachelor")

    # Assert
    assert fake.calls[-1][1] == {"text_available": "no", "level": "1"}
    a, b = page.works
    assert a.title == "Модель прогнозирования спроса"
    assert a.supervisors[0].name == "Руководителев Р. Р."
    assert a.supervisors[0].url == "https://www.hse.ru/org/persons/7"
    assert len(a.supervisors) == 1
    assert (a.rating, a.year, a.faculty, a.program_url) == (
        10,
        2024,
        "Факультет тестовых наук",
        "https://hse.ru/ma/data/",
    )
    assert a.has_en_version is True
    assert a.url == "https://www.hse.ru/edu/vkr/101"
    assert a.abstract is None and a.file_url is None
    assert (b.student, b.rating, b.year, b.faculty, b.supervisors) == (None, None, 2023, None, [])


def test__search__nothing_found__empty_page(vkr: Vkr) -> None:
    page = vkr.search(title="nothing")
    assert (page.total, page.pages, page.works) == (0, 0, [])


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"success": False, "error": {"code": 500, "message": "boom"}}, "refused the search: boom"),
        ([1, 2], "unexpected answer"),
    ],
)
def test__search__odd_answers__lms_error(fake: FakeVkr, vkr: Vkr, reply: Any, error: str) -> None:
    fake.search_reply = reply
    with pytest.raises(LmsError, match=error):
        vkr.search()


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [({"page": 0}, "page starts at 1"), ({"min_rating": 6}, "min_rating is")],
)
def test__search__bad_args__value_error(vkr: Vkr, kwargs: dict[str, Any], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        vkr.search(**kwargs)


@pytest.mark.parametrize(
    ("faculty", "program", "sent"),
    [
        ("факультет тестовых наук", None, {"faculty": "1001"}),
        ("Пермь", None, {"faculty": "2"}),
        (None, "Науки о данных", {"program": "p11;p12"}),
        (None, "биолог", {"program": "p14"}),
        (None, "p11;p12", {"program": "p11;p12"}),
    ],
)
def test__search__names__resolved_through_filters(
    fake: FakeVkr, vkr: Vkr, faculty: str | None, program: str | None, sent: dict[str, str]
) -> None:
    vkr.search(faculty=faculty, program=program)
    assert fake.calls[-1][1] == sent


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"program": "анализ данных"}, "2 programmes match 'анализ данных': Прикладной"),
        ({"faculty": "химии"}, "no faculty matches 'химии'"),
    ],
)
def test__search__unclear_names__value_error(vkr: Vkr, kwargs: dict[str, Any], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        vkr.search(**kwargs)


def test__search__site_down__lms_error() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    with pytest.raises(LmsError, match="unreachable: ConnectError"):
        Vkr(transport=httpx.MockTransport(boom), min_interval=0).search()


def test__get__html_or_broken_json__lms_error() -> None:
    def html(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>", headers={"content-type": "text/html"})

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="{", headers={"content-type": "application/json"})

    with pytest.raises(LmsError, match="HTTP 200"):
        Vkr(transport=httpx.MockTransport(html), min_interval=0).filters()
    with pytest.raises(LmsError, match="broken JSON"):
        Vkr(transport=httpx.MockTransport(broken), min_interval=0).filters()


# ---------------------------------------------------------------- one work


def test__work__abstract_and_file(vkr: Vkr) -> None:
    w = vkr.work(101)
    assert w.abstract == "Цель работы\nпостроить модель."
    assert w.file_url and w.file_url.startswith("https://lms.hse.ru/")
    assert w.file_date is not None and w.file_date.year == 2026


def test__work__english__header_sent(fake: FakeVkr) -> None:
    v = make_vkr(fake, lang="en")
    assert v.work(101).title == "Demand forecasting model"
    assert fake.calls[-1][2] == "en"
    assert repr(v) == "Vkr(lang='en')"


def test__work__unknown_id__lms_error(vkr: Vkr) -> None:
    with pytest.raises(LmsError, match="no graduation thesis with id 5"):
        vkr.work(5)


def test__init__bad_lang__value_error() -> None:
    with pytest.raises(ValueError, match="lang"):
        Vkr(lang="de")  # type: ignore[arg-type]


# ---------------------------------------------------------------- filters, suggestions


def test__filters__parsed_and_cached(fake: FakeVkr, vkr: Vkr) -> None:
    f = vkr.filters()
    vkr.filters()
    assert [c.id for c in f.campuses] == ["1", "2"]
    assert f.campuses[0].faculties[1].title == "Факультет гуманитарных наук"
    assert [p.value for p in f.programs] == ["p11;p12", "p13", "p14"]
    assert f.years == [2024, 2023]
    assert f.ratings[0].title == "От 9"
    assert sum(path.endswith("/filter") for path, _, _ in fake.calls) == 1


def test__suggest__kinds(fake: FakeVkr, vkr: Vkr) -> None:
    assert vkr.suggest("student", " Тестов ") == ["Тестов Тест Тестович"]
    assert fake.calls[-1][0].endswith("/students") and fake.calls[-1][1] == {"q": "Тестов"}
    assert vkr.suggest("supervisor", "Р") == ["Руководителев Р. Р."]
    assert vkr.suggest("title", "  ") == []
    with pytest.raises(ValueError, match="kind is one of"):
        vkr.suggest("teacher", "x")  # type: ignore[arg-type]


# ---------------------------------------------------------------- full text


def test__download__saved_under_server_name(vkr: Vkr, tmp_path: Path) -> None:
    with vkr as v:
        p = v.download(101, tmp_path / "out")
    assert p == tmp_path / "out" / "testov_model.docx"
    assert p.read_bytes() == DOCX


def test__download__no_name_header__id_name(fake: FakeVkr, vkr: Vkr, tmp_path: Path) -> None:
    fake.file_headers = {"content-type": "application/pdf"}
    assert vkr.download(101, tmp_path).name == "vkr-101"


def test__download__not_published__lms_error(vkr: Vkr, tmp_path: Path) -> None:
    with pytest.raises(LmsError, match="not published"):
        vkr.download(102, tmp_path)


def test__download__html_instead_of_file__lms_error(fake: FakeVkr, vkr: Vkr, tmp_path: Path) -> None:
    fake.file_status = 404
    with pytest.raises(LmsError, match="HTTP 404"):
        vkr.download(101, tmp_path)


def test__download__foreign_host__refused(fake: FakeVkr, vkr: Vkr, tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setitem(fv.DETAIL_A, "file", {"url": "https://evil.example/x"})
    with pytest.raises(UnsafeRedirectError, match=r"evil\.example"):
        vkr.download(101, tmp_path)
    assert not any(path.startswith("evil") for path, _, _ in fake.calls)


def test__download__too_big__removed(fake: FakeVkr, vkr: Vkr, tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr("hse_lms.vkr._MAX_FILE", 4)
    with pytest.raises(LmsError, match="larger than"):
        vkr.download(101, tmp_path)
    assert list(tmp_path.iterdir()) == []


def test__download__network_error__lms_error(tmp_path: Path) -> None:
    fake = FakeVkr()

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.url.host == "lms.hse.ru":
            raise httpx.ReadTimeout("slow")
        return fake.handler(request)

    with pytest.raises(LmsError, match="ReadTimeout"):
        Vkr(transport=httpx.MockTransport(flaky), min_interval=0).download(101, tmp_path)


# ---------------------------------------------------------------- CLI


@pytest.fixture
def cli_fake(fake: FakeVkr, monkeypatch: pytest.MonkeyPatch) -> FakeVkr:
    monkeypatch.setattr(cli, "Vkr", lambda: make_vkr(fake))
    return fake


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (
            ["vkr", "search", "--student", "Тестов", "--level", "master", "--no-full-text"],
            "[101] 2024 | Модель прогнозирования спроса | Тестов Тест Тестович | Руководителев Р. Р.",
        ),
        (["vkr", "search"], "12 works, page 1 of 2"),
        (["vkr", "--json", "search", "--page", "2"], '"pages": 2'),
        (["vkr", "work", "101"], "full text: https://lms.hse.ru/"),
        (["vkr", "work", "102"], "full text: not published"),
        (["vkr", "work", "101", "--en"], "Demand forecasting model"),
        (["vkr", "--json", "work", "101"], '"abstract": "Цель работы'),
        (["vkr", "filters"], "years: 2024, 2023"),
        (["vkr", "filters", "--search", "пермь"], "НИУ ВШЭ - Пермь [2]\n  Пермский факультет [2001]"),
        (["vkr", "filters", "--search", "биолог"], "programmes:\n  Анализ данных в биологии [p14]"),
        (["vkr", "filters", "--search", "zzz"], "nothing matches"),
        (["vkr", "--json", "filters"], '"campuses"'),
        (["vkr", "suggest", "supervisor", "Р"], "Руководителев Р. Р."),
        (["vkr", "--json", "suggest", "title", "м"], '"Модель прогнозирования спроса"'),
    ],
)
def test__cli__vkr(cli_fake: FakeVkr, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str) -> None:
    cli.main(argv)
    assert expected in capsys.readouterr().out


def test__cli__vkr_download(cli_fake: FakeVkr, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    cli.main(["vkr", "download", "101", "-o", str(tmp_path)])
    assert capsys.readouterr().out.strip() == str(tmp_path / "testov_model.docx")


def test__cli__vkr_error__exits_with_message(cli_fake: FakeVkr) -> None:
    with pytest.raises(SystemExit, match="LmsError: no graduation thesis with id 5"):
        cli.main(["vkr", "work", "5"])


# ---------------------------------------------------------------- MCP


def _text(server: Any, name: str, args: dict[str, Any]) -> str:
    return "\n".join(c.text for c in asyncio.run(server.call_tool(name, args)).content)


def test__mcp__vkr_tools(fake: FakeVkr, tmp_path: Path) -> None:
    # Arrange
    server = build_server(vkr=make_vkr(fake), download_dir=tmp_path, disabled_tools="", read_only=False)

    # Act
    tools = {t.name: t for t in asyncio.run(server.list_tools()) if t.name.startswith("vkr_")}
    found = json.loads(_text(server, "vkr_search", {"program": "биолог", "min_rating": 10, "level": "master"}))
    work = _text(server, "vkr_get_work", {"work_id": 101, "lang": "en"})
    every = json.loads(_text(server, "vkr_list_filters", {}))
    some = json.loads(_text(server, "vkr_list_filters", {"search": "гуманитар"}))
    campus = json.loads(_text(server, "vkr_list_filters", {"search": "москва"}))
    names = _text(server, "vkr_suggest", {"kind": "student", "query": "Т", "limit": 1})
    saved = json.loads(_text(server, "vkr_download_work", {"work_id": 101}))

    # Assert
    assert set(tools) == {"vkr_search", "vkr_get_work", "vkr_list_filters", "vkr_suggest", "vkr_download_work"}
    assert all(t.annotations.destructive_hint is False for t in tools.values())
    assert fake.calls[1][1] == {"program": "p14", "rating": "10", "level": "2"}
    assert found["total"] == 12
    assert "Demand forecasting model" in work
    assert len(every["programs"]) == 3
    assert some["programs"] == []
    assert [c["id"] for c in some["campuses"]] == ["1"]
    assert [f["value"] for f in some["campuses"][0]["faculties"]] == ["1002"]
    assert len(campus["campuses"][0]["faculties"]) == 2
    assert "Тестов" in names
    assert saved["path"] == str(tmp_path / "vkr" / "testov_model.docx")
    assert saved["size"] == len(DOCX)


def test__mcp__vkr_error__tool_error(fake: FakeVkr) -> None:
    server = build_server(vkr=make_vkr(fake), disabled_tools="", read_only=False)
    with pytest.raises(ToolError, match="no graduation thesis with id 5"):
        asyncio.run(server.call_tool("vkr_get_work", {"work_id": 5}))


def test__mcp__vkr_tools_stay_in_read_only_mode(fake: FakeVkr) -> None:
    server = build_server(vkr=make_vkr(fake), disabled_tools="", read_only=True)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {"vkr_search", "vkr_download_work"} <= names
