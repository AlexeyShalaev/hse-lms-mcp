"""An in-memory courseselect.hse.ru for unit tests. Shapes follow the live API; names and ids are made up."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx

from hse_lms import Electives

TOKEN = "0123456789abcdef0123456789abcdef"
NEW_TOKEN = "fedcba9876543210fedcba9876543210"
LOGIN = "student@edu.hse.ru"
PASSWORD = "correct horse"
STUDENT = "11111111-2222-3333-4444-555555555555"
OP = "op-aaaa"
OP2 = "op-bbbb"
COURSE_A = "prop-a"
COURSE_B = "prop-b"
GROUP_A = "grp-a"
GROUP_B = "grp-b"
GROUP_C = "grp-c"
SLOT = "slot-mago"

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
            "groups": [{"id": GROUP_A, "group_name": "DE_G_1", "group_type": "Группа"}],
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
            {"id_sp": 2, "parent_id": 1, "section_name": "  Electives", "section_level": 2, "section_credits": 12},
            {
                "id": COURSE_A,
                "id_sp": 3,
                "parent_id": 2,
                "name": "      Data Engineering",
                "credits": 6,
                "type": "Предмет по выбору",
                "subject_class": "Дисциплина",
                "period1": 0,
                "period2": 0,
                "period3": 1,
                "period4": 1,
                "lang": "RU",
                "pud": "https://example.invalid/pud",
            },
            {
                "id": SLOT,
                "id_sp": 4,
                "parent_id": 1,
                "name": "Pool courses",
                "credits": 6,
                "type": "Предмет по выбору",
                "period3": 1,
                "period4": 1,
                "ddp_plan_type": 11,
                "is_show_ddp_button": 1,
            },
        ],
    },
    "credits_required": 12,
}
POOL = {
    "result": True,
    "data": [
        {
            "id": "pool-1",
            "name": "Fast MVP",
            "credits": 3,
            "campus": "Москва",
            "faculty": "Faculty of CS",
            "lang": "RU",
            "period3": 1,
            "ispaid": 0,
            "is_paid": 0,
            "audience_scope_name": "для всех кампусов НИУ ВШЭ",
            "pud": "https://example.invalid/mvp",
            "q_own": 200,
        },
        {"id": "pool-2", "name": "Law Seminar", "credits": 6, "faculty": "Faculty of Law", "period4": 1, "ispaid": 1},
    ],
}
QUOTAS = {"result": True, "data": [{"id": "pool-1", "q": 78}, {"id": "pool-2", "q": 0}]}
CATALOG = {
    "stage": 1,
    "wave": 2,
    "result": True,
    "credits_required": 0,
    "student_grade": -1,
    "data": [
        {
            "id": "cat-1",
            "name": "Venture Capital",
            "credits": 3,
            "tab_id": 3,
            "tab": "Факультативы",
            "campus": "Москва",
            "faculty": "Faculty of Economics",
            "department": "School of Finance",
            "lang_id": "Русский",
            "online": "онлайн",
            "ed_form": "без онлайн-курса",
            "modules": "{3,4}",
            "paid": 0,
            "ispaid": 0,
            "min_grade": 0,
            "max_count": 105,
            "aud_scope": "для всех",
            "pud": "https://example.invalid/vc",
            "ruz_exists": 1,
        },
        {
            "id": "cat-2",
            "name": "Paid Course",
            "credits": 6,
            "campus": "Пермь",
            "modules": "4",
            "ispaid": 1,
            "min_grade": 7,
        },
        {"name": "no id"},
    ],
}
CATALOG_Q = {"result": True, "data": [{"id": "cat-1", "q": 12, "tab_id": 3}, {"id": "cat-2", "q": 0, "tab_id": 3}]}
EXTRA = {
    "stage": 1,
    "wave": 2,
    "result": True,
    "data": [{"id": "add-1", "name": "Extra Course", "credits": 4, "tab_id": 6, "tab": "Дополнительные дисциплины"}],
}
EXTRA_Q = {"result": True, "data": [{"id": "add-1", "q": 3, "tab_id": 6}]}
MINOR_SLOT = "minor-slot-1"
MINOR_POOL = {"result": True, "data": [{"id": "minor-1", "name": "Minor Course", "credits": 6, "period1": 1}]}
MINOR_QUOTAS = {"result": True, "data": [{"id": "minor-1", "q": 4}]}
PLAN_Q = {"result": True, "data": [{"id": COURSE_A, "q": 5}]}
GROUP_LOAD = {
    "data": [{"course_id": COURSE_A, "group_id": GROUP_A, "group_filled": 2, "group_quota": 1, "waiting": 4}, {}]
}
HISTORY = [{"status": "Принята", "discipline_name": "Data Engineering", "token": "leak"}]


def _slot(day: str, group: str, name: str, kind: str = "Семинар", quota: int = 3) -> dict[str, Any]:
    return {
        "date": day,
        "time": "18:10 - 19:30",
        "type": kind,
        "place": "Main building",
        "auditorium": "R101",
        "lecturer": "Teacher T.",
        "online": {"desription": "Аудиторное", "eng_description": ""},
        "group_id": group,
        "group_name": name,
        "group_type": "Группа",
        "group_quota": quota,
        "waiting": 0,
        "enroll_status_name": None,
        "course_id": COURSE_A,
    }


SCHEDULE = {
    "data": [
        _slot("2027.01.19", GROUP_A, "DE_G_1"),
        _slot("2027.01.12", GROUP_A, "DE_G_1", kind="Лекция"),
        _slot("2027.01.13", GROUP_B, "DE_G_2", quota=0),
        _slot("2027.01.14", GROUP_C, "DE_G_3", quota=5),
    ]
}
REDIRECT = (
    "https://auth.hse.ru/adfs/oauth2/authorize?client_id=x&redirect_uri=https://courseselect.hse.ru/api/auth"
    "&response_type=id_token%20token&scope=openid%20profile&state=s&nonce=s"
)
ADFS_FORM = """<html><body><form method="post" id="loginForm" action="/adfs/oauth2/authorize?client-request-id=r">
<input id="userNameInput" name="UserName" type="email" value="">
<input id="passwordInput" name="Password" type="password">
<input id="kmsiInput" type="checkbox" name="Kmsi" value="true">
<input id="authMethod" type="hidden" name="AuthMethod" value="FormsAuthentication">
</form>%s</body></html>"""


@dataclass
class FakeCourseSelect:
    ops: list[dict[str, Any]] = field(
        default_factory=lambda: [{"id": OP, "name": "Software Engineering, year 1", "vschb": False, "campany": 3}]
    )
    token: str = TOKEN
    closed: bool = False
    api_rejects: bool = False
    password: str = PASSWORD
    adfs: str = "form"  # form | mfa | sso | evil
    exchange_cookie: bool = True
    logins: int = 0
    authed: bool = False
    posted: list[dict[str, Any]] = field(default_factory=list)
    post_reply: dict[str, Any] = field(default_factory=lambda: {"result": True, "data": None})
    calls: list[httpx.Request] = field(default_factory=list)
    minor_rows: list[dict[str, Any]] = field(default_factory=list)
    minor_chosen: list[dict[str, Any]] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        if self.closed:
            return httpx.Response(200, text="<!doctype html><html>closed</html>", headers={"content-type": "text/html"})
        if req.url.host == "auth.hse.ru":
            return self._adfs(req)
        if req.url.path == "/auth/student/redirect/":
            return httpx.Response(200, json={"url": REDIRECT})
        if req.url.path == "/auth/student/adfs/":
            if req.url.params.get("access_token") != "at":
                return httpx.Response(400, text="no token")
            cookie = {"set-cookie": f"token={self.token}; Path=/"} if self.exchange_cookie else {}
            return httpx.Response(200, text="<html></html>", headers=cookie)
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
            "disciplines2": {"3": CATALOG, "6": EXTRA}.get(q.get("v_tab_id") or "", {"result": True, "data": []}),
            "disciplines2_q": {"3": CATALOG_Q, "6": EXTRA_Q}.get(q.get("v_tab_id") or "", {"result": True, "data": []}),
            "myplan2_q": PLAN_Q,
            "myplan2_m_q": {"result": True, "data": None},
            "selected2_l_minor": {"result": True, "data": self.minor_rows},
            "selected2_o_minor": {"result": True, "data": []},
            "selectedminor_o": {"result": True, "data": self.minor_chosen or None},
            "tree_minor": {"result": True, "data": [{"id": MINOR_SLOT, "id_sp": 9}]}
            if q.get("v_minor_id") == "m-1"
            else {"result": True, "data": []},
            "getcourses_other_plans_minor": MINOR_POOL
            if q.get("v_course_id") == MINOR_SLOT
            else {"result": False, "error": "no such minor"},
            "get_courses_other_plans_quotas_minor": MINOR_QUOTAS,
            "getcourses_other_plans": POOL
            if q.get("v_course_id") == SLOT
            else {"result": False, "error": "Обратитесь к разработчику приложения"},
            "get_courses_other_plans_quotas": QUOTAS if q.get("v_parent_id") == SLOT else {"result": True, "data": []},
            "get_student_requests_status_change": HISTORY,
            "get_student_group_requests_status_change": [],
        }
        if method == "disciplines" and req.method == "POST":
            self.posted.append(json.loads(req.content))
            return httpx.Response(200, json=self.post_reply)
        if method == "schedule/peo" and req.method == "POST":
            return httpx.Response(200, json=GROUP_LOAD)
        if method == "schedule":
            return httpx.Response(200, json=SCHEDULE if q.get("p_id") == COURSE_A else {"data": []})
        if method in bodies:
            return httpx.Response(200, json=bodies[method])
        return httpx.Response(404, json={"code": "404"})

    def _adfs(self, req: httpx.Request) -> httpx.Response:
        back = {"location": "https://courseselect.hse.ru/api/auth#access_token=at&id_token=it&state=s"}
        if self.adfs == "evil":
            return httpx.Response(302, headers={"location": "https://evil.example/steal"})
        if req.method == "GET":
            if self.adfs == "sso" or self.authed:
                return httpx.Response(302, headers=back)
            if self.adfs == "mfa":
                return httpx.Response(200, text="<html><form><input name='Code'></form></html>")
            return httpx.Response(200, text=ADFS_FORM % "")
        self.logins += 1
        form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
        if form.get("UserName") == LOGIN and form.get("Password") == self.password and "Kmsi" not in form:
            self.authed = True
            return httpx.Response(302, headers={"location": "/adfs/oauth2/authorize?client-request-id=r"})
        return httpx.Response(200, text=ADFS_FORM % '<div id="errorText">Неверный идентификатор или пароль.</div>')


def make_electives(fake: FakeCourseSelect, **kwargs: Any) -> Electives:
    kwargs.setdefault("token", TOKEN)
    kwargs.setdefault("token_file", None)
    kwargs.setdefault("use_keyring", False)
    return Electives(transport=fake.transport(), min_interval=0, **kwargs)
