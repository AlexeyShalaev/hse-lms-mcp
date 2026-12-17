"""lk.hse.ru (SmartPoint) on top of the fake edu.hse.ru + Keycloak. Shapes follow the live API; data is made up."""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

import httpx

from hse_lms import Lk, Lms
from tests.unit.fake_lms import KC_LOGIN, FakeLms

EMAIL = "student@edu.hse.ru"


def jwt(email: str | None = EMAIL, ttl: int = 86400) -> str:
    def part(d: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

    claims: dict[str, Any] = {"azp": "elk", "exp": int(time.time()) + ttl}
    if email:
        claims["email"] = email
    return f"{part({'alg': 'RS256'})}.{part(claims)}.sig"


def landing(token: str) -> str:
    return (
        f"<script>const accessToken = '{token}';const idToken = 'x.y.z';"
        "localStorage.setItem('access_token', accessToken);location.assign('/');</script>"
    )


USER = {
    "external_id": "000",
    "first_name": "Тест",
    "last_name": "Студентов",
    "middle_name": "",
    "email": EMAIL,
    "phone_pep": "+70000000000",
    "roles": ["dpo", "stud"],
    "target_groups": ["all", "stud"],
    "pageTree": [
        {
            "page_id": 1,
            "signature": "elk.main",
            "block_name": "Главная",
            "url": "/",
            "is_in_menu": True,
            "ui_item_type": "Page",
            "widgets": [{"block_name": "Баннер"}, {"signature": "elk.main.schedule"}, {"block_name": ""}],
        },
        {"page_id": 29, "signature": "elk.schedule", "block_name": "Расписание", "url": "schedule", "is_in_menu": True,
         "ui_item_type": "Page", "widgets": []},
        {"page_id": 529, "signature": "dpo.basket", "block_name": "Корзина", "url": "/basket", "ui_item_type": "Page"},
        {"page_id": 749, "signature": "elk.multisearch.widget", "block_name": "Поиск", "ui_item_type": "Widget"},
        "junk",
    ],
}  # fmt: skip
PROGRAMS = [
    {
        "student_id": "1",
        "learn_program": "Системная и программная инженерия",
        "course_number": 1,
        "group_name": "МТСТ261",
        "faculty": "факультет компьютерных наук",
        "study_form": "очная форма обучения",
        "study_level": "Магистратура",
        "status": "Активен",
        "percentile": None,
        "place_group_op": 3,
        "place_group_op_total": 40,
        "gpa": 8.5,
        "credits": "30",
        "rating": None,
        "filial": "Москва",
    },
    {"learn_program": "Программная инженерия", "course_number": "4", "status": "Выпуск", "place_group_op": 7},
    "junk",
]
D0 = date(2026, 12, 17)


def lesson(name: str, begin: str, room: str = "D510", url: str | None = None) -> dict[str, Any]:
    return {
        "auditorium": room,
        "building": "Покровский б-р, д.11",
        "name": name,
        "lesson_type": "Лекция",
        "begin_time": begin,
        "end_time": "12:30",
        "lecturer": "Иванов Иван Иванович",
        "parent_schedule": "СПИ 1 курс",
        "url1": url,
        "url1_description": "Zoom" if url else None,
        "url2": None,
    }


SCHEDULE = {
    D0: [lesson("Seminar", "19:40")],
    D0 + timedelta(days=2): [lesson("Formal methods", "13:00"), lesson("Formal methods", "11:10", url="https://z.example/1")],
    D0 + timedelta(days=9): [lesson("Formal methods", "11:10")],
    D0 + timedelta(days=20): [lesson("Exam", "10:00", room="")],
}  # fmt: skip
GRANTS = [
    {"grant_name": "Академическая стипендия", "order_name": "Приказ 1 от 01.09.2026", "expiration_date": "2027-01-01"}
]
NOTIFICATIONS = [
    {"id": 3, "title": "Уведомление", "is_read": False, "is_important": True, "date": "2026-12-01",
     "text": "<p>Изменился статус заявки №<a href='https://bpm.hse.ru/Runtime/Form/X/?RequestGUID=g'>2514837</a>.</p><br>"},
    {"id": 2, "title": "Plain", "is_read": True, "date": "bad", "text": "just  text &amp; more"},
    {"id": 1, "title": "Old", "is_read": True, "date": "2025-01-01", "text": None},
]  # fmt: skip
NEWS = [
    {"title": "&laquo;Научная инициатива&raquo;", "url": "https://www.hse.ru/news/1.html", "date": "2026-12-16"},
    {"title": "Second", "url": None, "date": None},
]
CLAIMS = [
    {
        "num": "2514837",
        "text": "Заявка на сбор данных о воинском учёте",
        "service": "Заявка на сбор данных о воинском учёте",
        "executor_fio": "",
        "created_by_email": EMAIL,
        "created_by_fio": "Студентов Тест",
        "state_name": "Удалено",
        "active": "0",
        "created": "2026-08-26T16:52:16+03:00",
        "updated": "bad",
        "url": "https://bpm.hse.ru/Runtime/Runtime/Form/ARMY__f__RequestByStudentView/?RequestGUID=g</link>"
        "<display>Форма</display></hyperlink>",
        "priority": "high",
    },
    {"num": "77", "text": "<b>Выписка</b>", "state_name": "Выполнено", "active": "1", "url": "https://pmo.hse.ru/x"},
]
TASKS = [{"id": 5, "name": "Согласовать", "active": True, "url": None, "step": 2}]


@dataclass
class FakeLk(FakeLms):
    tokens: set[str] = field(default_factory=set)
    kc_lk: bool = False
    land_path: str = "/api/keycloak-auth/"
    land_html: str | None = None
    token_email: str | None = EMAIL
    lk_logins: int = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "saml.hse.ru" and req.url.params.get("client_id") == "elk":
            self.kc_lk = True
        if self.kc_lk and host == "saml.hse.ru":
            self.log.append((req.method, host, path))
            if req.method == "POST":
                self.password_posts += 1
                self.sso_alive = True
            if not self.sso_alive:
                return httpx.Response(200, text=KC_LOGIN)
            self.kc_lk = False
            return httpx.Response(
                302, headers={"location": f"https://lk.hse.ru{self.land_path}?code=c&session_state=s"}
            )
        if host == "lk.hse.ru":
            self.log.append((req.method, host, path))
            return self.lk(req)
        return super().__call__(req)

    def lk(self, req: httpx.Request) -> httpx.Response:
        path, q = req.url.path, req.url.params
        if path == "/api/keycloak-auth/":
            self.lk_logins += 1
            token = jwt(self.token_email)
            self.tokens.add(token)
            return httpx.Response(200, text=self.land_html if self.land_html is not None else landing(token))
        auth = req.headers.get("authorization", "")
        if auth.removeprefix("Bearer ") not in self.tokens:
            return httpx.Response(401, json={"message": "Unauthorized"}, headers={"access-token": "expired"})
        api = path.removeprefix("/api/")
        if api == "get-user":
            return httpx.Response(200, json=USER)
        if api == "get-academic-data":
            return httpx.Response(200, json=PROGRAMS)
        if api == "get-myschedule":
            begin = date.fromisoformat(q["begin_date"])
            days = [
                {"date": d.isoformat(), "lessons": [*v, "junk"]}
                for d, v in sorted(SCHEDULE.items())
                if begin <= d < begin + timedelta(days=7)
            ]
            return httpx.Response(200, json=[*days, "junk", {"date": None}])
        if api == "get-grants":
            return httpx.Response(200, json=[*GRANTS, "junk"])
        if api == "notifications":
            items = [n for n in NOTIFICATIONS if q.get("is_no_read") != "true" or not n["is_read"]]
            offset, limit = int(q["offset"]), int(q["limit"])
            return httpx.Response(200, json={"data": items[offset : offset + limit], "count": len(items)})
        if api == "get-notification-count":
            return httpx.Response(200, json=1)
        if api == "get-my-news":
            return httpx.Response(200, json=NEWS)
        if api in ("claims", "tasks"):
            if q.get("username") != self.token_email:
                return httpx.Response(403, json={"message": "forbidden"})
            data = CLAIMS if api == "claims" else TASKS
            return httpx.Response(200, json={"data": [*data, "junk"][: int(q["limit"])], "count": len(data)})
        if api == "broken":
            return httpx.Response(200, text="<html>oops</html>")
        if api == "boom":
            return httpx.Response(500, json={})
        return httpx.Response(404, json={"message": "not found"})


def make_lk(fake: FakeLk, **lms_kwargs: Any) -> Lk:
    lms_kwargs.setdefault("session_file", None)
    lms = Lms(transport=fake.transport(), min_interval=0, use_keyring=False, **lms_kwargs)
    return Lk(lms)
