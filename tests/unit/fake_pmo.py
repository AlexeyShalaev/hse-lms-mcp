"""pmo.hse.ru (Jira Service Management) on top of the fake edu.hse.ru + Keycloak. Shapes follow the live API."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from hse_lms import Lms, ServiceDesk
from tests.unit.fake_lms import KC_LOGIN, FakeLms

USER = "student%40edu.hse.ru"
WHEN = {"iso8601": "2023-01-16T10:01:54+0300", "friendly": "16.01.2023 10:01", "epochMillis": 1673852514000}
REQUESTS = [
    {
        "issueId": "1",
        "issueKey": "ITSUPP-1",
        "requestTypeId": "1211",
        "serviceDeskId": "81",
        "createdDate": WHEN,
        "reporter": {"emailAddress": "student@edu.hse.ru", "displayName": "Test Student"},
        "requestFieldValues": [
            {"fieldId": "summary", "label": "Тема", "value": "Cannot upload"},
            {"fieldId": "customfield_1", "label": "Формат", "value": {"value": "PDF", "child": {"value": "A4"}}},
            {"fieldId": "customfield_2", "label": "Пусто", "value": None},
            {"fieldId": "customfield_3", "label": "Список", "value": [{"name": "a"}, {"displayName": "b"}, 3]},
            {"fieldId": "customfield_4", "label": "Странное", "value": {"id": "x"}},
        ],
        "currentStatus": {"status": "Выполнено", "statusDate": {"iso8601": "bad date"}},
        "_links": {"web": "https://pmo.hse.ru/servicedesk/customer/portal/81/ITSUPP-1"},
    },
    {"issueKey": "DOOP-2", "requestFieldValues": [{"fieldId": "summary", "value": "Second"}], "currentStatus": {}},
    {
        "issueKey": "REQUEST-3",
        "requestFieldValues": [{"fieldId": "customfield_5", "label": "Формат получения", "value": "PDF"}],
        "currentStatus": {"status": "Выполнено"},
        "requestType": {"id": "77", "name": "Выписка из зачетки"},
    },
]
COMMENTS = [
    {"id": "1", "body": "Please help", "public": True, "author": {"displayName": "Test Student"}, "created": WHEN},
    {"id": "2", "body": "Fixed", "public": True, "author": {"displayName": "Support"}, "created": WHEN},
]
DESKS = [{"id": "186", "projectName": "EXTRA", "projectKey": "EXTRA", "_links": {"portal": "https://pmo.hse.ru/p/186"}}]
TYPES = [
    {"id": "3124", "name": "Получение места в общежитии", "description": "", "serviceDeskId": "186", "groupIds": ["1"]},
    {"id": "4012", "name": "Социальная стипендия", "description": "заявка", "helpText": "h", "serviceDeskId": "186"},
]
FIELDS = {
    "requestTypeFields": [
        {
            "fieldId": "customfield_17102",
            "name": "Кампус:",
            "required": True,
            "validValues": [{"value": "1", "label": "Москва"}, {"value": "2", "label": "СПб"}],
            "jiraSchema": {"type": "option"},
        },
        {"fieldId": "description", "name": "Описание", "required": False, "validValues": [], "jiraSchema": {}},
    ]
}


def schema(kind: str, items: str | None = None, custom: str | None = None) -> dict[str, Any]:
    out = {"type": kind, "items": items, "custom": custom}
    return {k: v for k, v in out.items() if v}


def opts(*labels: str) -> list[dict[str, Any]]:
    return [{"value": str(100 + i), "label": label, "children": []} for i, label in enumerate(labels)]


# A form with every kind of field seen on pmo.hse.ru (made-up names and options).
FULL_FORM = {
    "requestTypeFields": [
        {"fieldId": "summary", "name": "Тема", "required": True, "validValues": [], "jiraSchema": schema("string")},
        {
            "fieldId": "customfield_1",
            "name": "Кампус:",
            "required": True,
            "validValues": opts("Москва", "Пермь"),
            "jiraSchema": schema("option", custom="com.atlassian.jira.plugin.system.customfieldtypes:select"),
        },
        {
            "fieldId": "customfield_2",
            "name": "Документы",
            "required": False,
            "validValues": opts("Паспорт", "СНИЛС", "ИНН"),
            "jiraSchema": schema(
                "array", "option", "com.atlassian.jira.plugin.system.customfieldtypes:multicheckboxes"
            ),
        },
        {
            "fieldId": "customfield_3",
            "name": "Корпус",
            "required": False,
            "validValues": [
                {"value": "1", "label": "Покровка", "children": [{"value": "11", "label": "R", "children": []}]},
                {"value": "2", "label": "Мясницкая", "children": []},
            ],
            "jiraSchema": schema("option-with-child"),
        },
        {"fieldId": "customfield_4", "name": "Дата", "required": False, "jiraSchema": schema("date")},
        {"fieldId": "customfield_5", "name": "Когда", "required": False, "jiraSchema": schema("datetime")},
        {"fieldId": "customfield_6", "name": "Сумма", "required": False, "jiraSchema": schema("number")},
        {"fieldId": "labels", "name": "Метки", "required": False, "jiraSchema": schema("array", "string")},
        {"fieldId": "customfield_7", "name": "Куратор", "required": False, "jiraSchema": schema("user")},
        {"fieldId": "customfield_8", "name": "Наблюдатели", "required": False, "jiraSchema": schema("array", "user")},
        {"fieldId": "components", "name": "Компоненты", "required": False, "jiraSchema": schema("array", "component")},
        {
            "fieldId": "customfield_9",
            "name": "Скан",
            "required": False,
            "jiraSchema": schema("string", custom="com.apwide.document.file-field:apwide-doc-field"),
        },
        {"fieldId": "customfield_10", "name": "Тема", "required": False, "jiraSchema": schema("string")},
        {
            "fieldId": "attachment",
            "name": "Вложения",
            "required": True,
            "jiraSchema": schema("array", "attachment"),
        },
    ]
}
TRANSITIONS = [{"id": "11", "name": "Отменить запрос"}]
APPROVALS = [
    {
        "id": "5",
        "name": "Согласование руководителя",
        "finalDecision": "pending",
        "canAnswerApproval": True,
        "approvers": [{"approver": {"displayName": "Test Boss"}, "approverDecision": "pending"}, "junk"],
        "createdDate": WHEN,
    },
    {"id": "6", "name": "Готово", "finalDecision": "approved", "canAnswerApproval": False, "completedDate": WHEN},
]


def page(values: list[Any], start: int, limit: int) -> dict[str, Any]:
    chunk = values[start : start + limit]
    return {
        "size": len(chunk),
        "start": start,
        "limit": limit,
        "isLastPage": start + limit >= len(values),
        "values": chunk,
    }


@dataclass
class FakePmo(FakeLms):
    pmo_alive: bool = False
    landing_needed: bool = True
    landed: bool = False
    kc_pmo: bool = False
    limit_hits: int = 0
    page_size: int = 50
    posted: list[tuple[str, Any]] = field(default_factory=list)
    refuse: dict[str, Any] | None = None
    uploads_lost: bool = False

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "saml.hse.ru" and req.url.params.get("client_id") == "jira-pmo-openid":
            self.kc_pmo = True
        if self.kc_pmo and host == "saml.hse.ru":
            self.log.append((req.method, host, path))
            if req.method == "POST":
                self.password_posts += 1
                self.sso_alive = True
            if not self.sso_alive:
                return httpx.Response(200, text=KC_LOGIN)
            self.kc_pmo = False
            return httpx.Response(302, headers={"location": "https://pmo.hse.ru/plugins/servlet/oidc/callback?code=c"})
        if host == "pmo.hse.ru":
            self.log.append((req.method, host, path))
            return self.pmo(req)
        return super().__call__(req)

    def pmo(self, req: httpx.Request) -> httpx.Response:
        path, q = req.url.path, req.url.params
        if path == "/login.jsp":
            return httpx.Response(
                302,
                headers={
                    "location": "https://saml.hse.ru/realms/hse/protocol/openid-connect/auth?client_id=jira-pmo-openid"
                },
            )
        if path == "/plugins/servlet/oidc/callback":
            self.pmo_alive = True
            return httpx.Response(302, headers={"location": "https://pmo.hse.ru/"})
        if path == "/":
            return httpx.Response(302, headers={"location": "/servicedesk/customer/portals"})
        if path == "/servicedesk/customer/portals":
            self.landed = True
            return httpx.Response(200, text="<title>Управление услугами</title>")
        logged = self.pmo_alive and (self.landed or not self.landing_needed)
        if not logged:
            return httpx.Response(429, json={"message": "Превышено ограничение по скорости."})
        if self.limit_hits:
            self.limit_hits -= 1
            return httpx.Response(429, json={"message": "limit"}, headers={"x-ausername": USER})
        start, limit = int(q.get("start", 0)), min(int(q.get("limit", 50)), self.page_size)
        hdr = {"x-ausername": USER}
        api = "/rest/servicedeskapi"
        if req.method == "POST":
            return self.write(req, hdr)
        if path == f"{api}/request":
            vals = [r for r in REQUESTS if q.get("searchTerm", "").lower() in str(r).lower()]
            return httpx.Response(200, json=page(vals, start, limit), headers=hdr)
        if path == f"{api}/request/ITSUPP-1":
            return httpx.Response(200, json=REQUESTS[0], headers=hdr)
        if path == f"{api}/request/ITSUPP-1/comment":
            return httpx.Response(200, json=page(COMMENTS, start, limit), headers=hdr)
        if path == f"{api}/servicedesk":
            return httpx.Response(200, json=page(DESKS, start, limit), headers=hdr)
        if path == f"{api}/servicedesk/186/requesttype":
            return httpx.Response(200, json=page(TYPES, start, limit), headers=hdr)
        if path == f"{api}/servicedesk/186/requesttype/4012/field":
            return httpx.Response(200, json=FIELDS, headers=hdr)
        if path == f"{api}/request/ITSUPP-1/transition":
            return httpx.Response(200, json=page(TRANSITIONS, start, limit), headers=hdr)
        if path == f"{api}/request/ITSUPP-1/approval":
            return httpx.Response(200, json=page(APPROVALS, start, limit), headers=hdr)
        if path == f"{api}/request/DOOP-2/transition":
            return httpx.Response(200, json=page([], start, limit), headers=hdr)
        if path == f"{api}/request/NOSD-1":
            return httpx.Response(200, json={"issueKey": "NOSD-1"}, headers=hdr)
        if path == f"{api}/servicedesk/186/requesttype/5000/field":
            return httpx.Response(200, json=FULL_FORM, headers=hdr)
        if path == f"{api}/broken":
            return httpx.Response(200, text="<html>oops</html>", headers=hdr)
        if path == f"{api}/forbidden":
            return httpx.Response(403, json={}, headers=hdr)
        return httpx.Response(404, json={"errorMessage": "nope"}, headers=hdr)

    def write(self, req: httpx.Request, hdr: dict[str, str]) -> httpx.Response:
        path = req.url.path.removeprefix("/rest/servicedeskapi")
        if req.headers.get("x-atlassian-token") != "no-check":
            return httpx.Response(403, json={"message": "XSRF check failed"}, headers=hdr)
        if self.refuse is not None:
            return httpx.Response(400, json=self.refuse, headers=hdr)
        if path.endswith("/attachTemporaryFile"):
            names = [part.split('"')[0] for part in req.content.decode("latin-1").split('filename="')[1:]]
            self.posted.append((path, names))
            temp = [{"temporaryAttachmentId": f"temp{i}", "fileName": n} for i, n in enumerate(names)]
            return httpx.Response(201, json={"temporaryAttachments": temp[: 0 if self.uploads_lost else None]})
        body = json.loads(req.content or b"null")
        self.posted.append((path, body))
        if path == "/request":
            created = {
                "issueKey": "EXTRA-9",
                "_links": {"web": "https://pmo.hse.ru/servicedesk/customer/portal/186/EXTRA-9"},
            }
            return httpx.Response(201, json=created, headers=hdr)
        if path.endswith("/transition"):
            return httpx.Response(204, headers=hdr)
        if path.endswith("/approval/5"):
            return httpx.Response(200, json={**APPROVALS[0], "finalDecision": "approved"}, headers=hdr)
        return httpx.Response(201, json={"id": "1"}, headers=hdr)


def make_desk(fake: FakePmo, **lms_kwargs: Any) -> ServiceDesk:
    lms = Lms(transport=fake.transport(), min_interval=0, session_file=None, use_keyring=False, **lms_kwargs)
    return ServiceDesk(lms)
