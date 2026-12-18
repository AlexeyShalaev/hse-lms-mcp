"""Public class timetable (RUZ data on www.hse.ru): programmes, groups, teachers, lessons; CLI and MCP."""

from __future__ import annotations

import asyncio
import json
from datetime import date
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from hse_lms import LmsError, Ruz, UnsafeRedirectError, cli
from hse_lms.mcp_server import build_server
from tests.unit.fake_ruz import GROUP_ID, LECTURER_ID, PERSON_ID, UNIT, FakeRuz, make_ruz

pytestmark = pytest.mark.unit

MONDAY = date(2026, 12, 14)


@pytest.fixture
def fake() -> FakeRuz:
    return FakeRuz()


@pytest.fixture
def ruz(fake: FakeRuz) -> Ruz:
    return make_ruz(fake)


def _lesson_calls(fake: FakeRuz) -> list[dict[str, str]]:
    return [q for method, path, q in fake.calls if path.endswith("/lessons")]


# ---------------------------------------------------------------- lessons


def test__schedule__group__params_and_parsed_lessons(fake: FakeRuz, ruz: Ruz) -> None:
    # Act
    lessons = ruz.schedule("group", GROUP_ID, MONDAY, 6)

    # Assert
    assert _lesson_calls(fake) == [
        {"fromdate": "2026.12.14", "todate": "2026.12.19", "groupoid": str(GROUP_ID), "receiverType": "3"}
    ]
    a, b = lessons
    assert (a.id, a.day, a.begin, a.end, a.pair) == (11, MONDAY, "09:30", "10:50", 1)
    assert a.discipline == "Тестовая дисциплина (рус)"
    assert (a.kind, a.auditorium, a.auditorium_id, a.building, a.online) == (
        "Лекция",
        "A101",
        301,
        "Тестовая ул., д.1",
        False,
    )
    assert [(p.id, p.name, p.rank, p.email) for p in a.lecturers] == [
        (LECTURER_ID, "Преподавателев Пётр Петрович", "Доцент", "teacher@example.org"),
        (None, "Ассистентов А. А.", None, None),
    ]
    assert [(g.id, g.name) for g in a.groups] == [(GROUP_ID, "ТСТ261"), (1002, "ТСТ262")]
    assert (a.stream, a.subgroup) == ("Поток_ТСТ", None)
    assert a.links == ["Ссылка на занятие: https://meet.example.org/j/1"]
    assert a.note == "Аудитория изменена"
    assert (b.day, b.online, b.subgroup, b.links, b.note) == (
        date(2026, 12, 15),
        True,
        "ТСТ261-1",
        ["https://meet.example.org/j/2"],
        None,
    )
    assert [(g.id, g.name) for g in b.groups] == [(GROUP_ID, "ТСТ261")]
    assert [p.id for p in b.lecturers] == [502]


def test__schedule__long_period__split_into_180_day_windows(fake: FakeRuz, ruz: Ruz) -> None:
    lessons = ruz.schedule("group", GROUP_ID, date(2026, 9, 1), 366)
    windows = [(q["fromdate"], q["todate"]) for q in _lesson_calls(fake)]
    assert windows == [
        ("2026.09.01", "2027.02.27"),
        ("2027.02.28", "2027.08.26"),
        ("2027.08.27", "2027.09.01"),
    ]
    assert [x.id for x in lessons] == [11, 12]


def test__schedule__unknown_id_or_no_classes__empty(ruz: Ruz) -> None:
    assert ruz.schedule("group", 5, MONDAY) == []
    assert ruz.schedule("lecturer", 5, MONDAY) == []
    assert ruz.schedule("group", GROUP_ID, date(2027, 1, 4)) == []


def test__schedule__lecturer_and_english(fake: FakeRuz) -> None:
    r = make_ruz(fake, lang="en")
    assert [x.id for x in r.schedule("lecturer", LECTURER_ID, MONDAY)] == [11]
    assert _lesson_calls(fake)[-1] == {
        "fromdate": "2026.12.14",
        "todate": "2026.12.20",
        "lectureroid": str(LECTURER_ID),
        "receiverType": "1",
        "language": "2",
    }
    assert repr(r) == "Ruz(lang='en')"


def test__schedule__person__all_lecturer_ids_merged(fake: FakeRuz, ruz: Ruz) -> None:
    lessons = ruz.schedule("person", PERSON_ID, MONDAY)
    assert [x.id for x in lessons] == [11]
    assert [q["lectureroid"] for q in _lesson_calls(fake)] == [str(LECTURER_ID), "503"]


