"""HSE personal cabinet (lk.hse.ru, "ЕЛК" / SmartPoint): read-only.

Login reuses the HSE Keycloak SSO session of an `Lms` client: ``saml.hse.ru`` (client ``elk``) redirects to
``lk.hse.ru/api/keycloak-auth/``, whose page hands the SPA a Keycloak access token (a JWT, about 24 hours).
The JSON API ``/api/*`` takes it as ``Authorization: Bearer``; no cookies are needed. An expired or bad token is
answered with 401 and the header ``access-token: expired``.

Left out on purpose: anything that files, cancels or changes a request; health data (``get-disease``); the full
profile (``get-profile``: birth date, nationality, medical check-up); login history; the DPO marketplace.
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
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from . import parsing
from .client import _REDIRECT, SSO_HOST, Lms, _describe
from .config import _read_json, private_write
from .errors import LmsError, LoginError, SessionExpiredError
from .models import (
    LkClaim,
    LkGrant,
    LkLesson,
    LkNews,
    LkNotification,
    LkNotifications,
    LkProfile,
    LkProgram,
    LkSection,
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

    def _send(self, path: str, params: dict[str, Any] | None) -> httpx.Response:
        if not self._token:
            raise SessionExpiredError("lk.hse.ru: no access token")
        url = f"{LK_BASE}/api/{path.lstrip('/')}"
        r = self.lms._request(
            "GET", url, params=params, headers={"Authorization": f"Bearer {self._token}", "Accept": "application/json"}
        )
        if r.status_code == 401 or r.status_code in _REDIRECT:
            raise SessionExpiredError("lk.hse.ru: access token expired")
        return r

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET ``lk.hse.ru/api/<path>`` as JSON, getting a new token through SSO once if needed."""
        with self.lms._lock:
            try:
                r = self._send(path, params)
            except SessionExpiredError:
                self.login()
                r = self._send(path, params)
        if r.status_code == 404:
            raise LmsError(f"lk.hse.ru: not found: /api/{path}")
        if r.status_code != 200:
            raise LmsError(f"lk.hse.ru: HTTP {r.status_code} for /api/{path}")
        try:
            return r.json()
        except ValueError as e:
            raise LmsError(f"lk.hse.ru: /api/{path} did not return JSON") from e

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
                    if key in seen:
                        continue
                    seen.add(key)
                    links = [
                        f"{_s(x.get(f'url{i}_description')) or 'link'}: {x[f'url{i}']}"
                        for i in (1, 2)
                        if _s(x.get(f"url{i}"))
                    ]
                    out.append(
                        LkLesson(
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
                    )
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
            for n in batch:
                text, links = _html(n.get("text"))
                items.append(
                    LkNotification(
                        id=int(n["id"]),
                        title=str(n.get("title") or ""),
                        text=text,
                        links=links,
                        important=bool(n.get("is_important")),
                        read=bool(n.get("is_read")),
                        day=_day(n.get("date")),
                    )
                )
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
