"""HSE service desk (pmo.hse.ru, Jira Service Management Data Center): read-only.

Login reuses the HSE Keycloak SSO session of an `Lms` client: ``pmo.hse.ru/login.jsp`` -> ``saml.hse.ru``
(client ``jira-pmo-openid``) -> ``pmo.hse.ru/plugins/servlet/oidc/callback``. Reading goes through Atlassian's
documented customer API ``/rest/servicedeskapi``. Anonymous REST calls are answered with 429, so a 429 without a
logged-in user means "log in first".

Creating requests is deliberately absent: they are official applications (scholarships, dormitory, documents).
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import quote, urljoin, urlparse

import httpx

from .client import _REDIRECT, SSO_HOST, Lms, _describe, _host_ok
from .errors import LmsError, SessionExpiredError, UnsafeRedirectError
from .models import (
    SdComment,
    SdField,
    SdFieldOption,
    SdRequest,
    SdRequestDetail,
    SdRequestType,
    ServiceDeskInfo,
)

__all__ = ["PMO_BASE", "ServiceDesk"]

PMO_HOST = "pmo.hse.ru"
PMO_BASE = f"https://{PMO_HOST}"
API = "/rest/servicedeskapi"
_PAGE = 50
_MAX_ITEMS = 500
OWNERSHIP = ("OWNED_REQUESTS", "PARTICIPATED_REQUESTS", "ALL_REQUESTS")
STATUSES = ("OPEN_REQUESTS", "CLOSED_REQUESTS", "ALL_REQUESTS")


def _when(d: Any) -> datetime | None:
    """Jira dates: ``iso8601`` like ``2023-01-16T10:01:54+0300`` (Python 3.10 needs ``+03:00``)."""
    if not isinstance(d, dict) or not d.get("iso8601"):
        return None
    raw = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", str(d["iso8601"]).replace("Z", "+00:00"))
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _flat(v: Any) -> str:
    """A Jira field value as text: options, users and lists become their labels."""
    if v is None:
        return ""
    if isinstance(v, dict):
        for k in ("value", "displayName", "name", "label"):
            if v.get(k) is not None:
                child = _flat(v.get("child"))
                return f"{v[k]} / {child}" if child else str(v[k])
        return ""
    if isinstance(v, list):
        return ", ".join(t for t in (_flat(x) for x in v) if t)
    return str(v)


def _request(d: dict[str, Any]) -> dict[str, Any]:
    fields = {
        str(f.get("label") or f.get("fieldId")): _flat(f.get("value"))
        for f in d.get("requestFieldValues") or []
        if isinstance(f, dict)
    }
    summary = next(
        (_flat(f.get("value")) for f in d.get("requestFieldValues") or [] if f.get("fieldId") == "summary"), ""
    )
    status = d.get("currentStatus") or {}
    kind = (d.get("requestType") or {}).get("name") if isinstance(d.get("requestType"), dict) else None
    return {
        "key": str(d.get("issueKey") or d.get("issueId") or ""),
        "summary": summary or kind or "",
        "request_type": kind,
        "status": status.get("status"),
        "status_date": _when(status.get("statusDate")),
        "created": _when(d.get("createdDate")),
        "service_desk_id": d.get("serviceDeskId"),
        "request_type_id": d.get("requestTypeId"),
        "url": (d.get("_links") or {}).get("web"),
        "fields": {k: v for k, v in fields.items() if v},
    }


class ServiceDesk:
    """Read-only client for the user's requests on pmo.hse.ru.

    Args:
        lms: the edu.hse.ru client whose Keycloak SSO session (or credentials) is reused. Created if omitted.
        **lms_kwargs: passed to `Lms` when ``lms`` is omitted.
    """

    def __init__(self, lms: Lms | None = None, **lms_kwargs: Any) -> None:
        self.lms = lms or Lms(**lms_kwargs)
        self.user: str | None = None

    def __repr__(self) -> str:
        return f"ServiceDesk(user={self.user!r})"

    # ------------------------------------------------------------ session

    def login(self) -> str:
        """Walk the SSO chain into pmo.hse.ru: ``sso`` or, if Keycloak asked for it, ``password``."""
        with self.lms._lock:
            how = self.lms._sso(
                None,
                start=f"{PMO_BASE}/login.jsp",
                hosts=frozenset({PMO_HOST, SSO_HOST}),
                home=PMO_HOST,
                not_done=("/login.jsp", "/plugins/servlet/oidc/"),
            )
            # Like the browser, open the landing page: Jira finishes the login there (xsrf token, remember-me).
            url = f"{PMO_BASE}/servicedesk/customer/portals"
            for _ in range(5):
                r = self.lms._request("GET", url)
                if r.status_code not in _REDIRECT:
                    break
                url = urljoin(url, str(r.headers.get("location", "")))
                if not _host_ok(url, {PMO_HOST}):
                    raise UnsafeRedirectError(_describe(url))
            self.lms.store.save(self.lms.http.cookies)
            return how

    def _send(self, path: str, params: dict[str, Any] | None = None) -> httpx.Response:
        url = urljoin(PMO_BASE, path)
        if not _host_ok(url, {PMO_HOST}):
            raise UnsafeRedirectError(_describe(url))
        r = self.lms._request("GET", url, params=params, headers={"Accept": "application/json"})
        user = r.headers.get("x-ausername", "")
        if user and user != "anonymous":
            self.user = user.replace("%40", "@")
        if r.status_code in _REDIRECT or r.status_code == 401 or (r.status_code == 429 and user in ("", "anonymous")):
            raise SessionExpiredError("pmo.hse.ru: not logged in")
        return r

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a pmo.hse.ru REST path as JSON, logging in through SSO once if needed."""
        with self.lms._lock:
            try:
                r = self._send(path, params)
            except SessionExpiredError:
                self.login()
                r = self._send(path, params)
        if r.status_code == 429:
            raise LmsError("pmo.hse.ru rate limit hit; try again in a minute")
        if r.status_code == 404:
            raise LmsError(f"not found: {urlparse(path).path}")
        if r.status_code != 200:
            raise LmsError(f"HTTP {r.status_code} for {urlparse(path).path}")
        try:
            return r.json()
        except ValueError as e:
            raise LmsError(f"{urlparse(path).path}: the response is not JSON") from e

    def _pages(self, path: str, params: dict[str, Any] | None = None, limit: int = _MAX_ITEMS) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        start = 0
        while len(out) < limit:
            d = self.get(path, {**(params or {}), "start": start, "limit": _PAGE})
            values = [v for v in d.get("values") or [] if isinstance(v, dict)] if isinstance(d, dict) else []
            out += values
            if not values or d.get("isLastPage", True):
                break
            start += len(values)
        return out[:limit]

    # ------------------------------------------------------------ reading

    def requests(
        self,
        status: str = "ALL_REQUESTS",
        ownership: str = "OWNED_REQUESTS",
        search: str | None = None,
        limit: int = 100,
    ) -> list[SdRequest]:
        """The user's requests, newest first.

        Args:
            status: ``OPEN_REQUESTS``, ``CLOSED_REQUESTS`` or ``ALL_REQUESTS``.
            ownership: ``OWNED_REQUESTS`` (created by you), ``PARTICIPATED_REQUESTS`` or ``ALL_REQUESTS``.
            search: text to look for in the summary.
            limit: at most this many.
        """
        if status not in STATUSES:
            raise ValueError(f"status must be one of {', '.join(STATUSES)}")
        if ownership not in OWNERSHIP:
            raise ValueError(f"ownership must be one of {', '.join(OWNERSHIP)}")
        params: dict[str, Any] = {"requestStatus": status, "requestOwnership": ownership, "expand": "requestType"}
        if search:
            params["searchTerm"] = search
        return [SdRequest(**_request(d)) for d in self._pages(f"{API}/request", params, limit)]

    def request(self, key: str) -> SdRequestDetail:
        """One request with its filled fields and the comments you can see (staff replies included)."""
        key = key.strip().upper()
        if not key.replace("-", "").isalnum():
            raise ValueError(f"bad request key {key!r}")
        base = _request(self.get(f"{API}/request/{quote(key)}", {"expand": "requestType"}))
        comments = [
            SdComment(
                author=(c.get("author") or {}).get("displayName"),
                created=_when(c.get("created")),
                public=bool(c.get("public", True)),
                body=str(c.get("body") or ""),
            )
            for c in self._pages(f"{API}/request/{quote(key)}/comment")
        ]
        return SdRequestDetail(**base, comments=comments)

    def desks(self) -> list[ServiceDeskInfo]:
        """Service desks (portals) the account can open."""
        return [
            ServiceDeskInfo(
                id=str(d["id"]),
                name=str(d.get("projectName") or ""),
                key=d.get("projectKey"),
                url=(d.get("_links") or {}).get("portal"),
            )
            for d in self._pages(f"{API}/servicedesk")
            if d.get("id") is not None
        ]

    def request_types(self, service_desk_id: str | int, search: str | None = None) -> list[SdRequestType]:
        """Kinds of requests a service desk accepts."""
        params = {"searchQuery": search} if search else None
        needle = (search or "").casefold()
        return [
            SdRequestType(
                id=str(d["id"]),
                name=str(d.get("name") or ""),
                description=str(d.get("description") or ""),
                help_text=str(d.get("helpText") or ""),
                service_desk_id=d.get("serviceDeskId"),
                group_ids=[str(g) for g in d.get("groupIds") or []],
            )
            for d in self._pages(f"{API}/servicedesk/{int(service_desk_id)}/requesttype", params)
            if d.get("id") is not None and needle in f"{d.get('name') or ''} {d.get('description') or ''}".casefold()
        ]

    def request_type_fields(self, service_desk_id: str | int, request_type_id: str | int) -> list[SdField]:
        """Fields of a request form with allowed values. Fields that the portal shows or hides on the fly
        (ScriptRunner behaviours) are all listed; nothing is submitted."""
        d = self.get(f"{API}/servicedesk/{int(service_desk_id)}/requesttype/{int(request_type_id)}/field")
        return [
            SdField(
                id=str(f.get("fieldId")),
                name=str(f.get("name") or ""),
                description=str(f.get("description") or ""),
                required=bool(f.get("required")),
                options=[
                    SdFieldOption(value=str(o.get("value")), label=str(o.get("label") or o.get("value")))
                    for o in f.get("validValues") or []
                    if isinstance(o, dict)
                ],
                type=(f.get("jiraSchema") or {}).get("type"),
            )
            for f in (d.get("requestTypeFields") if isinstance(d, dict) else None) or []
            if isinstance(f, dict)
        ]
