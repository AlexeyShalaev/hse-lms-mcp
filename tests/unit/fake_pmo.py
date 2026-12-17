"""pmo.hse.ru (Jira Service Management) on top of the fake edu.hse.ru + Keycloak. Shapes follow the live API."""

from __future__ import annotations

from dataclasses import dataclass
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
        if path == f"{api}/broken":
            return httpx.Response(200, text="<html>oops</html>", headers=hdr)
        if path == f"{api}/forbidden":
            return httpx.Response(403, json={}, headers=hdr)
        return httpx.Response(404, json={"errorMessage": "nope"}, headers=hdr)


def make_desk(fake: FakePmo, **lms_kwargs: Any) -> ServiceDesk:
    lms = Lms(transport=fake.transport(), min_interval=0, session_file=None, use_keyring=False, **lms_kwargs)
    return ServiceDesk(lms)
