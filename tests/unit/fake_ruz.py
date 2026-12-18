"""A fake www.hse.ru public timetable: lessons API, settings, programme and staff pages, GraphQL catalogs."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlparse

import httpx

from hse_lms import Ruz

GROUP_ID = 1001
LECTURER_ID = 501
PERSON_ID = 7001
UNIT = 900

LESSON_A: dict[str, Any] = {
    "lessonOid": 11,
    "date": "2026-12-14",
    "beginLesson": "09:30",
    "endLesson": "10:50",
    "lessonNumberStart": 1,
    "discipline": "Тестовая   дисциплина (рус)",
    "kindOfWork": "Лекция",
    "auditorium": "A101",
    "auditoriumOid": 301,
    "building": "Тестовая ул., д.1",
    "lecturer": "Преподавателев П. П.",
    "lecturerOid": LECTURER_ID,
    "listOfLecturers": [
        {
            "lecturer": "Преподавателев П. П.",
            "lecturer_title": "Преподавателев Пётр Петрович",
            "lecturer_rank": "Доцент",
            "lecturerEmail": "teacher@example.org",
            "lecturerOid": LECTURER_ID,
        },
        {"lecturer_title": "Преподавателев Пётр Петрович", "lecturerOid": LECTURER_ID},
        {"lecturer": "Ассистентов А. А.", "lecturerOid": 0, "lecturerEmail": ""},
    ],
    "group": "ТСТ261#С#Тестовая дисциплина",
    "groupOid": GROUP_ID,
    "listGroups": [
        {"group": "ТСТ261#С#Тестовая дисциплина", "groupOid": GROUP_ID},
        {"group": "ТСТ262", "groupOid": 1002},
        {"group": "ТСТ261", "groupOid": GROUP_ID},
    ],
    "stream": "Поток_ТСТ#Л#Тестовая дисциплина",
    "subGroup": None,
    "url1": "https://meet.example.org/j/1",
    "url1_description": "Ссылка на занятие",
    "url2": "",
    "note": "https://meet.example.org/j/1",
    "note_description": "Аудитория изменена",
}
LESSON_B: dict[str, Any] = {
    "lessonOid": 12,
    "date": "2026.12.15",
    "beginLesson": "11:10",
    "endLesson": "12:30",
    "lessonNumberStart": 2,
    "discipline": "Онлайн-курс",
    "kindOfWork": "Семинар",
    "auditorium": "Online",
    "building": "ONLINE",
    "lecturer": "Ассистентов А. А.",
    "lecturerOid": 502,
    "group": "ТСТ261",
    "groupOid": GROUP_ID,
    "subGroup": "ТСТ261-1#П#x",
    "url2": "https://meet.example.org/j/2",
    "note": None,
}
BROKEN = {"lessonOid": 13, "date": "not a date", "beginLesson": "09:30", "endLesson": "10:50"}

SETTINGS = {
    "campus": "msk",
    "timetableTimings": [["09:30", "10:50"], ["11:10", "12:30"], "junk"],
    "x-time-add": 0,
    "modules": [
        {"Name": "2 модуль", "StartDate": "2026-11-01 00:00:00", "EndDate": "2026-12-31 00:00:00", "Show": 1},
        {"Name": "1 модуль", "StartDate": "2026-09-01 00:00:00", "EndDate": "2026-10-31 00:00:00", "Show": 0},
        {"Name": "без дат", "StartDate": None},
    ],
}

PROGRAM_PAGE = f"""<html><head><title>Расписание — Образовательная программа «Тестовые науки» — ВШЭ</title></head>
<body data-lang="ru" data-unit="{UNIT}"><select role="timetable-courses"><option value="1" data-groups='
  [
    ["ТСТ261", "{GROUP_ID}"],
    ["ТСТ262", "1002"],
    ["bad", "x"]
  ]
  '>1 курс</option><option value="2" data-groups='[["ТСТ251", "1003"]]'>2 курс</option>