def test__schedule__default_start_is_today(fake: FakeRuz, ruz: Ruz) -> None:
    ruz.schedule("group", 5)
    assert _lesson_calls(fake)[-1]["fromdate"] == f"{date.today():%Y.%m.%d}"  # noqa: DTZ011


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (("group", 1, MONDAY, 0), "days is from 1 to 366"),
        (("group", 1, MONDAY, 367), "days is from 1 to 366"),
        (("room", 1, MONDAY, 7), "kind is"),
    ],
)
def test__schedule__bad_args__value_error(ruz: Ruz, args: tuple[Any, ...], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        ruz.schedule(*args)


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (
            {"Count": 0, "Lessons": None, "StatusCode": {"Code": 400, "Description": "Поле start не является датой."}},
            "не является датой",
        ),
        ({"StatusCode": {"Code": 7}}, "refused: 7"),
        ("text", "unexpected answer"),
    ],
)
def test__schedule__site_refuses__lms_error(fake: FakeRuz, ruz: Ruz, reply: Any, error: str) -> None:
    fake.lessons_reply = reply
    with pytest.raises(LmsError, match=error):
        ruz.schedule("group", GROUP_ID, MONDAY)


def test__schedule__bare_list_answer__accepted(fake: FakeRuz, ruz: Ruz) -> None:
    fake.lessons_reply = [{"lessonOid": 1, "date": "2026-12-14", "beginLesson": "09:30", "endLesson": "10:50"}]
    (x,) = ruz.schedule("group", GROUP_ID, MONDAY)
    assert (x.id, x.discipline, x.lecturers, x.groups) == (1, "", [], [])


def test__transport__site_down_html_or_broken_json__lms_error() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    def html(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>", headers={"content-type": "text/html"})

    def broken(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="{", headers={"content-type": "application/json"})

    with pytest.raises(LmsError, match=r"www\.hse\.ru is unreachable: ConnectError"):
        Ruz(transport=httpx.MockTransport(down), min_interval=0).schedule("group", 1, MONDAY)
    with pytest.raises(LmsError, match="HTTP 200"):
        Ruz(transport=httpx.MockTransport(html), min_interval=0).settings(1)
    with pytest.raises(LmsError, match="broken JSON"):
        Ruz(transport=httpx.MockTransport(broken), min_interval=0).settings(1)


def test__init__bad_lang__value_error() -> None:
    with pytest.raises(ValueError, match="lang"):
        Ruz(lang="de")  # type: ignore[arg-type]


def test__pacing__waits_between_requests(fake: FakeRuz, monkeypatch: pytest.MonkeyPatch) -> None:
    slept: list[float] = []
    monkeypatch.setattr("hse_lms.ruz.time.sleep", slept.append)
    with Ruz(transport=httpx.MockTransport(fake.handler), min_interval=60) as r:
        r.settings(UNIT)
        r.lecturer_pages([1])
    assert len(slept) == 1 and slept[0] > 59


# ---------------------------------------------------------------- programmes and groups


def test__programs__query_sent_and_duplicates_dropped(fake: FakeRuz, ruz: Ruz) -> None:
    found = ruz.programs(" тестовые ", level="bachelor", limit=5)
    assert fake.calls[-1][1] == "www.hse.ru/n/gql"
    assert fake.bodies[-1]["variables"] == {"page": 1, "pageSize": 5, "type": "ba", "q": "тестовые", "lang": "ru"}
    assert [(p.id, p.level, p.campus, p.url) for p in found] == [
        (1, "ba", "Москва", "https://www.hse.ru/ba/test/"),
        (4, "ma", None, "https://spb.hse.ru/ma/test/"),
    ]
    assert len(ruz.programs("тест", limit=1)) == 1
    assert fake.bodies[-1]["variables"]["type"] is None


@pytest.mark.parametrize(
    ("kwargs", "error"), [({"query": " "}, "query is empty"), ({"query": "x", "level": "phd"}, "level is")]
)
def test__programs__bad_args__value_error(ruz: Ruz, kwargs: dict[str, Any], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        ruz.programs(**kwargs)


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        ({"errors": [{"message": "boom"}]}, "refused the educationPrograms query: boom"),
        ({"data": {"educationPrograms": None}}, "no data"),
        ([1], "no data"),
    ],
)
def test__programs__graphql_errors__lms_error(fake: FakeRuz, ruz: Ruz, reply: Any, error: str) -> None:
    fake.gql_reply = reply
    with pytest.raises(LmsError, match=error):
        ruz.programs("тест")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.hse.ru/ba/test/",
        "https://www.hse.ru/ba/test/timetable?x=1#top",
        "ba/test",
        "https://www.hse.ru/ba/moved",
    ],
)
def test__program__groups_pairs_modules(fake: FakeRuz, ruz: Ruz, url: str) -> None:
    # Act
    tt = ruz.program(url)

    # Assert
    assert tt.title == "Тестовые науки"
    assert tt.url == "https://www.hse.ru/ba/test/timetable"
    assert (tt.unit, tt.campus) == (UNIT, "msk")
    assert [(c.course, [(g.name, g.id) for g in c.groups]) for c in tt.courses] == [
        ("1 курс", [("ТСТ261", GROUP_ID), ("ТСТ262", 1002)]),
        ("2 курс", [("ТСТ251", 1003)]),
    ]
    assert [(p.number, p.begin, p.end) for p in tt.pairs] == [(1, "09:30", "10:50"), (2, "11:10", "12:30")]
    assert [m.name for m in tt.modules] == ["1 модуль", "2 модуль"]
    assert tt.modules[1].end == date(2026, 12, 31)


