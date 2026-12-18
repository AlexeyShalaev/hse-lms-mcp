"""HSE personal cabinet (lk.hse.ru, "ЕЛК" / SmartPoint).

Login reuses the HSE Keycloak SSO session of an `Lms` client: ``saml.hse.ru`` (client ``elk``) redirects to
``lk.hse.ru/api/keycloak-auth/``, whose page hands the SPA a Keycloak access token (a JWT, about 24 hours).
The JSON API ``/api/*`` takes it as ``Authorization: Bearer``; no cookies are needed. An expired or bad token is
answered with 401 and the header ``access-token: expired``.

Reads: timetable, programmes, grants, notifications, announcements, news, requests, the service catalog with the
fields of its request forms, the staff and unit directory, FAQ. Writes (each with ``dry_run``): mark notifications
and announcements read, contacts and favourite services, feedback to the cabinet team.

Left out on purpose: filing a request (the forms are driven by scripts in the browser, see `Lk.claim_form`);
health data (``get-disease``, check-ups); the full profile (``get-profile``: birth date, nationality); phone,
e-mail, password and simple electronic signature settings; login history; civil contracts (ГПХ); the DPO
marketplace.
"""

from __future__ import annotations

import base64
import binascii
import html
import json
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlencode, urlparse

import httpx

from . import parsing
from .client import _REDIRECT, SSO_HOST, Lms, _describe
from .config import _read_json, private_write
from .errors import LmsError, LoginError, SessionExpiredError
from .models import (
    LkAnnouncement,
    LkAnnouncements,
    LkCatalog,
    LkClaim,
    LkClaimForm,
    LkFaq,
    LkFaqCategory,
    LkFaqItem,
    LkFormField,
    LkFormOption,
    LkGrant,
    LkLesson,
    LkNews,
    LkNewsItem,
    LkNotification,
    LkNotifications,
    LkPeople,
    LkPerson,
    LkPosition,
    LkProfile,
    LkProgram,
    LkSection,
    LkService,
    LkUnit,
    LkWrite,
)

__all__ = ["LK_BASE", "Lk"]

LK_HOST = "lk.hse.ru"
LK_BASE = f"https://{LK_HOST}"
CALLBACK = "/api/keycloak-auth/"
AUTH_URL = f"https://{SSO_HOST}/realms/hse/protocol/openid-connect/auth?" + urlencode(
    {"client_id": "elk", "redirect_uri": LK_BASE + CALLBACK, "response_type": "code", "scope": "openid"}
)
_TOKEN = re.compile(r"accessToken\s*=\s*['\"]([\w-]+\.[\w-]+\.[\w-]*)['\"]")
_URL = re.compile(r"https?://[^\s<>\"']+")  # claims wrap it in XML: <hyperlink><link>...</link>...
_WEEK = 7  # get-myschedule returns begin_date and the six days after it
_MAX_DAYS = 62
_MAX_ITEMS = 500
_MAX_FEEDBACK = 5000
_STATIC = frozenset({"Text"})  # formily components that only show text
_CAMUNDA = "/rest-api/camunda-gateway"  # served from the site root, not under /api
_STUDENT_PROCESS = "studservice-mainProcess"  # the process every /student-service/<slug> form starts


def _claims(token: str) -> dict[str, Any]:
    """Payload of a JWT, unverified: only to read our own e-mail and the expiry time."""
    try:
        part = token.split(".")[1]
        data = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, binascii.Error):
        return {}
    return data if isinstance(data, dict) else {}


def _fresh(token: str | None) -> bool:
    exp = _claims(token).get("exp") if token else None
    return isinstance(exp, int | float) and exp > time.time() + 60


def _s(v: Any) -> str | None:
    return None if v is None or str(v).strip() == "" else str(v).strip()


def _day(v: Any) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10]) if v else None
    except ValueError:
        return None