<option value="3" data-groups='not json'>3 курс</option></select></body></html>"""
PLAIN_PAGE = """<html><head><title>Расписание</title></head><body>
<option value="1" data-groups='[["ТСТ241", "1004"]]'>1 курс</option></body></html>"""
PERSON_PAGE = f'<html><div class="timetable" data-oids="[{LECTURER_ID}, 503]" style="display: none;"></div></html>'

PROGRAMS = {
    "total": 3,
    "results": [
        {
            "id": 1,
            "title": "Тестовые науки",
            "type": "ba",
            "campusLabel": "Москва",
            "learningFormLabel": "Очная",
            "url": "https://www.hse.ru/ba/test/",
        },
        {
            "id": 2,
            "title": "Тестовые науки",
            "type": "ba",
            "campusLabel": "Москва",
            "learningFormLabel": "Очная",
            "url": "https://www.hse.ru/ba/test/",
        },
        {"id": 3, "title": "Без ссылки", "url": None},
        {"id": 4, "title": "Тестовые науки", "type": "ma", "url": "https://spb.hse.ru/ma/test/"},
    ],
}
PERSONS = {
    "persons": [
        {
            "id": PERSON_ID,
            "title": "Преподавателев Пётр Петрович",
            "url": "https://www.hse.ru/org/persons/7001/",
            "positions": [
                {"title": ["Доцент"], "units": [{"title": "Факультет тестов"}, {"title": "Кафедра проверок"}]},
                {"title": "Профессор", "units": []},
                {"title": [], "units": []},
            ],
        },
        {"id": 7002, "title": "Преподавателева Анна", "url": None, "positions": None},
        {"id": None, "title": "без id"},
    ]
}


class FakeRuz:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, str]]] = []
        self.bodies: list[dict[str, Any]] = []
        self.lessons_reply: Any = None
        self.gql_reply: Any = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = urlparse(str(request.url))
        q = dict(parse_qsl(url.query))
        self.calls.append((request.method, f"{url.hostname}{url.path}", q))
        if request.method == "POST":
            body = json.loads(request.content)
            self.bodies.append(body)
            if self.gql_reply is not None:
                return self._json(self.gql_reply)
            field = "orgPersons" if url.path == "/n/gqlu" else "educationPrograms"
            return self._json({"data": {field: PERSONS if field == "orgPersons" else PROGRAMS}})
        path = url.path
        if path == "/n/api/timetable2/lessons":
            return self._lessons(request, q)
        if path == f"/n/api/timetable2/settings/{UNIT}":
            return self._json(SETTINGS)
        if path == "/n/api/timetable2/lecturer":
            oids = [v for k, v in parse_qsl(url.query) if k == "oid"]
            return self._json({o: {"url": f"https://www.hse.ru/org/persons/{o}"} for o in oids if o != "0"} | {"x": 1})
        pages = {
            "/ba/test/timetable": PROGRAM_PAGE,
            "/ba/plain/timetable": PLAIN_PAGE,
            "/ba/empty/timetable": "<html>nothing</html>",
            f"/org/persons/{PERSON_ID}": PERSON_PAGE,
            "/org/persons/7002": "<html>no timetable</html>",
        }
        if path == "/ba/moved/timetable":
            return httpx.Response(301, headers={"location": "/ba/test/timetable"})
        if path == "/ba/loop/timetable":
            return httpx.Response(302, headers={"location": "/ba/loop/timetable"})
        if path == "/ba/away/timetable":
            return httpx.Response(302, headers={"location": "https://evil.example/x"})
        if path == "/ba/down/timetable":
            return httpx.Response(503, text="busy")
        if path in pages:
            return httpx.Response(200, text=pages[path], headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404, text="<html>not found</html>", headers={"content-type": "text/html"})

    def _lessons(self, request: httpx.Request, q: dict[str, str]) -> httpx.Response:
        if self.lessons_reply is not None:
            return self._json(self.lessons_reply)
        start = date(*map(int, q["fromdate"].split(".")))
        finish = date(*map(int, q["todate"].split(".")))
        if finish > start + timedelta(days=180):
            return self._status(400, "В поле finish должна быть дата до или равняться ...")
        if q.get("groupoid") == str(GROUP_ID):
            found = [x for x in (LESSON_A, LESSON_B, BROKEN, "junk") if not isinstance(x, dict) or _inside(x, q)]
            if not [x for x in found if isinstance(x, dict) and x is not BROKEN]:
                return self._status(21, "Не определены данные по группе")
            return self._json({"Count": len(found), "Lessons": found, "StatusCode": {"Code": 0, "Description": "OK"}})
        if q.get("lectureroid") in (str(LECTURER_ID), "503"):
            found = [x for x in (LESSON_A,) if _inside(x, q)]
            return self._json({"Count": len(found), "Lessons": found, "StatusCode": {"Code": 0}})
        return self._status(22 if "lectureroid" in q else 21, "Не определены данные")

    def _status(self, code: int, text: str) -> httpx.Response:
        return self._json({"Count": 0, "Lessons": None, "StatusCode": {"Code": code, "Description": text}})

    @staticmethod
    def _json(data: Any) -> httpx.Response:
        return httpx.Response(
            200, content=json.dumps(data).encode(), headers={"content-type": "application/json; charset=utf-8"}
        )


def _inside(lesson: dict[str, Any], q: dict[str, str]) -> bool:
    day = lesson["date"][:10].replace("-", ".")
    return q["fromdate"] <= day <= q["todate"]


def make_ruz(fake: FakeRuz, **kwargs: Any) -> Ruz:
    return Ruz(transport=httpx.MockTransport(fake.handler), min_interval=0, **kwargs)
