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
ANNOUNCEMENTS = [
    {"id": 11, "title": "Read one", "is_read": True, "importance": 0, "text": "old"},
    {
        "id": 12,
        "title": "Важное",
        "summary": "Кратко",
        "importance": 1,
        "is_read": False,
        "category": "edu",
        "category_name": "Учёба",
        "source": {"title": "Учебный офис"},
        "published_at": "2026-12-10T10:00:00+03:00",
        "text": "<p>Подробнее <a href='https://www.hse.ru/x'>здесь</a></p>",
        "buttons": [{"url": "https://lk.hse.ru/y", "label": "Открыть"}, {"label": "no url"}],
    },
    {"id": 13, "title": "Pinned", "is_pinned": True, "is_read": False, "source": "Ректорат"},
    {"title": "no id"},
]
NEWS_ITEM = {
    "title": "Новость ЕЛК",
    "date": "2026-12-01",
    "hash_tag": "#елк #сервисы",
    "picture": "https://p.example/1.png",
    "text": "<p>Текст <a href='https://lk.hse.ru/z'>ссылка</a></p>",
}
PERSON = {
    "id": 101,
    "avatar": "",
    "is_mycontact": True,
    "first_name": "Пётр",
    "middle_name": "Петрович",
    "last_name": "Петров",
    "email": "ppetrov@hse.example",
    "gender_code": 1,
    "email_personal": "private@mail.example",
    "phone_mobile": "+70000000001",
    "address": {
        "phone_work": "+7 495 000-00-00",
        "phone_internal": "12345",
        "city": "Москва",
        "address": "Покровский б-р, 11",
        "room_number": "S101",
    },
    "positions": [
        {"unit_name": "Департамент", "unit_id": 7, "position_name": "Доцент", "is_laying_of_duty": False},
        "junk",
    ],
}
PERSON_FULL = {
    **PERSON,
    "birth_date": "1980-01-01",
    "birth_date_show_type_id": 2,
    "address": [
        {"city": "Москва", "room_number": "S1", "is_main": False},
        {"city": "Москва", "room_number": "S2", "is_main": True},
    ],
    "positions": [
        {
            "unit_name": "Департамент",
            "unit_id": 7,
            "position_name": "Доцент",
            "is_main": True,
            "is_laying_of_duty": True,
            "chief": {"id": 1, "first_name": "Иван", "last_name": "Главный", "middle_name": None},
        }
    ],
}
UNITS = [
    {"id": 1, "name": "Факультет", "code": "F", "sub_units_count": 2, "staff_count": 100},
    {"id": 2, "name": "Институт", "code": None, "sub_units_count": 0, "staff_count": None},
    "junk",
]
SERVICE_ROOT = [
    {
        "id": 2986,
        "url": "ELK  - ELK_CSS_DOOR",
        "name": "Центр сервиса «Студент»",
        "description": None,
        "node_kind": "folder",
        "is_myservice": False,
    },
    {
        "id": 3857,
        "url": "https://pmo.hse.ru/servicedesk/customer/portal/186/create/3148",
        "name": "Выборы",
        "node_kind": "service",
        "is_myservice": True,
    },
    {"id": 9, "url": "mailto:help@hse.example", "name": "Написать", "node_kind": "service"},
]
SERVICE_SUB = [
    {
        "id": 3288,
        "url": "/student-service/student-service-first?components=14605",
        "name": "Справка об обучении",
        "description": "Подтверждает факт обучения",
        "node_kind": "service",
        "is_myservice": False,
    },
    {"id": 3300, "url": "certificates", "name": "Заказ справок", "node_kind": "folder"},
    {"id": 3301, "url": "/abs-folder", "name": "Абсолютная", "node_kind": "folder"},
    {"id": 3302, "processId": "other-form", "components": "77", "name": "Процесс", "node_kind": "service"},
]
SEARCH_HITS = [
    {
        "category": "services",
        "data": {
            "id": 3289,
            "name": "Справка-вызов",
            "desc": "Для работодателя",
            "url": "/student-service/student-service-first?components=14624",
            "node_kind": "service",
            "path": "Центр сервиса «Студент» / Получение документов",
        },
    },
    {"category": "sections", "data": {"id": 1, "name": "Раздел"}},
]
FORM = {
    "form": {"layout": "vertical"},
    "schema": {"type": "object", "properties": {
        "intro": {"type": "void", "x-component": "Text", "x-index": 0},
        "components": {"type": "string", "x-component": "Input", "title": "Тип заявки |||| Request type", "x-index": 1,
                       "x-display": "hidden"},
        "reason": {
            "type": "string", "x-component": "Select", "title": "Основание |||| Ground", "required": True, "x-index": 3,
            "description": "Выберите |||| Choose",
            "enum": [{"label": "Аттестация |||| Exams", "value": "Аттестация"}, {"label": "", "value": 2}, {"x": 1}],
            "x-reactions": {
                "dependencies": [{"source": "components", "property": "value"}],
                "fulfill": {"run": "switch ($deps.components) { case \"14624\": $self.visible = true }"},
            },
        },
        "program": {
            "type": "string", "x-component": "Select", "title": "Программа", "required": True, "x-index": 2,
            "x-reactions": [{"dependencies": ["components"], "fulfill": {"run": "$self.value = data.program"}}],
        },
        "passport": {"type": "string", "x-component": "Input", "title": "Паспорт", "x-index": 4,
                     "x-reactions": {"dependencies": [{"source": "components"}, "junk"],
                                     "fulfill": {"run": "if ($deps.components === '99') $self.visible = true"}}},
        "box": {"type": "void", "x-component": "FormGrid", "x-index": 5, "properties": {
            "scan": {"type": "Array<object>", "x-component": "UploadElkS3", "title": "Скан", "x-index": 0}}},
        "comment": {"type": "string", "x-component": "Input.TextArea", "title": "Комментарий", "x-index": 6},
        "junk": "not a field",
    }},
}  # fmt: skip
LIMIT = {"limited": False, "allowed": True, "counted": 0, "max": 0, "left": 0, "messageRu": None, "activeClaim": None}
FAQ_ROOT = {
    "category": [
        {"id": 7, "url": "elk", "title": "Работа в ЕЛК", "description": "Как зайти"},
        {"id": 8, "url": "https://faq.example", "title": "Внешний"},
    ],
    "faq": [],
    "breadcrumbs": [],
}
FAQ_ELK = {
    "category": [],
    "breadcrumbs": [{"title": "Работа в ЕЛК", "url": "elk"}],
    "faq": [
        {
            "id": 25,
            "hash_tag": "#заявки",
            "query": "Как подать заявку?",
            "answer": "<p>Откройте <a href='https://lk.hse.ru/services'>сервисы</a></p>",
        }
    ],
}
FAQ_FOUND = [{"id": 10, "hash_tag": None, "query": "Справка", "answer": "Закажите", "category_name": "Работа в ЕЛК"}]