def test__program__settings_cached_and_page_without_unit(fake: FakeRuz, ruz: Ruz) -> None:
    ruz.program("https://www.hse.ru/ba/test/")
    ruz.program("https://www.hse.ru/ba/test/")
    plain = ruz.program("https://www.hse.ru/ba/plain/")
    assert sum(path.endswith(f"/settings/{UNIT}") for _, path, _ in fake.calls) == 1
    assert (plain.title, plain.unit, plain.pairs, plain.courses[0].groups[0].id) == ("Расписание", None, [], 1004)


@pytest.mark.parametrize(
    ("url", "error", "exc"),
    [
        ("https://www.hse.ru/ba/none/", "no such page", LmsError),
        ("https://www.hse.ru/ba/empty/", "no timetable with study groups", LmsError),
        ("https://www.hse.ru/ba/down/", "HTTP 503", LmsError),
        ("https://www.hse.ru/ba/loop/", "too many redirects", LmsError),
        ("https://www.hse.ru/ba/away/", "not an HSE page", UnsafeRedirectError),
        ("http://www.hse.ru/ba/test/", "not an HSE page", UnsafeRedirectError),
        ("https://hse.ru.evil.example/ba/", "not an HSE page", UnsafeRedirectError),
    ],
)
def test__program__bad_pages__errors(ruz: Ruz, url: str, error: str, exc: type[Exception]) -> None:
    with pytest.raises(exc, match=error):
        ruz.program(url)


def test__settings__not_a_dict__lms_error(fake: FakeRuz) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[1], headers={"content-type": "application/json"})

    with pytest.raises(LmsError, match="unexpected timetable settings"):
        Ruz(transport=httpx.MockTransport(handler), min_interval=0).settings(1)


# ---------------------------------------------------------------- teachers


def test__teachers__search_and_positions(fake: FakeRuz, ruz: Ruz) -> None:
    found = ruz.teachers(" Преп ", limit=5)
    assert fake.calls[-1][1] == "www.hse.ru/n/gqlu"
    assert fake.bodies[-1]["variables"] == {"search": "Преп", "language": "ru", "limit": 5, "offset": 0}
    a, b = found
    assert (a.person_id, a.name, a.url) == (
        PERSON_ID,
        "Преподавателев Пётр Петрович",
        "https://www.hse.ru/org/persons/7001/",
    )
    assert a.positions == ["Доцент, Факультет тестов, Кафедра проверок", "Профессор"]
    assert (b.url, b.positions) == ("https://www.hse.ru/org/persons/7002", [])


def test__teachers__short_query__value_error(ruz: Ruz) -> None:
    with pytest.raises(ValueError, match="at least 3 letters"):
        ruz.teachers("Пр")


def test__lecturer_ids__from_staff_page(ruz: Ruz) -> None:
    assert ruz.lecturer_ids(PERSON_ID) == [LECTURER_ID, 503]
    with pytest.raises(LmsError, match="staff member 7002 has no timetable"):
        ruz.lecturer_ids(7002)


def test__lecturer_pages__ids_to_urls(fake: FakeRuz, ruz: Ruz) -> None:
    assert ruz.lecturer_pages([]) == {}
    pages = ruz.lecturer_pages([LECTURER_ID, LECTURER_ID, 0])
    assert pages == {LECTURER_ID: f"https://www.hse.ru/org/persons/{LECTURER_ID}"}
    assert fake.calls[-1][1] == "www.hse.ru/n/api/timetable2/lecturer"


def test__lecturer_pages__odd_answer__empty() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[1], headers={"content-type": "application/json"})

    assert Ruz(transport=httpx.MockTransport(handler), min_interval=0).lecturer_pages([1]) == {}


