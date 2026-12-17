"""An in-memory courseselect.hse.ru for unit tests. Shapes follow the live API; names and ids are made up."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from hse_lms import Electives

TOKEN = "0123456789abcdef0123456789abcdef"
STUDENT = "11111111-2222-3333-4444-555555555555"
OP = "op-aaaa"
OP2 = "op-bbbb"
COURSE_A = "prop-a"
COURSE_B = "prop-b"
GROUP_A = "grp-a"

USER = {
    "minor_id_sp": None,
    "email": "student@edu.hse.ru",
    "employee_id": STUDENT,
    "id": 42,
    "token": TOKEN,
    "fio": "Test Student",
    "role": 0,
    "login": None,
    "password": None,
    "campus": 0,
}
SELECTED_L = {
    "stage": 1,
    "wave": 2,
    "result": True,
    "credits_required": 12,
    "current_learn_period": 3,
    "data": [
        {
            "id": COURSE_A,
            "name": "Data Engineering",
            "credits": 6,
            "is_mandatory": False,
            "tab": "По выбору",
            "faculty": "Faculty of CS",
            "department": None,
            "lang": "ru",
            "modules": "3-4",
            "enroll_status_name": "Включена в ИУП",
            "enroll_status_id": 1,
            "pud": "https://example.invalid/pud",
        },
        {"id": COURSE_B, "name": "Not Requested", "credits": 3, "enroll_status_name": None},
    ],
}
SELECTED_O = {
    "stage": 1,
    "wave": 2,
    "result": True,
    "data": [
        {
            "id": COURSE_A,
            "course_credit": 6,
            "enroll_status_id": 1,
            "enroll_status_name": "Включена в ИУП",
            "wave": 1,
            "groups": [{"id": GROUP_A}],
            "arr_schedule_status_name": [{"status": "Включена в ИУП", "group_id": GROUP_A}],
            "special_id": 1120738,
        }
    ],
}
MYPLAN = {
    "result": True,
    "data": {
        "stage": 1,
        "wave": 2,
        "base": None,
        "variable": [
            {"id_sp": 1, "parent_id": None, "section_name": "Variable part", "section_level": 1, "section_credits": 30},
            {"id_sp": 2, "parent_id": 1, "section_name": "Electives", "section_level": 2, "section_credits": 12},
        ],
    },
    "credits_required": 12,
}
HISTORY = [{"status": "Принята", "discipline_name": "Data Engineering", "token": "leak"}]
SCHEDULE = {"data": [{"date": "2027-01-12", "time": "09:30-10:50", "kind": "Лекция"}]}


@dataclass
class FakeCourseSelect:
    ops: list[dict[str, Any]] = field(
        default_factory=lambda: [{"id": OP, "name": "Software Engineering, year 1", "vschb": False, "campany": 3}]
    )
    token: str = TOKEN
    closed: bool = False
    api_rejects: bool = False
    calls: list[httpx.Request] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if self.closed:
            return httpx.Response(200, text="<!doctype html><html>closed</html>", headers={"content-type": "text/html"})
        if req.headers.get("cookie") != f"token={self.token}":
            return httpx.Response(401, json={"code": "401", "data": None})
        method = req.url.path.removeprefix("/hse/")
        q = req.url.params
        if method == "user":
            return httpx.Response(200, json=USER)
        ids_ok = q.get("v_id") == STUDENT and q.get("v_student_id") == STUDENT
        if self.api_rejects or q.get("p_key") != self.token or not ids_ok:
            return httpx.Response(200, json={"code": "401", "data": None})
        if method == "getstudentop":
            return httpx.Response(200, json=self.ops)
        if q.get("v_op") not in {o["id"] for o in self.ops}:
            return httpx.Response(500, text="no op")
        bodies: dict[str, Any] = {
            "get_system_info": {"stage": 1, "wave": 2, "campany": 3},
            "get_student_info": {"exch": 0, "tr_level": 2, "ed_year": 1, "wave2_alt": False},
            "selected2_l": SELECTED_L,
            "selected2_o": SELECTED_O,
            "myplan2": MYPLAN,
            "get_student_requests_status_change": HISTORY,
            "get_student_group_requests_status_change": [],
        }
        if method == "schedule":
            return httpx.Response(200, json=SCHEDULE if q.get("p_id") == COURSE_A else {"data": []})
        if method in bodies:
            return httpx.Response(200, json=bodies[method])
        return httpx.Response(404, json={"code": "404"})


def make_electives(fake: FakeCourseSelect, **kwargs: Any) -> Electives:
    kwargs.setdefault("token", TOKEN)
    kwargs.setdefault("token_file", None)
    return Electives(transport=fake.transport(), min_interval=0, **kwargs)