def _when(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")) if v else None
    except ValueError:
        return None


def _html(v: Any) -> tuple[str, list[str]]:
    """Plain text (lines kept, entities decoded) and link targets of an HTML snippet."""
    raw = str(v or "")
    if "<" not in raw:
        return " ".join(html.unescape(raw).split()), []
    page = parsing.soup(raw)
    links = [str(a["href"]) for a in page.find_all("a", href=True)]
    for br in page.find_all("br"):
        br.replace_with("\n")
    for block in page.find_all(["p", "div", "li"]):
        block.append("\n")
    lines = (" ".join(line.split()) for line in page.get_text("").splitlines())
    return "\n".join(line for line in lines if line), links


class Lk:
    """Read-only client for the user's personal cabinet on lk.hse.ru.

    Args:
        lms: the edu.hse.ru client whose Keycloak SSO session (or credentials) is reused. Created if omitted.
        token: a ready lk.hse.ru access token (``localStorage.access_token``); otherwise one is obtained via SSO.
        token_file: keep the token next to the session file (``lk.json``, mode 600) while it is valid.
        **lms_kwargs: passed to `Lms` when ``lms`` is omitted.
    """

    def __init__(self, lms: Lms | None = None, *, token: str | None = None, token_file: bool = True, **lms_kwargs: Any):
        self.lms = lms or Lms(**lms_kwargs)
        path = self.lms.store.path
        self._file: Path | None = path.with_name("lk.json") if token_file and path else None
        self._token: str | None = token.strip() if token else self._load()

    def __repr__(self) -> str:
        return f"Lk(email={self.email!r})"

    @property
    def email(self) -> str | None:
        """E-mail of the logged-in account, from the token."""
        return _s(_claims(self._token).get("email")) if self._token else None

    # ------------------------------------------------------------ session

    def _load(self) -> str | None:
        if not self._file:
            return None
        token = _read_json(self._file).get("access_token")
        return token if isinstance(token, str) and _fresh(token) else None

    def login(self) -> str:
        """Get a fresh access token through SSO: ``sso`` or, if Keycloak asked for it, ``password``."""
        with self.lms._lock:
            how, landing = self.lms._sso_walk(
                None, start=AUTH_URL, hosts=frozenset({LK_HOST, SSO_HOST}), home=LK_HOST, not_done=()
            )
            if urlparse(landing).path != CALLBACK:
                raise LoginError(f"lk.hse.ru: unexpected landing page {_describe(landing)}")
            r = self.lms._request("GET", landing)
            m = _TOKEN.search(r.text) if r.status_code == 200 else None
            if not m:
                raise LoginError(f"lk.hse.ru: no access token after SSO (HTTP {r.status_code})")
            self._token = m.group(1)
            if self._file:
                private_write(self._file, json.dumps({"access_token": self._token}))
            self.lms.store.save(self.lms.http.cookies)
            return how

    def _url(self, path: str) -> str:
        """``foo`` is ``/api/foo``; a path starting with ``/`` is taken from the site root."""
        return f"{LK_BASE}{path}" if path.startswith("/") else f"{LK_BASE}/api/{path}"

    def _send(
        self, method: str, path: str, params: dict[str, Any] | None, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        if not self._token:
            raise SessionExpiredError("lk.hse.ru: no access token")
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        r = self.lms._request(method, self._url(path), params=params, json=body, headers=headers)
        if r.status_code == 401 or r.status_code in _REDIRECT:
            raise SessionExpiredError("lk.hse.ru: access token expired")
        return r

    def _call(
        self, method: str, path: str, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None
    ) -> httpx.Response:
        with self.lms._lock:
            try:
                return self._send(method, path, params, body)
            except SessionExpiredError:
                self.login()
                return self._send(method, path, params, body)

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET ``lk.hse.ru/api/<path>`` as JSON, getting a new token through SSO once if needed."""
        r = self._call("GET", path, params)
        shown = urlparse(self._url(path)).path
        if r.status_code == 404:
            raise LmsError(f"lk.hse.ru: not found: {shown}")
        if r.status_code == 403:
            raise LmsError(f"lk.hse.ru: HTTP 403 for {shown}: this account has no access to it")
        if r.status_code != 200:
            raise LmsError(f"lk.hse.ru: HTTP {r.status_code} for {shown}")
        try:
            return r.json()
        except ValueError as e:
            raise LmsError(f"lk.hse.ru: {shown} did not return JSON") from e

    def _me(self) -> str:
        if not _fresh(self._token):
            self.login()
        if not self.email:
            raise LmsError("lk.hse.ru: the token carries no e-mail")
        return self.email

    # ------------------------------------------------------------ reading

    def programs(self) -> list[LkProgram]:
        """Study programmes of the account, current and past, with group, year and status."""
        data = self.get("get-academic-data")
        out = []
        for d in data if isinstance(data, list) else []:
            if not isinstance(d, dict):
                continue
            place, total = _s(d.get("place_group_op")), _s(d.get("place_group_op_total"))
            out.append(
                LkProgram(
                    program=_s(d.get("learn_program")) or "",
                    course=d.get("course_number") if isinstance(d.get("course_number"), int) else None,
                    group=_s(d.get("group_name")),
                    faculty=_s(d.get("faculty")),
                    study_form=_s(d.get("study_form")),
                    study_level=_s(d.get("study_level")),
                    status=_s(d.get("status")),
                    credits=_s(d.get("credits")),
                    gpa=_s(d.get("gpa")),
                    rating=_s(d.get("rating")),
                    percentile=_s(d.get("percentile")),
                    place=f"{place} / {total}" if place and total else place,
                    campus=_s(d.get("filial")),
                )
            )
        return out

    def profile(self) -> LkProfile:
        """Name, e-mail, roles and study programmes. Phones, birth date and the like are never returned."""
        u = self.get("get-user")
        u = u if isinstance(u, dict) else {}
        name = " ".join(p for p in (_s(u.get(k)) for k in ("last_name", "first_name", "middle_name")) if p)
        return LkProfile(
            name=name,
            email=_s(u.get("email")) or self.email,
            roles=[str(r) for r in u.get("roles") or []],
            target_groups=[str(g) for g in u.get("target_groups") or []],
            programs=self.programs(),
        )

    def schedule(self, start: date | None = None, days: int = 7) -> list[LkLesson]:
        """Timetable from ``start`` (today by default) for ``days`` days, at most 62."""
        start = start or datetime.now(self.lms.tz).date()
        days = max(1, min(days, _MAX_DAYS))
        end = start + timedelta(days=days)
        seen: set[tuple[Any, ...]] = set()
        out: list[LkLesson] = []
        begin = start
        while begin < end:
            data = self.get("get-myschedule", {"begin_date": begin.isoformat()})
            for d in data if isinstance(data, list) else []:
                day = _day(d.get("date")) if isinstance(d, dict) else None
                if not day or not start <= day < end:
                    continue
                for x in d.get("lessons") or []:
                    if not isinstance(x, dict):
                        continue
                    key = (day, x.get("begin_time"), x.get("name"), x.get("auditorium"))
                    if key not in seen:
                        seen.add(key)
                        out.append(_lesson(day, x))
            begin += timedelta(days=_WEEK)
        return sorted(out, key=lambda lesson: (lesson.day, lesson.begin))

    def grants(self) -> list[LkGrant]:
        """Scholarships and grants that are in force, with the order that granted them. No amounts."""
        data = self.get("get-grants")
        return [
            LkGrant(
                name=str(g.get("grant_name") or ""),
                order=_s(g.get("order_name")),
                expires=_day(g.get("expiration_date")),
            )
            for g in (data if isinstance(data, list) else [])
            if isinstance(g, dict)
        ]

    def notifications(self, unread_only: bool = False, limit: int = 20) -> LkNotifications:
        """Notifications of the cabinet, newest first, as plain text with their links."""
        limit = max(1, min(limit, _MAX_ITEMS))
        items: list[LkNotification] = []
        total = 0
        while len(items) < limit:
            d = self.get(
                "notifications",
                {"is_no_read": str(unread_only).lower(), "offset": len(items), "limit": min(50, limit - len(items))},
            )
            d = d if isinstance(d, dict) else {}
            total = int(d.get("count") or 0)
            batch = [n for n in d.get("data") or [] if isinstance(n, dict) and n.get("id") is not None]
            items += [_notification(n) for n in batch]
            if not batch or len(items) >= total:
                break
        unread = self.get("get-notification-count")
        return LkNotifications(total=total, unread=unread if isinstance(unread, int) else None, items=items[:limit])

    def news(self, limit: int = 15) -> list[LkNews]:
        """HSE news picked for the account."""
        data = self.get("get-my-news")
        return [
            LkNews(title=_html(n.get("title"))[0], url=_s(n.get("url")), day=_day(n.get("date")))
            for n in (data if isinstance(data, list) else [])
            if isinstance(n, dict)
        ][: max(0, limit)]

    def _unified(self, path: str, limit: int) -> list[LkClaim]:
        params = {"username": self._me(), "limit": max(1, min(limit, _MAX_ITEMS)), "sort_by": "created"}
        d = self.get(path, {**params, "order_by": "desc"})
        out = []
        known = {"num", "id", "text", "name", "service", "state_name", "active", "created", "updated", "executor_fio"}
        known |= {"url", "created_by_email", "created_by_fio"}
        for c in (d.get("data") if isinstance(d, dict) else None) or []:
            if not isinstance(c, dict):
                continue
            title, _ = _html(c.get("text") or c.get("name"))
            found = _URL.search(str(c.get("url") or ""))
            url = found.group(0) if found else None
            active = c.get("active")
            out.append(
                LkClaim(
                    number=str(c.get("num") or c.get("id") or ""),
                    title=title,
                    service=_s(c.get("service")),
                    state=_s(c.get("state_name")),
                    active=None if active is None else str(active).lower() in ("1", "true"),
                    created=_when(c.get("created")),
                    updated=_when(c.get("updated")),
                    executor=_s(c.get("executor_fio")),
                    system=urlparse(url).hostname if url else None,
                    url=url,
                    extra={
                        str(k): str(v)
                        for k, v in c.items()
                        if k not in known and isinstance(v, str | int | float) and str(v).strip()
                    },
                )
            )
        return out[:limit]

    def claims(self, limit: int = 100) -> list[LkClaim]:
        """The user's requests (заявки) from every HSE back office in one list: service desk (pmo.hse.ru),
        BPM forms (bpm.hse.ru) and Camunda. Newest first."""
        return self._unified("claims", limit)

    def tasks(self, limit: int = 100) -> list[LkClaim]:
        """BPM tasks (задачи) assigned to the user, newest first."""
        return self._unified("tasks", limit)

    def sections(self, include_dpo: bool = False) -> list[LkSection]:
        """Pages of the cabinet this account can open, with their widgets (from ``get-user``'s page tree).

        Args:
            include_dpo: also list the continuing-education marketplace pages (cart, events, ...).
        """
        u = self.get("get-user")
        tree = u.get("pageTree") if isinstance(u, dict) else None
        out = []
        for p in tree or []:
            if not isinstance(p, dict) or p.get("ui_item_type") != "Page" or p.get("page_id") is None:
                continue
            url, sig = _s(p.get("url")), _s(p.get("signature")) or ""
            if not include_dpo and sig.startswith(("dpo.", "represent.")):
                continue
            out.append(
                LkSection(
                    id=int(p["page_id"]),
                    name=str(p.get("block_name") or p.get("anchor_name") or ""),
                    url=url,
                    signature=sig or None,
                    in_menu=bool(p.get("is_in_menu")),
                    widgets=[
                        str(w.get("block_name") or w.get("signature"))
                        for w in p.get("widgets") or []
                        if isinstance(w, dict) and (w.get("block_name") or w.get("signature"))
                    ],
                )
            )
        return out

    # ------------------------------------------------------------ more reading

    def next_classes(self) -> list[LkLesson]:
        """Classes of the nearest day that has any (today, if there are classes left), as on the main page."""
        d = self.get("get-myschedule-soon")
        d = d if isinstance(d, dict) else {}
        day = _day(d.get("date"))
        if not day:
            return []
        return sorted((_lesson(day, x) for x in d.get("lessons") or [] if isinstance(x, dict)), key=lambda x: x.begin)

    def unread_count(self) -> int:
        """How many notifications are unread."""
        n = self.get("get-notification-count")
        return n if isinstance(n, int) else 0

    def important_notifications(self) -> list[LkNotification]:
        """Unread important notifications, the ones the main page shows on top."""
        d = self.get("get-top-notifications")
        return [_notification(n) for n in _rows(d) if n.get("id") is not None]

    def announcements(self, unread_only: bool = False, limit: int = 20) -> LkAnnouncements:
        """Announcements (объявления) for the user's audience: pinned and important first, as the site sorts them."""
        limit = max(1, min(limit, _MAX_ITEMS))
        items: list[LkAnnouncement] = []
        total = offset = 0
        while True:
            d = self.get("announcements", {"limit": 100, "offset": offset})
            rows = _rows(d)
            total = int(d.get("count") or 0) if isinstance(d, dict) else len(rows)
            items += [_announcement(a) for a in rows if a.get("id") is not None]
            offset += len(rows)
            if not rows or offset >= total or len(items) >= _MAX_ITEMS:
                break
        items.sort(key=lambda a: (not a.pinned, not a.important))
        picked = [a for a in items if not unread_only or not a.read]
        return LkAnnouncements(total=total, items=picked[:limit])

    def news_item(self, url: str) -> LkNewsItem:
        """Full text of a news item published in the cabinet itself: its ``url`` from `news` has no ``://``.
        News from www.hse.ru are links; open them instead."""
        key = url.strip().strip("/").rsplit("/", 1)[-1] if "://" not in url else ""
        if not key:
            raise ValueError("this news item is on another site; open its url")
        d = self.get("get-one-my-news", {"url": key})
        d = d if isinstance(d, dict) else {}
        text, links = _html(d.get("text"))
        return LkNewsItem(
            title=_html(d.get("title"))[0],
            day=_day(d.get("date")),
            tags=str(d.get("hash_tag") or "").split(),
            text=text,
            links=links,
            picture=_s(d.get("picture")),
        )

    # ------------------------------------------------------------ people and units

    def contacts(self) -> list[LkPerson]:
        """People the user added to contacts (the star on a person's card)."""
        return [_person(p, contact=True) for p in _rows(self.get("get-mycontacts"))]

    def staff(self, query: str | None = None, unit_id: int | None = None, limit: int = 10, offset: int = 0) -> LkPeople:
        """Search employees by name, or list the staff of a unit (``unit_id`` from `units`). Work contacts only."""
        if not (query and query.strip()) and unit_id is None:
            raise ValueError("give a name to search for or a unit_id")
        params: dict[str, Any] = {"offset": max(0, offset), "limit": max(1, min(limit, 50)), "order_by": "asc"}
        if query and query.strip():
            params["query"] = query.strip()
        if unit_id is not None:
            params["unit_id"] = unit_id
        d = self.get("get-staff-by-name-unit", params)
        d = d if isinstance(d, dict) else {}
        return LkPeople(total=int(d.get("count") or 0), items=[_person(p) for p in _rows(d)])

    def person(self, user_id: int | None = None, email: str | None = None) -> LkPerson:
        """One employee's card by ``user_id`` (from `staff`) or work e-mail: positions, unit heads, rooms, phones."""
        if user_id is not None:
            d = self.get("get-staff-info", {"user_id": user_id})
        elif email and email.strip():
            d = self.get("get-staff-info-by-email", {"email": email.strip()})
        else:
            raise ValueError("give user_id or email")
        if not isinstance(d, dict) or not d:
            raise LmsError("lk.hse.ru: no such person")
        return _person(d)

    def units(self, parent_id: int | None = None) -> list[LkUnit]:
        """Units directly inside ``parent_id``; the top level of the university without it."""
        d = self.get("get-units-by-parent", {"parent_id": parent_id} if parent_id is not None else None)
        return [_unit(u) for u in _rows(d)]

    def unit_tree(self, unit_id: int) -> list[LkUnit]:
        """The way from the top of the university down to a unit: each level with the units inside it."""
        return [_unit(u) for u in _rows(self.get("get-unit-tree", {"unit_id": unit_id}))]

    def search_units(self, query: str) -> list[LkUnit]:
        """Units whose name matches, with the units above them."""
        if not query.strip():
            raise ValueError("empty query")
        d = self.get("get-units-by-name-hr", {"query": query.strip()})
        if isinstance(d, dict) and d.get("error"):
            raise LmsError(f"lk.hse.ru: {d['error']}")
        return [_unit(u) for u in _rows(d)]

    # ------------------------------------------------------------ services and request forms

    def services(self, folder: str | None = None) -> LkCatalog:
        """One level of the service catalog: folders and services. ``folder`` is a folder's ``folder`` value."""
        key = (folder or "").strip().strip("/")
        d = self.get("get-service", {"url": f"/{key}/" if key else "/"})
        d = d if isinstance(d, dict) else {}
        crumbs = [str(b.get("name") or b.get("title") or "") for b in d.get("breadcrumbs") or [] if isinstance(b, dict)]
        return LkCatalog(
            folder=key or None,
            breadcrumbs=[c for c in crumbs if c],
            items=[_service(x, parent=key) for x in d.get("services") or [] if isinstance(x, dict)],
        )

    def search_services(self, query: str, limit: int = 20) -> list[LkService]:
        """Find services in the catalog by words, as the search box of the site does."""
        if not query.strip():
            raise ValueError("empty query")
        params = {"query": query.strip(), "offset": 0, "limit": max(1, min(limit, 100)), "category": "services"}
        d = self.get("search/search-all", params)
        out = []
        for hit in _rows(d):
            x = hit.get("data") if isinstance(hit.get("data"), dict) else hit
            if hit.get("category", "services") == "services" and isinstance(x, dict):
                out.append(_service(x))
        return out[:limit]

    def my_services(self) -> list[LkService]:
        """The user's favourite services and the links they added to the services widget."""
        d = self.get("get-myservices2")
        d = d if isinstance(d, dict) else {}
        fav = [_service(x) for x in d.get("common") or [] if isinstance(x, dict)]
        own = [_service(x).model_copy(update={"custom": True}) for x in d.get("user") or [] if isinstance(x, dict)]
        return [s.model_copy(update={"favorite": True}) for s in fav] + own

    def popular_services(self, ranking: Literal["global", "personal"] = "global", limit: int = 16) -> list[LkService]:
        """Services people open most: across the university (``global``) or by this user (``personal``)."""
        d = self.get("get-catalog-ranking", {"ranking": ranking, "limit": max(1, min(limit, 50))})
        items = d.get("items") if isinstance(d, dict) else None
        if not items and ranking == "global":
            p = self.get("get-popular-service")
            items = p.get("services") if isinstance(p, dict) else None
        return [_service(x) for x in items or [] if isinstance(x, dict)][:limit]

    def claim_form(self, service: str, form_type: str | None = None, all_fields: bool = False) -> LkClaimForm:
        """Fields of a request form of the cabinet, to help the user prepare the answers. Nothing is sent.

        Args:
            service: ``form_slug`` of a service, or its url like ``/student-service/<slug>?components=<type>``.
            form_type: the request type inside the form (``form_type`` of the service, ``components`` in the url).
            all_fields: list every field, not only those of ``form_type``.

        One form often serves many request types; scripts in the browser show, hide and fill its fields. They are
        not run here: ``for_type`` marks fields that do not depend on the type or whose logic names it,
        ``prefilled`` the ones the site fills from the user's data.
        """
        slug, kind = _form_ref(service)
        form_type = (form_type or kind or "").strip() or None
        if not slug:
            raise ValueError(f"not a request form of the cabinet: {service!r}")
        d = self.get("formily/get-form", {"slug": slug})
        src = d.get("data", {}).get("source") if isinstance(d, dict) and isinstance(d.get("data"), dict) else None
        try:
            schema = json.loads(src) if isinstance(src, str) else src
        except ValueError as e:
            raise LmsError(f"lk.hse.ru: the form {slug} is not valid JSON") from e
        props = schema.get("schema", {}).get("properties") if isinstance(schema, dict) else None
        if not isinstance(props, dict):
            raise LmsError(f"lk.hse.ru: no fields in the form {slug}")
        fields = [_field(name, f, form_type) for name, f in _walk_fields(props)]
        shown = [f for f in fields if all_fields or (not f.hidden and f.for_type is not False)]
        allowed, limit = self._claim_limit(slug, form_type)
        return LkClaimForm(
            slug=slug,
            form_type=form_type,
            fields=shown,
            total_fields=len(fields),
            allowed=allowed,
            limit=limit,
            note="Filing a request is done in the browser: https://lk.hse.ru/student-service/"
            + slug
            + (f"?components={form_type}" if form_type else ""),
        )

    def _claim_limit(self, slug: str, form_type: str | None) -> tuple[bool | None, str | None]:
        """Whether the site takes one more request of this type now (some types allow one per period)."""
        params = {"processDefinitionKey": _STUDENT_PROCESS, "slug": slug, **({"type": form_type} if form_type else {})}
        try:
            d = self.get(f"{_CAMUNDA}/claims/limit-status", params)
        except LmsError:
            return None, None
        if not isinstance(d, dict):
            return None, None
        allowed = d.get("allowed") is not False
        text = _s(d.get("messageRu")) or _s(d.get("titleRu"))
        if not text and d.get("limited"):
            left, most, until = d.get("left"), d.get("max"), _s(d.get("nextDate"))
            text = f"{left} of {most} requests left" + (f"; the count resets on {until}" if until else "")
        active = d.get("activeClaim")
        if isinstance(active, dict) and _s(active.get("number")):
            text = f"{text + '; ' if text else ''}a request of this type is already open: {active['number']}"
        return allowed, text

    # ------------------------------------------------------------ FAQ

    def faq(self, category: str | None = None) -> LkFaq:
        """Help articles: the list of categories, or the questions and answers of one ``category`` (its url)."""
        key = (category or "").strip().strip("/")
        d = self.get("get-faq", {"url": f"/{key}" if key else "/"})
        d = d if isinstance(d, dict) else {}
        return LkFaq(
            category=key or None,
            breadcrumbs=[str(b.get("title") or "") for b in d.get("breadcrumbs") or [] if isinstance(b, dict)],
            categories=[
                LkFaqCategory(
                    url=str(c.get("url") or ""), title=str(c.get("title") or ""), description=_s(c.get("description"))
                )
                for c in d.get("category") or []
                if isinstance(c, dict)
            ],
            items=[_faq(x) for x in d.get("faq") or [] if isinstance(x, dict)],
        )

    def search_faq(self, query: str) -> list[LkFaqItem]:
        """Help articles whose question or tags match the words."""
        if not query.strip():
            raise ValueError("empty query")
        return [_faq(x) for x in _rows(self.get("get-faq-by-name", {"query": query.strip()}))]

    # ------------------------------------------------------------ writing

    def _write(self, w: LkWrite, dry_run: bool) -> LkWrite:
        if dry_run:
            return w
        r = self._call(w.method, w.path, w.params or None, w.body or None)
        if r.status_code not in (200, 201, 204):
            raise LmsError(f"lk.hse.ru: HTTP {r.status_code} for {w.method} /api/{w.path}; nothing changed")
        try:
            data = r.json() if r.content else None
        except ValueError:
            data = None
        if isinstance(data, dict) and data.get("error"):
            raise LmsError(f"lk.hse.ru did not accept {w.action}: {data['error']}")
        return w.model_copy(update={"sent": True})

    def mark_notification_read(self, notification_id: int, *, dry_run: bool = False) -> LkWrite:
        """Mark a notification as read (it also leaves the important block of the main page)."""
        w = LkWrite(
            action="notification-read",
            target=f"notification {notification_id}",
            sent=False,
            method="POST",
            path="set-notification-read",
            body={"id": int(notification_id)},
        )
        return self._write(w, dry_run)

    def mark_announcement_read(self, announcement_id: int, read: bool = True, *, dry_run: bool = False) -> LkWrite:
        """Mark an announcement as read, or unread again with ``read=False``. Pinned ones cannot be changed."""
        w = LkWrite(
            action="announcement-read" if read else "announcement-unread",
            target=f"announcement {announcement_id}",
            sent=False,
            method="POST",
            path="set-announcement-read",
            body={"id": int(announcement_id), "is_read": bool(read)},
        )
        return self._write(w, dry_run)

    def _contact(self, user_id: int, add: bool, dry_run: bool) -> LkWrite:
        p = self.person(user_id=user_id)
        w = LkWrite(
            action="contact-add" if add else "contact-remove",
            target=f"{p.name or user_id}" + (f" <{p.email}>" if p.email else ""),
            sent=False,
            method="POST" if add else "DELETE",
            path="set-mycontact" if add else "delete-mycontact",
            params={} if add else {"user_id": int(user_id)},
            body={"user_id": int(user_id)} if add else {},
        )
        return self._write(w, dry_run)

    def add_contact(self, user_id: int, *, dry_run: bool = False) -> LkWrite:
        """Add an employee (``user_id`` from `staff`) to the user's contacts."""
        return self._contact(user_id, True, dry_run)

    def remove_contact(self, user_id: int, *, dry_run: bool = False) -> LkWrite:
        """Remove a person from the user's contacts."""
        return self._contact(user_id, False, dry_run)

    def _favorite(self, service_id: int, add: bool, dry_run: bool) -> LkWrite:
        w = LkWrite(
            action="service-add" if add else "service-remove",
            target=f"service {service_id}",
            sent=False,
            method="POST" if add else "DELETE",
            path="set-myservice" if add else "delete-myservice",
            params={} if add else {"service_id": int(service_id)},
            body={"service_id": int(service_id)} if add else {},
        )
        return self._write(w, dry_run)

    def add_favorite_service(self, service_id: int, *, dry_run: bool = False) -> LkWrite:
        """Add a catalog service (``id`` from `services`) to the user's favourites."""
        return self._favorite(service_id, True, dry_run)

    def remove_favorite_service(self, service_id: int, *, dry_run: bool = False) -> LkWrite:
        """Remove a service from the user's favourites."""
        return self._favorite(service_id, False, dry_run)

    def send_feedback(
        self, text: str, *, topic: Literal["elk", "postgraduate"] = "elk", dry_run: bool = False
    ) -> LkWrite:
        """Send a question or a bug report about the cabinet to its team (a ticket on their service desk), signed
        with the user's name and e-mail. The answer comes by e-mail."""
        text = text.strip()
        if not text:
            raise ValueError("empty text")
        if len(text) > _MAX_FEEDBACK:
            raise ValueError(f"the text is longer than {_MAX_FEEDBACK} characters")
        me = self.profile()
        w = LkWrite(
            action="feedback",
            target="Вопрос по ЕЛК" if topic == "elk" else "Вопрос по ЛК аспиранта",
            sent=False,
            method="POST",
            path="send-feedback",
            body={"email": me.email or self._me(), "fio": me.name, "text": text, "topic": topic},
            note="the cabinet team answers by e-mail",
        )
        return self._write(w, dry_run)


def _rows(d: Any) -> list[dict[str, Any]]:
    """Items of a list, or of ``data`` in a ``{data, count}`` page."""
    rows = d.get("data") if isinstance(d, dict) else d
    return [x for x in rows or [] if isinstance(x, dict)] if isinstance(rows, list) else []


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _lesson(day: date, x: dict[str, Any]) -> LkLesson:
    links = [f"{_s(x.get(f'url{i}_description')) or 'link'}: {x[f'url{i}']}" for i in (1, 2) if _s(x.get(f"url{i}"))]
    return LkLesson(
        day=day,
        begin=str(x.get("begin_time") or ""),
        end=str(x.get("end_time") or ""),
        name=str(x.get("name") or ""),
        kind=_s(x.get("lesson_type")),
        room=_s(x.get("auditorium")),
        building=_s(x.get("building")),
        lecturer=_s(x.get("lecturer")),
        stream=_s(x.get("parent_schedule")),
        links=links,
    )


def _notification(n: dict[str, Any]) -> LkNotification:
    text, links = _html(n.get("text"))
    return LkNotification(
        id=int(n["id"]),
        title=str(n.get("title") or ""),
        text=text,
        links=links,
        important=bool(n.get("is_important")),
        read=bool(n.get("is_read")),
        day=_day(n.get("date")),
    )


def _announcement(a: dict[str, Any]) -> LkAnnouncement:
    text, links = _html(a.get("text"))
    buttons = [
        f"{_html(b.get('label'))[0] or 'link'}: {b['url']}"
        for b in a.get("buttons") or []
        if isinstance(b, dict) and _s(b.get("url"))
    ]
    src = a.get("source")
    when = next((a[k] for k in ("published_at", "publish_at", "created_at", "date") if a.get(k)), None)
    return LkAnnouncement(
        id=int(a["id"]),
        title=_html(a.get("title"))[0],
        summary=_html(a.get("summary"))[0],
        text=text,
        links=links + buttons,
        source=_s(src.get("title")) if isinstance(src, dict) else _s(src),
        category=_s(a.get("category_name")) or _s(a.get("category")),
        important=_int(a.get("importance")) == 1 or bool(a.get("important")),
        pinned=bool(a.get("is_pinned")),
        read=bool(a.get("is_read")),
        published=_when(when),
    )


def _name(d: dict[str, Any]) -> str:
    return " ".join(p for p in (_s(d.get(k)) for k in ("last_name", "first_name", "middle_name")) if p)


def _person(d: dict[str, Any], contact: bool | None = None) -> LkPerson:
    """Only work contacts: birth date, gender, mobile phone and personal e-mail are dropped."""
    addr = d.get("address")
    if isinstance(addr, list):
        places = [a for a in addr if isinstance(a, dict)]
        addr = next((a for a in places if a.get("is_main")), places[0] if places else None)
    addr = addr if isinstance(addr, dict) else {}
    positions = []
    for p in d.get("positions") or []:
        if not isinstance(p, dict):
            continue
        chief = p.get("chief")
        positions.append(
            LkPosition(
                unit=_s(p.get("unit_name")),
                unit_id=_int(p.get("unit_id")),
                position=_s(p.get("position_name")),
                main=p.get("is_main") if isinstance(p.get("is_main"), bool) else None,
                acting=bool(p.get("is_laying_of_duty")),
                chief=_name(chief) or None if isinstance(chief, dict) else None,
            )
        )
    mine = d.get("is_mycontact", d.get("is_my_contact"))
    return LkPerson(
        id=_int(d.get("id")),
        name=_name(d),
        email=_s(d.get("email")),
        phone_work=_s(addr.get("phone_work")),
        phone_internal=_s(addr.get("phone_internal")),
        city=_s(addr.get("city")),
        address=_s(addr.get("address")),
        room=_s(addr.get("room_number")),
        positions=positions,
        in_contacts=contact if contact is not None else (mine if isinstance(mine, bool) else None),
    )


def _unit(u: dict[str, Any]) -> LkUnit:
    return LkUnit(
        id=int(u.get("id") or 0),
        name=str(u.get("name") or ""),
        code=_s(u.get("code")),
        sub_units=_int(u.get("sub_units_count")),
        staff=_int(u.get("staff_count")),
        parents=[str(p.get("name") or "") for p in u.get("parents") or [] if isinstance(p, dict)],
        children=[_unit(c) for c in u.get("sub_units") or [] if isinstance(c, dict)],
    )


_FORM = re.compile(r"^/?student-service/([\w.-]+)/?(?:\?(?:.*&)?components=([\w-]+))?")


def _form_ref(ref: str) -> tuple[str, str | None]:
    """(slug, type) of a cabinet request form from its url, or a bare slug."""
    ref = ref.strip()
    path = urlparse(ref).path + (f"?{urlparse(ref).query}" if urlparse(ref).query else "") if "://" in ref else ref
    m = _FORM.match(path)
    if m:
        return m.group(1), m.group(2)
    return (ref, None) if re.fullmatch(r"[\w.-]+", ref) else ("", None)


def _service(x: dict[str, Any], parent: str = "") -> LkService:
    url = _s(x.get("url"))
    kind = _s(x.get("node_kind")) or _s(x.get("entry_kind"))
    slug, form_type = _form_ref(url) if url and "student-service/" in url else ("", None)
    if not slug and _s(x.get("processId")):
        slug, form_type = str(x["processId"]), _s(x.get("components"))
    folder = None
    if kind == "folder" and url and "://" not in url:
        folder = url.strip("/") if url.startswith("/") or not parent else f"{parent}/{url.strip('/')}"
    external = bool(url and ("://" in url or re.match(r"^(mailto|tel):", url, re.IGNORECASE)))
    fav = x.get("is_myservice")
    return LkService(
        id=_int(x.get("id")),
        name=_html(x.get("name") or x.get("title"))[0],
        description=_html(x.get("description") or x.get("desc"))[0] or None,
        kind=kind,
        url=url,
        folder=folder,
        path=_s(x.get("path")),
        form_slug=slug or None,
        form_type=form_type,
        external=external,
        favorite=fav if isinstance(fav, bool) else None,
        custom=bool(x.get("is_user_service")),
    )


def _split(title: Any) -> tuple[str, str | None]:
    """'Русский |||| English' as two strings."""
    ru, _, en = str(title or "").partition("||||")
    return " ".join(ru.split()), " ".join(en.split()) or None


def _walk_fields(props: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Input fields of a formily schema, containers opened, static texts skipped, in the site's order."""
    out: list[tuple[str, dict[str, Any]]] = []
    items = sorted(
        ((k, v) for k, v in props.items() if isinstance(v, dict)), key=lambda kv: _int(kv[1].get("x-index")) or 0
    )
    for name, f in items:
        inner = f.get("properties")
        if isinstance(inner, dict):
            out += _walk_fields(inner)
        if f.get("type") == "void" or f.get("x-component") in _STATIC:
            continue
        out.append((str(f.get("name") or name), f))
    return out


def _field(name: str, f: dict[str, Any], form_type: str | None) -> LkFormField:
    title, title_en = _split(f.get("title"))
    react = f.get("x-reactions")
    code = json.dumps(react, ensure_ascii=False) if react else ""
    deps = []
    for r in react if isinstance(react, list) else [react] if isinstance(react, dict) else []:
        for dep in r.get("dependencies") or [] if isinstance(r, dict) else []:
            src = dep.get("source") if isinstance(dep, dict) else dep
            if isinstance(src, str) and src not in deps:
                deps.append(src)
    for_type = None
    if form_type:
        for_type = "components" not in deps or f'\\"{form_type}\\"' in code or f"'{form_type}'" in code
    options = [
        LkFormOption(value=str(o.get("value")), label=_split(o.get("label"))[0] or str(o.get("value")))
        for o in f.get("enum") or []
        if isinstance(o, dict) and o.get("value") is not None
    ]
    comp = _s(f.get("x-component"))
    display = str(f.get("x-display") or "")
    return LkFormField(
        name=name,
        title=title or name,
        title_en=title_en,
        component=comp,
        type=_s(f.get("type")),
        required=f.get("required") is True,
        description=_split(f.get("description"))[0] or None,
        options=options,
        file=bool(comp and "upload" in comp.lower()),
        hidden=display == "hidden" or f.get("x-hidden") is True,
        prefilled=bool(re.search(r"\$self\.value\s*=|setValues\(", code)),
        depends_on=deps,
        for_type=for_type,
    )


def _faq(x: dict[str, Any]) -> LkFaqItem:
    answer, links = _html(x.get("answer"))
    return LkFaqItem(
        id=_int(x.get("id")),
        question=_html(x.get("query") or x.get("question"))[0],
        answer=answer,
        links=links,
        category=_s(x.get("category_name")),
        tags=str(x.get("hash_tag") or "").split(),
    )