# ---------------------------------------------------------------- CLI


@pytest.fixture
def cli_fake(fake: FakeRuz, monkeypatch: pytest.MonkeyPatch) -> FakeRuz:
    monkeypatch.setattr(cli, "Ruz", lambda lang="ru": make_ruz(fake, lang=lang))
    return fake


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["ruz", "programs", "тест"], "Тестовые науки | ba | Москва | Очная | https://www.hse.ru/ba/test/"),
        (["ruz", "--json", "programs", "тест", "--level", "master"], '"level": "ba"'),
        (["ruz", "program", "https://www.hse.ru/ba/test/"], "1 курс:\n  ТСТ261 [1001]\n  ТСТ262 [1002]"),
        (["ruz", "program", "ba/test"], "pairs: 1 09:30-10:50, 2 11:10-12:30"),
        (["ruz", "--json", "program", "ba/test"], '"campus": "msk"'),
        (["ruz", "teachers", "Преп"], "[7001] Преподавателев Пётр Петрович | Доцент, Факультет тестов"),
        (["ruz", "--json", "teachers", "Преп"], '"person_id": 7001'),
        (
            ["ruz", "schedule", "group", "1001", "--from", "2026-12-14", "--days", "6"],
            "Mon 14.12 09:30-10:50 | A101     | Лекция         | Тестовая дисциплина (рус) | Преподавателев",
        ),
        (["ruz", "schedule", "group", "1001", "--from", "2026-12-14"], "| Online   | Семинар"),
        (["ruz", "--json", "schedule", "person", "7001", "--from", "2026-12-14"], '"discipline": "Тестовая'),
        (["ruz", "schedule", "lecturer", "5"], "no lessons in this period"),
    ],
)
def test__cli__ruz(cli_fake: FakeRuz, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str) -> None:
    cli.main(argv)
    assert expected in capsys.readouterr().out


def test__cli__ruz_nothing_found(cli_fake: FakeRuz, capsys: pytest.CaptureFixture[str]) -> None:
    cli_fake.gql_reply = {"data": {"educationPrograms": {"results": []}, "orgPersons": {"persons": []}}}
    cli.main(["ruz", "programs", "zzz"])
    cli.main(["ruz", "--en", "teachers", "zzz"])
    assert capsys.readouterr().out == "nothing found\nnothing found\n"
    assert cli_fake.bodies[-1]["variables"]["language"] == "en"


def test__cli__ruz_error__exits_with_message(cli_fake: FakeRuz) -> None:
    with pytest.raises(SystemExit, match="ValueError: type at least 3 letters"):
        cli.main(["ruz", "teachers", "Пр"])


# ---------------------------------------------------------------- MCP


def _text(server: Any, name: str, args: dict[str, Any]) -> str:
    return "\n".join(c.text for c in asyncio.run(server.call_tool(name, args)).content)


def test__mcp__ruz_tools(fake: FakeRuz) -> None:
    # Arrange
    server = build_server(ruz=make_ruz(fake), disabled_tools="", read_only=True)

    # Act
    tools = {t.name: t for t in asyncio.run(server.list_tools()) if t.name.startswith("ruz_")}
    programs = _text(server, "ruz_search_programs", {"query": "тест", "level": "master", "limit": 1})
    program = json.loads(_text(server, "ruz_get_program", {"url": "https://www.hse.ru/ba/test/"}))
    teachers = _text(server, "ruz_search_teachers", {"query": "Преп"})
    lessons = _text(server, "ruz_get_schedule", {"kind": "group", "id": GROUP_ID, "start": "2026-12-14", "days": 6})

    # Assert
    assert set(tools) == {"ruz_search_programs", "ruz_get_program", "ruz_search_teachers", "ruz_get_schedule"}
    assert all(t.annotations.read_only_hint is True for t in tools.values())
    assert fake.bodies[0]["variables"]["type"] == "ma"
    assert '"url": "https://www.hse.ru/ba/test/"' in programs
    assert program["courses"][0]["groups"][0] == {"id": GROUP_ID, "name": "ТСТ261"}
    assert "Преподавателев Пётр Петрович" in teachers
    assert "Онлайн-курс" in lessons


def test__mcp__ruz_error__tool_error(fake: FakeRuz) -> None:
    server = build_server(ruz=make_ruz(fake), disabled_tools="", read_only=False)
    with pytest.raises(ToolError, match="no such page"):
        asyncio.run(server.call_tool("ruz_get_program", {"url": "https://www.hse.ru/ba/none/"}))