@dataclass
class FakeLk(FakeLms):
    tokens: set[str] = field(default_factory=set)
    kc_lk: bool = False
    land_path: str = "/api/keycloak-auth/"
    land_html: str | None = None
    token_email: str | None = EMAIL
    lk_logins: int = 0
    soon: bool = True
    ranking: bool = True
    limit: dict[str, Any] | None = field(default_factory=lambda: dict(LIMIT))
    writes: list[tuple[str, str, dict[str, str], Any]] = field(default_factory=list)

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
        found = self.more(req, api)
        if found is not None:
            return found
        if api == "broken":
            return httpx.Response(200, text="<html>oops</html>")
        if api == "boom":
            return httpx.Response(500, json={})
        return httpx.Response(404, json={"message": "not found"})

    def more(self, req: httpx.Request, api: str) -> httpx.Response | None:
        q = req.url.params
        if req.method != "GET":
            body = json.loads(req.content) if req.content else None
            self.writes.append((req.method, api, dict(q), body))
            if (body or {}).get("id") == 999 or q.get("user_id") == "999":
                return httpx.Response(500, json={})
            if api == "send-feedback":
                return httpx.Response(200, json={"error": "jira is down" if body["text"] == "fail" else None})
            return httpx.Response(200, text="" if req.method == "DELETE" else "true")
        reads: dict[str, Any] = {
            "get-top-notifications": {"data": [NOTIFICATIONS[0], {"title": "no id"}]},
            "get-mycontacts": [PERSON, "junk"],
            "get-staff-info-by-email": PERSON if q.get("email") == PERSON["email"] else {},
            "get-unit-tree": [{**UNITS[0], "sub_units": [UNITS[1], "junk"]}],
            "get-myservices2": {
                "common": [SERVICE_ROOT[1]],
                "user": [{"id": 5, "name": "Моя ссылка", "url": "https://x.example", "is_user_service": True}],
            },
            "get-popular-service": {"services": [SERVICE_SUB[0]]},
            "get-faq-by-name": FAQ_FOUND,
            "search/search-all": {"data": SEARCH_HITS, "total_hits": 2},
        }
        if api in reads:
            return httpx.Response(200, json=reads[api])
        if api == "get-myschedule-soon":
            day = (D0 + timedelta(days=2)).isoformat()
            data = (
                {"date": day, "lessons": [lesson("B", "13:00"), lesson("A", "09:30"), "junk"]}
                if self.soon
                else {"date": None}
            )
            return httpx.Response(200, json=data)
        if api == "announcements":
            offset, limit = int(q["offset"]), int(q["limit"])
            return httpx.Response(
                200, json={"data": ANNOUNCEMENTS[offset : offset + limit], "count": len(ANNOUNCEMENTS)}
            )
        if api == "get-one-my-news":
            return httpx.Response(200, json=NEWS_ITEM if q.get("url") == "elk-news-1" else {})
        if api == "get-staff-by-name-unit":
            assert q.get("query") or q.get("unit_id")
            return httpx.Response(200, json={"data": [PERSON], "count": 1})
        if api == "get-staff-info":
            return httpx.Response(200, json=PERSON_FULL if q.get("user_id") in ("101", "999") else {})
        if api == "get-units-by-parent":
            return httpx.Response(200, json=UNITS if "parent_id" not in q else UNITS[1:2])
        if api == "get-units-by-name-hr":
            hit = {**UNITS[0], "parents": [{"name": "НИУ ВШЭ"}, "junk"]}
            return httpx.Response(
                200, json={"error": "too short"} if q["query"] == "x" else {"data": [hit], "count": 1}
            )
        if api == "get-service":
            url = q["url"]
            if url == "/":
                return httpx.Response(200, json={"services": SERVICE_ROOT, "breadcrumbs": []})
            if url == "/ELK  - ELK_CSS_DOOR/":
                crumbs = [{"name": "Центр сервиса «Студент»"}, "junk"]
                return httpx.Response(200, json={"services": [*SERVICE_SUB, "junk"], "breadcrumbs": crumbs})
            return httpx.Response(404, json={})
        if api == "get-catalog-ranking":
            items = [SERVICE_SUB[0], SERVICE_ROOT[1]] if self.ranking else []
            return httpx.Response(200, json={"ranking": q["ranking"], "items": items})
        if api == "formily/get-form":
            slug = q["slug"]
            source = {"student-service-first": json.dumps(FORM, ensure_ascii=False), "broken": "{oops", "empty": "{}"}
            if slug == "dict-source":
                return httpx.Response(200, json={"data": {"source": FORM}})
            return httpx.Response(200, json={"data": {"source": source[slug]}} if slug in source else {"message": "nf"})
        if api == "/rest-api/camunda-gateway/claims/limit-status":
            assert q["processDefinitionKey"] == "studservice-mainProcess"
            return httpx.Response(200, json=self.limit) if self.limit is not None else httpx.Response(403, json={})
        if api == "get-faq":
            return httpx.Response(200, json=FAQ_ROOT if q["url"] == "/" else FAQ_ELK)
        return None


def make_lk(fake: FakeLk, **lms_kwargs: Any) -> Lk:
    lms_kwargs.setdefault("session_file", None)
    lms = Lms(transport=fake.transport(), min_interval=0, use_keyring=False, **lms_kwargs)
    return Lk(lms)
