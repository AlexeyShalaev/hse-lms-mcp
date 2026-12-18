"""courseselect.hse.ru (SmartWay, "Курсы по выбору") client: read-only.

The site is an Angular app over a JSON API at ``/hse/<method>``. A session is the ``token`` cookie (32 hex
characters, lives about an hour) that the site sets after an ADFS login at auth.hse.ru. Every API call carries it
twice: as the cookie and as the ``p_key`` query parameter, next to the student uuid (``v_id`` = ``v_student_id``)
and the selection operation (``v_op``).

Login: ``/auth/student/redirect/`` gives the ADFS address (implicit flow, ``response_type=id_token token``);
after the password form ADFS sends the browser to ``/api/auth#access_token=...``, whose page forwards the fragment
to ``/auth/student/adfs/?...``, and that response sets the ``token`` cookie. The client walks the same path with
the stored HSE password (one attempt per process) when the token is missing or dead.

Writing goes through ``POST /hse/disciplines`` exactly as the site sends it: `apply` (a course from the
факультативы catalog or МагоЛего), `choose_schedule` (study groups of an accepted course) and `withdraw`. Each
checks the request against the student's current state first and has ``dry_run``. Allocation on the site is
first come, first served and a withdrawn place is not kept, so callers should confirm with the student.
The token never appears in errors; ``p_key`` and the ADFS tokens are masked in the ``httpx`` log.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from types import TracebackType
from typing import Any
from urllib.parse import parse_qsl

import httpx
from bs4 import BeautifulSoup

from .__version__ import __version__
from .config import CredentialProvider, config_dir, private_write
from .errors import LmsError, LoginError, ServiceUnavailableError, SessionExpiredError, UnsafeRedirectError
from .models import (
    CampaignInfo,
    CatalogCourse,
    CourseSchedule,
    ElectiveCatalog,
    ElectiveCourse,
    ElectiveCourses,
    ElectiveGroup,
    ElectivesUser,
    ElectivesWrite,
    PlanSection,
    ScheduleClass,
    ScheduleGroup,
    SelectionOp,
    StudyPlan,
)

__all__ = ["CATALOG_TABS", "ELECTIVES_HOSTS", "Electives"]

ELECTIVES_HOSTS = ("courseselect.hse.ru", "smartway.hse.ru")
_SECRET_KEYS = frozenset({"token", "password", "login", "p_key"})
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{8,256}")
ADFS_HOST = "auth.hse.ru"
_CALLBACK = "/api/auth"
_EXCHANGE = "/auth/student/adfs/"
_REDIRECTS = (301, 302, 303, 307, 308)
_EXPIRED = (
    "the courseselect token is missing or expired (it lives about an hour) and there is no stored HSE password "
    "to log in with: save it once with `hse-lms login --setup`, or log in to courseselect.hse.ru in the browser, "
    "copy the `token` cookie and run `hse-lms electives token`, or set HSE_LMS_ELECTIVES_TOKEN"
)
_WRITE_GAP = 30.0  # the site refuses a new application within 30 s of the previous one
_MAX_PENDING = 10  # "не более 10 заявок" in processing at once
_CAN_APPLY = {None, "Отменена", "Отменена.Нет мест", "Отменена студентом"}
_PENDING = {"Заявка в обработке", "Заявка отправлена"}
_MAGOLEGO_TAB = 7
_MINOR_TAB = 8
CATALOG_TABS = {1: "По выбору", 3: "Факультативы", 5: "Английский язык", 6: "Дополнительные дисциплины"}
"""Catalog tabs (``disciplines2?v_tab_id``) the site's menu knows by name; tabs 2 and 4 exist but are unnamed."""
_APPLY_TABS = (3, 1, 6, 5, 2, 4)
_LOGGED_SECRET = re.compile(r"\b(p_key|access_token|id_token)=[^&\s\"']+")


class _MaskKey(logging.Filter):
    """httpx logs full request URLs at INFO; the session token travels in ``p_key``, ADFS tokens in the login."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if _LOGGED_SECRET.search(msg):
            record.msg, record.args = _LOGGED_SECRET.sub(r"\1=***", msg), None
        return True


logging.getLogger("httpx").addFilter(_MaskKey())


def parse_token(value: str) -> str:
    """A bare token, ``token=...`` or a whole ``Cookie`` header copied from the browser."""
    value = value.strip()
    m = re.search(r"(?:^|;\s*)token=([^;\s]+)", value)
    token = m.group(1) if m else value
    if not _TOKEN_RE.fullmatch(token):
        raise ValueError("this does not look like the courseselect `token` cookie (expected ~32 hex characters)")
    return token


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _float(v: Any) -> float | None:
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def _bool(v: Any) -> bool | None:
    if v is None or v == "":
        return None
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "yes")
    return bool(v)


def _str(v: Any) -> str | None:
    """The site pads names with spaces to show nesting; the tree is in ``level``/``parent_id`` instead."""
    return None if v is None or str(v).strip() == "" else str(v).strip()


def _clean(d: dict[str, Any], used: set[str]) -> dict[str, Any]:
    return {k: v for k, v in d.items() if k not in used and k not in _SECRET_KEYS}


_COURSE_KEYS = {
    "id",
    "name",
    "credits",
    "course_credit",
    "enroll_status_name",
    "enroll_status_id",
    "wave",
    "is_mandatory",
    "tab",
    "faculty",
    "department",
    "lang",
    "modules",
    "groups",
    "arr_schedule_status_name",
}


def _course(d: dict[str, Any]) -> ElectiveCourse:
    statuses = {
        str(s.get("group_id")): _str(s.get("status"))
        for s in d.get("arr_schedule_status_name") or []
        if isinstance(s, dict)
    }
    groups = [
        ElectiveGroup(
            id=str(g["id"]),
            name=_str(g.get("group_name")),
            type=_str(g.get("group_type")),
            status=statuses.get(str(g["id"])),
        )
        for g in d.get("groups") or []
        if isinstance(g, dict) and g.get("id") is not None
    ]
    known = {g.id for g in groups}
    groups += [ElectiveGroup(id=gid, status=st) for gid, st in statuses.items() if gid not in known and gid != "None"]
    return ElectiveCourse(
        id=str(d["id"]),
        name=_str(d.get("name")),
        credits=_float(d.get("credits") if d.get("credits") is not None else d.get("course_credit")),
        status=_str(d.get("enroll_status_name")),
        status_id=_int(d.get("enroll_status_id")),
        wave=_int(d.get("wave")),
        mandatory=_bool(d.get("is_mandatory")),
        tab=_str(d.get("tab")),
        faculty=_str(d.get("faculty")),
        department=_str(d.get("department")),
        lang=_str(d.get("lang")),
        modules=_str(d.get("modules")),
        groups=groups,
        extra=_clean(d, _COURSE_KEYS),
    )


def _day(v: Any) -> date | None:
    """``2027.03.01`` (what the schedule returns) or ISO ``2027-03-01``."""
    try:
        return date.fromisoformat(str(v)[:10].replace(".", "-"))
    except ValueError:
        return None


def _class(d: dict[str, Any]) -> ScheduleClass:
    begin, _, end = str(d.get("time") or "").partition("-")
    online = d.get("online")
    return ScheduleClass(
        day=_day(d.get("date")),
        begin=begin.strip() or None,
        end=end.strip() or None,
        kind=_str(d.get("type")),
        room=_str(d.get("auditorium")),
        building=_str(d.get("place")),
        lecturer=_str(d.get("lecturer")),
        format=_str(online.get("desription") or online.get("description")) if isinstance(online, dict) else None,
    )


def _plan_node(s: dict[str, Any], levels: dict[Any, int]) -> PlanSection:
    if s.get("section_name") is not None or s.get("id") is None:
        return PlanSection(
            id=s["id_sp"] if s.get("id_sp") is not None else "",
            parent_id=s.get("parent_id"),
            name=_str(s.get("section_name")),
            level=_int(s.get("section_level")),
            credits=_float(s.get("section_credits")),
            capacity_from=s.get("group_capacity_from"),
            capacity_to=s.get("group_capacity_to"),
        )
    parent = levels.get(s.get("parent_id"))
    return PlanSection(
        id=s["id_sp"] if s.get("id_sp") is not None else str(s["id"]),
        parent_id=s.get("parent_id"),
        kind="course",
        name=_str(s.get("name")),
        level=parent + 1 if parent is not None else None,
        credits=_float(s.get("credits")),
        course_id=str(s["id"]),
        type=_str(s.get("type")),
        subject_class=_str(s.get("subject_class")),
        modules=[m for m in range(1, 5) if _int(s.get(f"period{m}"))],
        lang=_str(s.get("lang")),
        url=_str(s.get("pud")),
        pool=bool(_int(s.get("is_show_ddp_button"))),
    )


_CATALOG_KEYS = {
    "id",
    "name",
    "credits",
    "tab_id",
    "tab",
    "campus",
    "faculty",
    "department",
    "lang_id",
    "online",
    "ed_form",
    "modules",
    "paid",
    "ispaid",
    "min_grade",
    "max_count",
    "aud_scope",
    "enroll_status_name",
    "pud",
}


def _modules(v: Any) -> list[int]:
    """``{3,4}`` (a Postgres array as text), ``3-4`` or a list."""
    if isinstance(v, list):
        return sorted({m for m in (_int(x) for x in v) if m is not None})
    nums = [int(x) for x in re.findall(r"\d", str(v or ""))]
    if re.fullmatch(r"\s*\d\s*-\s*\d\s*", str(v or "")):
        nums = list(range(nums[0], nums[1] + 1))
    return sorted(set(nums))


def _catalog_course(d: dict[str, Any]) -> CatalogCourse:
    return CatalogCourse(
        id=str(d["id"]),
        name=_str(d.get("name")),
        credits=_float(d.get("credits")),
        tab_id=_int(d.get("tab_id")),
        tab=_str(d.get("tab")),
        campus=_str(d.get("campus")),
        faculty=_str(d.get("faculty")),
        department=_str(d.get("department")),
        lang=_str(d.get("lang_id")),
        format=_str(d.get("online")),
        ed_form=_str(d.get("ed_form")),
        modules=_modules(d.get("modules")),
        paid=bool(_int(d.get("paid")) or _int(d.get("ispaid"))),
        min_grade=_float(d.get("min_grade")),
        max_count=_int(d.get("max_count")),
        audience=_str(d.get("aud_scope")),
        status=_str(d.get("enroll_status_name")),
        url=_str(d.get("pud")),
        extra=_clean(d, _CATALOG_KEYS),
    )


_POOL_KEYS = {
    "id",
    "name",
    "credits",
    "campus",
    "faculty",
    "department",
    "lang",
    "online",
    "ed_form",
    "ispaid",
    "is_paid",
    "audience_scope_name",
    "pud",
    *(f"period{m}" for m in range(1, 5)),
}


def _pool_course(d: dict[str, Any], places: int | None) -> CatalogCourse:
    return CatalogCourse(
        id=str(d["id"]),
        name=_str(d.get("name")),
        credits=_float(d.get("credits")),
        tab="МагоЛего",
        campus=_str(d.get("campus")),
        faculty=_str(d.get("faculty")),
        department=_str(d.get("department")),
        lang=_str(d.get("lang")),
        format=_str(d.get("online")),
        ed_form=_str(d.get("ed_form")),
        modules=[m for m in range(1, 5) if _int(d.get(f"period{m}"))],
        paid=bool(_int(d.get("ispaid")) or _int(d.get("is_paid"))),
        audience=_str(d.get("audience_scope_name")),
        places=places,
        url=_str(d.get("pud")),
        extra=_clean(d, _POOL_KEYS),
    )


def _rows(payload: Any) -> list[dict[str, Any]]:
    """``{"data": [...]}`` or a bare list, items that are objects."""
    data = payload.get("data") if isinstance(payload, dict) else payload
    return [r for r in data or [] if isinstance(r, dict)] if isinstance(data, list) else []


class Electives:
    """Read-only client for one student's account on courseselect.hse.ru.

    Args:
        token: the ``token`` cookie (or a ``Cookie`` header with it). Else ``HSE_LMS_ELECTIVES_TOKEN``,
            else the file written by `save_token` (``<config dir>/electives.json``).
        host: ``courseselect.hse.ru`` (default, or ``HSE_LMS_ELECTIVES_HOST``) or ``smartway.hse.ru``.
        op_id: default selection operation; else ``HSE_LMS_ELECTIVES_OP``, else the only one the student has.
        token_file: where `save_token` writes. ``True`` = default path, ``None``/``False`` = never read or write.
        username, password: HSE login for the ADFS step; else the same sources as `Lms` (env, keyring,
            ``credentials.json``).
        use_keyring: look up the password in the OS keyring.
        allow_password: ``False`` = never log in with the password, only use a given or saved token.
        min_interval: minimum seconds between two requests.
        timeout: HTTP timeout in seconds.
        transport: custom httpx transport (tests use ``httpx.MockTransport``).
    """

    def __init__(
        self,
        *,
        token: str | None = None,
        host: str | None = None,
        op_id: str | None = None,
        token_file: Path | str | bool | None = True,
        username: str | None = None,
        password: str | None = None,
        use_keyring: bool = True,
        allow_password: bool = True,
        min_interval: float = 0.7,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        host = (host or os.environ.get("HSE_LMS_ELECTIVES_HOST") or ELECTIVES_HOSTS[0]).strip().lower()
        if host not in ELECTIVES_HOSTS:
            raise UnsafeRedirectError(f"unknown electives host {host!r}; allowed: {', '.join(ELECTIVES_HOSTS)}")
        self.host = host
        self.token_file: Path | None
        if token_file is True:
            self.token_file = config_dir() / "electives.json"
        elif token_file:
            self.token_file = Path(token_file).expanduser()
        else:
            self.token_file = None
        env = os.environ.get("HSE_LMS_ELECTIVES_TOKEN")
        self._fixed = parse_token(token) if token else (parse_token(env) if env else None)
        self.op_id = op_id or os.environ.get("HSE_LMS_ELECTIVES_OP") or None
        self.creds = CredentialProvider(username, password, use_keyring=use_keyring)
        self.allow_password = allow_password
        self._password_rejected = False
        self._live: str | None = None
        self._renewing = False
        self._last_write: float | None = None
        self._transport = transport
        self.min_interval = min_interval
        self.http = httpx.Client(
            base_url=f"https://{host}",
            follow_redirects=False,
            timeout=timeout,
            transport=transport,
            headers={
                "User-Agent": f"hse-lms-mcp/{__version__} (+https://github.com/AlexeyShalaev/hse-lms-mcp)",
                "Accept": "application/json",
            },
        )
        self._user: ElectivesUser | None = None
        self._ops: list[SelectionOp] | None = None
        self._last = 0.0
        self._lock = threading.RLock()

    def __enter__(self) -> Electives:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the HTTP connection pool."""
        self.http.close()

    def __repr__(self) -> str:
        return f"Electives(host={self.host!r}, op_id={self.op_id!r})"

    # ---------------------------------------------------------------- token

    def save_token(self, token: str) -> None:
        """Keep the token in ``electives.json`` (mode 600) so later processes, e.g. the MCP server, pick it up."""
        if not self.token_file:
            raise ValueError("this client was created with token_file=None")
        private_write(self.token_file, json.dumps({"token": parse_token(token), "host": self.host}))
        self._user = self._ops = None

    def _token(self) -> str:
        if self._live:
            return self._live
        if self._fixed:
            return self._fixed
        if self.token_file and self.token_file.exists():
            try:
                saved = json.loads(self.token_file.read_text()).get("token")
            except (ValueError, AttributeError):
                saved = None
            if saved:
                return parse_token(str(saved))
        raise SessionExpiredError(_EXPIRED)

    # ---------------------------------------------------------------- login

    def can_login(self) -> bool:
        """Whether `login` has what it needs: a stored HSE login and password, and no rejection in this process."""
        if not self.allow_password or self._password_rejected:
            return False
        user = self.creds.username()
        return bool(user and self.creds.password(user))

    def _credentials(self, password_prompt: Callable[[str], str | None] | None) -> tuple[str, str]:
        if self._password_rejected:
            raise LoginError("the password was already rejected in this process; not retrying (lockout risk)")
        user = self.creds.username()
        pw = self.creds.password(user) if user and self.allow_password else None
        if not pw and user and password_prompt and self.allow_password:
            pw = password_prompt(user)
        if not user or not pw:
            raise SessionExpiredError(_EXPIRED)
        return user, pw

    def _hop(self, c: httpx.Client, method: str, url: httpx.URL | str, **kwargs: Any) -> httpx.Response:
        self._wait()
        return c.request(method, url, **kwargs)

    def _adfs(self, c: httpx.Client, r: httpx.Response, url: httpx.URL) -> tuple[httpx.Response, httpx.URL, bool]:
        """Follow redirects inside auth.hse.ru. Returns the last response, its URL and whether ADFS has sent the
        browser back to the courseselect callback (then the URL is the callback with the token fragment)."""
        for _ in range(10):
            if r.status_code not in _REDIRECTS:
                return r, url, False
            loc = url.join(r.headers.get("location", ""))
            if loc.host != ADFS_HOST:
                if loc.scheme != "https" or loc.host != self.host or loc.path != _CALLBACK:
                    raise UnsafeRedirectError(f"the ADFS login went to {loc.host}{loc.path}; stopped")
                return r, loc, True
            url = loc
            r = self._hop(c, "GET", url)
        raise LoginError(f"too many redirects at {ADFS_HOST}")

    def login(self, password_prompt: Callable[[str], str | None] | None = None) -> ElectivesUser:
        """Log in through ADFS (auth.hse.ru) with the HSE password and keep the fresh token (in memory and in
        ``electives.json``). One password attempt per process: a rejection is never retried (AD lockout).

        Raises:
            SessionExpiredError: no stored login and password (and no prompt).
            LoginError: ADFS rejected the password or asked for something else (a second factor).
            UnsafeRedirectError: the flow tried to leave auth.hse.ru and the courseselect host.
        """
        with self._lock:
            user, pw = self._credentials(password_prompt)
            headers = {"User-Agent": self.http.headers["User-Agent"]}
            with httpx.Client(
                timeout=self.http.timeout, transport=self._transport, follow_redirects=False, headers=headers
            ) as c:
                r = self._hop(c, "GET", f"https://{self.host}/auth/student/redirect/")
                try:
                    url = httpx.URL(str(r.json()["url"]))
                except (ValueError, KeyError, TypeError) as e:
                    raise LoginError(f"{self.host} did not give the ADFS login address (HTTP {r.status_code})") from e
                if url.scheme != "https" or url.host != ADFS_HOST:
                    raise UnsafeRedirectError(f"the login address points to {url.host}, not {ADFS_HOST}; stopped")
                r, url, back = self._adfs(c, self._hop(c, "GET", url), url)
                if not back:
                    soup = BeautifulSoup(r.text, "html.parser")
                    field = soup.find("input", attrs={"name": "Password"})
                    form = field.find_parent("form") if field else None
                    if form is None:
                        raise LoginError(
                            f"{ADFS_HOST} asked for something other than the password (a second factor?); log in "
                            "in the browser and use `hse-lms electives token`"
                        )
                    action = url.join(str(form.get("action") or ""))
                    if action.scheme != "https" or action.host != ADFS_HOST:
                        raise UnsafeRedirectError(f"the ADFS form posts to {action.host}; stopped")
                    data = {str(i["name"]): str(i.get("value") or "") for i in form.find_all("input") if i.get("name")}
                    data.pop("Kmsi", None)
                    data.update({"UserName": user, "Password": pw, "AuthMethod": "FormsAuthentication"})
                    r, url, back = self._adfs(c, self._hop(c, "POST", action, data=data), action)
                    if not back:
                        self._password_rejected = True
                        err = BeautifulSoup(r.text, "html.parser").find(id="errorText")
                        text = err.get_text(" ", strip=True) if err else ""
                        raise LoginError(f"{ADFS_HOST} rejected the login: {text or f'HTTP {r.status_code}'}")
                fragment = dict(parse_qsl(url.fragment))
                if not fragment.get("access_token") and not fragment.get("id_token"):
                    raise LoginError(f"{ADFS_HOST} sent no token back to {self.host}")
                r = self._hop(c, "GET", f"https://{self.host}{_EXCHANGE}", params=fragment)
                raw = r.cookies.get("token")
                if not raw:
                    raise LoginError(f"{self.host} did not set the session cookie after the ADFS login")
                token = parse_token(raw)
            self._live = token
            self._user = self._ops = None
            if self.token_file:
                private_write(self.token_file, json.dumps({"token": token, "host": self.host}))
            self._renewing = True
            try:
                return self.user()
            finally:
                self._renewing = False

    # ------------------------------------------------------------ transport

    def _wait(self) -> None:
        dt = time.monotonic() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last = time.monotonic()

    def call(self, method: str, params: dict[str, str] | None = None, *, body: Any = None) -> Any:
        """GET ``/hse/<method>`` (or POST the JSON ``body``) with the token cookie and return the parsed JSON.
        A missing or dead token is renewed once through `login` when a password is stored."""
        if not re.fullmatch(r"[a-z0-9_]+(/[a-z0-9_]+)?", method):
            raise ValueError(f"bad method name {method!r}")
        try:
            return self._call(method, params, body)
        except SessionExpiredError:
            if self._renewing or not self.can_login():
                raise
        self.login()
        if params and "p_key" in params:
            params = {**params, "p_key": self._token()}
        return self._call(method, params, body)

    def _call(self, method: str, params: dict[str, str] | None, body: Any = None) -> Any:
        token = self._token()
        with self._lock:
            self._wait()
            headers = {"Cookie": f"token={token}"}
            if body is None:
                r = self.http.get(f"/hse/{method}", params=params, headers=headers)
            else:
                r = self.http.post(f"/hse/{method}", params=params, json=body, headers=headers)
        if r.status_code in (301, 302, 303, 307, 308):
            raise SessionExpiredError(f"{method}: redirected to {httpx.URL(r.headers.get('location', '')).path}")
        if r.status_code in (401, 403):
            raise SessionExpiredError(_EXPIRED)
        if "html" in r.headers.get("content-type", "") or r.text.lstrip().startswith("<"):
            raise ServiceUnavailableError(
                f"{self.host} returned a web page instead of JSON for {method}: the selection system is closed "
                "between waves or under maintenance (see https://electives.hse.ru/sw)"
            )
        if r.status_code != 200:
            raise LmsError(f"{method}: HTTP {r.status_code}")
        try:
            data = r.json()
        except ValueError as e:
            raise LmsError(f"{method}: the response is not JSON") from e
        if isinstance(data, dict) and str(data.get("code")) == "401":
            raise SessionExpiredError(_EXPIRED)
        return data

    def _params(self, op_id: str | None = None) -> dict[str, str]:
        student = self.user().student_id or ""
        params = {"v_id": student, "p_key": self._token(), "v_student_id": student}
        if op_id:
            params["v_op"] = op_id
        return params

    # -------------------------------------------------------------- reading

    def user(self) -> ElectivesUser:
        """Who the token belongs to. Also checks that the token is alive."""
        if self._user is None:
            d = self.call("user")
            d = d.get("data") if isinstance(d, dict) and isinstance(d.get("data"), dict) else d
            if not isinstance(d, dict):
                raise LmsError("user: unexpected response")
            self._user = ElectivesUser(
                id=_int(d.get("id")),
                student_id=_str(d.get("employee_id")),
                fio=_str(d.get("fio")),
                email=_str(d.get("email")),
                campus=_int(d.get("campus")),
                role=_int(d.get("role")),
            )
        return self._user

    def operations(self) -> list[SelectionOp]:
        """Selection operations of the student: one per programme and year (``getstudentop``)."""
        if self._ops is None:
            self._ops = [
                SelectionOp(
                    id=str(o["id"]),
                    name=str(o.get("name") or ""),
                    campaign=_int(o.get("campany")),
                    vschb=_bool(o.get("vschb")),
                    wave2_alt=_bool(o.get("wave2_alt")),
                )
                for o in _rows(self.call("getstudentop", self._params()))
                if o.get("id")
            ]
        return self._ops

    def resolve_op(self, op_id: str | None = None) -> str:
        """The operation to use: the argument, the client default, or the only one there is."""
        if op_id or self.op_id:
            return str(op_id or self.op_id)
        ops = self.operations()
        if len(ops) == 1:
            return ops[0].id
        if not ops:
            raise LmsError("the student has no selection operations")
        listed = "; ".join(f"{o.id} = {o.name}" for o in ops)
        raise ValueError(f"several selection operations, pass op_id: {listed}")

    def campaign(self, op_id: str | None = None) -> CampaignInfo:
        """Stage and wave of the selection campaign plus the student's year and level."""
        op = self.resolve_op(op_id)
        params = self._params(op)
        sysinfo = self.call("get_system_info", params)
        student = self.call("get_student_info", params)
        sysinfo = sysinfo if isinstance(sysinfo, dict) else {}
        student = student if isinstance(student, dict) else {}
        return CampaignInfo(
            op_id=op,
            stage=_int(sysinfo.get("stage")),
            wave=_int(sysinfo.get("wave")),
            campaign=_int(sysinfo.get("campany")),
            ed_year=_int(student.get("ed_year")),
            tr_level=_int(student.get("tr_level")),
            exch=_int(student.get("exch")),
            wave2_alt=_bool(student.get("wave2_alt")),
        )

    def courses(self, op_id: str | None = None) -> ElectiveCourses:
        """Courses on offer with the student's request status (``selected2_l`` merged with ``selected2_o``, plus
        the minor's ``selected2_l_minor`` / ``selected2_o_minor``)."""
        op = self.resolve_op(op_id)
        params = self._params(op)
        full = self.call("selected2_l", params)
        short = self.call("selected2_o", params)
        minor = _rows(self.call("selected2_l_minor", params)) + _rows(self.call("selected2_o_minor", params))
        merged: dict[str, dict[str, Any]] = {}
        for row in _rows(full) + _rows(short) + minor:
            if row.get("id") is None:
                continue
            into = merged.setdefault(str(row["id"]), {})
            for k, v in row.items():
                if into.get(k) in (None, "", []):
                    into[k] = v
        head = full if isinstance(full, dict) else short if isinstance(short, dict) else {}
        return ElectiveCourses(
            op_id=op,
            stage=_int(head.get("stage")),
            wave=_int(head.get("wave")),
            credits_required=head.get("credits_required"),
            current_learn_period=head.get("current_learn_period"),
            courses=[_course(d) for d in merged.values()],
        )

    def catalog(self, tab_id: int = 3, op_id: str | None = None) -> ElectiveCatalog:
        """Courses on offer in one tab of the catalog (``disciplines2``) with free places (``disciplines2_q``).
        Tabs: 1 = "По выбору" (electives of the student's own plan), 3 = "Факультативы" (free electives from the
        whole university), 5 = "Английский язык", 6 = "Дополнительные дисциплины"; see `CATALOG_TABS`."""
        op = self.resolve_op(op_id)
        params = {**self._params(op), "v_tab_id": str(int(tab_id))}
        d = self.call("disciplines2", params)
        head = d if isinstance(d, dict) else {}
        courses = [_catalog_course(r) for r in _rows(d) if r.get("id") is not None]
        if courses:
            places = {str(r.get("id")): _int(r.get("q")) for r in _rows(self.call("disciplines2_q", params))}
            for c in courses:
                c.places = places.get(c.id)
        return ElectiveCatalog(
            op_id=op,
            tab_id=int(tab_id),
            stage=_int(head.get("stage")),
            wave=_int(head.get("wave")),
            credits_required=head.get("credits_required"),
            student_grade=head.get("student_grade"),
            total=len(courses),
            courses=courses,
        )

    def magolego(self, slot_id: str | None = None, op_id: str | None = None) -> ElectiveCatalog:
        """МагоЛего: courses of other master's programmes on offer for a pool slot of the plan
        (``getcourses_other_plans`` + ``get_courses_other_plans_quotas`` for free places). Opens in wave 2.

        Args:
            slot_id: ``course_id`` of the plan node with ``pool=True``; by default the only such slot.
        """
        op = self.resolve_op(op_id)
        if not slot_id:
            slots = [s for s in self.study_plan(op).sections if s.pool and s.course_id]
            if not slots:
                raise LmsError("the study plan has no МагоЛего slot")
            if len(slots) > 1:
                listed = "; ".join(f"{s.course_id} = {s.name}" for s in slots)
                raise ValueError(f"several МагоЛего slots, pass slot_id: {listed}")
            slot_id = slots[0].course_id
        params = self._params(op)
        d = self.call("getcourses_other_plans", {**params, "v_course_id": str(slot_id)})
        if isinstance(d, dict) and d.get("result") is False:
            raise LmsError(f"getcourses_other_plans: {_str(d.get('error')) or 'refused'}")
        quotas = {
            str(r.get("id")): _int(r.get("q"))
            for r in _rows(self.call("get_courses_other_plans_quotas", {**params, "v_parent_id": str(slot_id)}))
        }
        courses = [_pool_course(r, quotas.get(str(r["id"]))) for r in _rows(d) if r.get("id") is not None]
        return ElectiveCatalog(op_id=op, slot_id=str(slot_id), total=len(courses), courses=courses)

    def minor_plan(self, op_id: str | None = None) -> dict[str, Any]:
        """The minor part of the plan as the API returns it: ``tree_minor`` (the minor's sections and slots),
        ``myplan2_m_q`` (free places) and ``selectedminor_o`` (the chosen minor). Empty for students without a
        minor; a slot's ``id`` goes to `minor` and its ``id_sp`` to ``apply(minor_parent=...)``."""
        op = self.resolve_op(op_id)
        params = self._params(op)
        chosen = self.call("selectedminor_o", params)
        minor_id = next((r.get("id") for r in _rows(chosen) if r.get("id") is not None), None)
        tree = self.call("tree_minor", {**params, "v_minor_id": str(minor_id)}) if minor_id is not None else None
        return {
            "selectedminor_o": _rows(chosen),
            "tree_minor": _rows(tree) if tree is not None else [],
            "myplan2_m_q": _rows(self.call("myplan2_m_q", params)),
        }

    def minor(self, slot_id: str, op_id: str | None = None) -> ElectiveCatalog:
        """Courses on offer for a minor slot (``getcourses_other_plans_minor`` +
        ``get_courses_other_plans_quotas_minor``), shaped like `magolego`. ``slot_id`` is the slot's ``id`` from
        `minor_plan`. Built from the site's code; not yet seen on an account with a minor."""
        op = self.resolve_op(op_id)
        params = self._params(op)
        d = self.call("getcourses_other_plans_minor", {**params, "v_course_id": str(slot_id)})
        if isinstance(d, dict) and d.get("result") is False:
            raise LmsError(f"getcourses_other_plans_minor: {_str(d.get('error')) or 'refused'}")
        quotas = {
            str(r.get("id")): _int(r.get("q"))
            for r in _rows(self.call("get_courses_other_plans_quotas_minor", {**params, "v_parent_id": str(slot_id)}))
        }
        courses = [_pool_course(r, quotas.get(str(r["id"]))) for r in _rows(d) if r.get("id") is not None]
        return ElectiveCatalog(op_id=op, tab_id=_MINOR_TAB, slot_id=str(slot_id), total=len(courses), courses=courses)

    def study_plan(self, op_id: str | None = None) -> StudyPlan:
        """Sections of the curriculum as a tree (``myplan2``): ``parent_id`` points to the parent section."""
        op = self.resolve_op(op_id)
        params = self._params(op)
        d = self.call("myplan2", params)
        data: dict[str, Any] = d["data"] if isinstance(d, dict) and isinstance(d.get("data"), dict) else {}
        places = {str(r.get("id")): _int(r.get("q")) for r in _rows(self.call("myplan2_q", params))}
        levels: dict[Any, int] = {}
        nodes = []
        for s in data.get("variable") or []:
            if isinstance(s, dict):
                node = _plan_node(s, levels)
                if node.course_id is not None:
                    node.places = places.get(node.course_id)
                if node.level is not None:
                    levels[node.id] = node.level
                nodes.append(node)
        return StudyPlan(
            op_id=op, stage=_int(data.get("stage")), wave=_int(data.get("wave")), base=data.get("base"), sections=nodes
        )

    def request_history(self, op_id: str | None = None) -> list[dict[str, Any]]:
        """Status changes of the student's requests, for courses and for study groups, as the API returns them.
        Each item gets ``kind`` = ``course`` or ``group``."""
        op = self.resolve_op(op_id)
        params = self._params(op)
        out = []
        for kind, method in (
            ("course", "get_student_requests_status_change"),
            ("group", "get_student_group_requests_status_change"),
        ):
            out += [{"kind": kind, **_clean(r, set())} for r in _rows(self.call(method, params))]
        return out

    def schedule(self, proposal_id: str | None = None, op_id: str | None = None) -> list[CourseSchedule]:
        """Class schedule of one course (``proposal_id`` from `courses`) or, without it, of every course
        that has a request status (one call per course), split by study group. ``mine`` marks the groups the
        student is in, so the other groups of a course are the alternatives to choose from."""
        op = self.resolve_op(op_id)
        known = {c.id: c for c in self.courses(op).courses}
        if proposal_id:
            targets = [known.get(str(proposal_id)) or ElectiveCourse(id=str(proposal_id))]
        else:
            targets = [c for c in known.values() if c.status]
        params = self._params(op)
        load: dict[tuple[str, str], dict[str, Any]] = {}
        if targets:
            for r in _rows(self.call("schedule/peo", params, body=[c.id for c in targets])):
                load[(str(r.get("course_id")), str(r.get("group_id")))] = r
        out = []
        for c in targets:
            mine = {g.id: g for g in c.groups}
            groups: dict[str, ScheduleGroup] = {}
            rows = _rows(self.call("schedule", {**params, "p_id": c.id}))
            name = c.name or (_str(rows[0].get("name")) if rows else None)
            for row in rows:
                gid = str(row.get("group_id") or "")
                if gid not in groups:
                    own = mine.get(gid)
                    now = load.get((c.id, gid), {})
                    groups[gid] = ScheduleGroup(
                        id=gid,
                        name=_str(row.get("group_name")),
                        type=_str(row.get("group_type")),
                        quota=_int(now.get("group_quota", row.get("group_quota"))),
                        filled=_int(now.get("group_filled")),
                        waiting=_int(now.get("waiting", row.get("waiting"))),
                        mine=own is not None,
                        status=(own.status if own else None) or _str(row.get("enroll_status_name")),
                    )
                groups[gid].classes.append(_class(row))
            for g in groups.values():
                g.classes.sort(key=lambda k: (k.day or date.max, k.begin or ""))
            ordered = sorted(groups.values(), key=lambda g: (not g.mine, g.type or "", g.name or ""))
            out.append(CourseSchedule(course_id=c.id, name=name, status=c.status, groups=ordered))
        return out

    # -------------------------------------------------------------- writing

    def _post_disciplines(self, op: str, body: dict[str, Any], *, wait: bool = False) -> Any:
        left = 0.0 if self._last_write is None else self._last_write + _WRITE_GAP - time.monotonic()
        if left > 0 and wait:
            time.sleep(left)
        elif left > 0:
            raise ValueError(f"the site accepts one application every {_WRITE_GAP:.0f} s; try again in {left:.0f} s")
        d = self.call("disciplines", self._params(op), body=body)
        self._last_write = time.monotonic()
        if not isinstance(d, dict) or not d.get("result"):
            err = _str(d.get("error")) if isinstance(d, dict) else None
            raise LmsError(f"courseselect did not accept the request: {err or d!r}")
        data = d.get("data")
        skipped = data.get("courses") if isinstance(data, dict) else None
        if skipped:
            raise LmsError(f"courseselect did not save the request for: {skipped}")
        return d

    def _send(self, op: str, write: ElectivesWrite, dry_run: bool) -> ElectivesWrite:
        if dry_run:
            return write
        for i, body in enumerate(write.requests):
            self._post_disciplines(op, body, wait=i > 0)
        return write.model_copy(update={"sent": True})

    def apply(
        self,
        course_ids: list[str] | str,
        *,
        tab_id: int | None = None,
        minor_slot: str | None = None,
        minor_parent: str | int | None = None,
        op_id: str | None = None,
        dry_run: bool = False,
    ) -> ElectivesWrite:
        """Apply for courses from any catalog: the tabs of `catalog` (по выбору, факультативы, английский,
        дополнительные), МагоЛего (the plan's pool slot) or a minor slot. Refuses a course that already has a
        live request, a МагоЛего or minor course with no free places and more than 10 requests in processing.
        In wave 2 an accepted course still needs `choose_schedule` the same day, otherwise the site cancels it.

        Args:
            tab_id: look only in this catalog tab; by default tabs 3, 1, 6, 5, 2, 4 are searched in turn.
            minor_slot: a minor slot ``id`` from `minor_plan`, to apply for its courses (with ``minor_parent``).
            minor_parent: the slot's ``id_sp`` from `minor_plan`.
        """
        op = self.resolve_op(op_id)
        ids = list(dict.fromkeys([course_ids] if isinstance(course_ids, str) else course_ids))
        if not ids:
            raise ValueError("no courses given")
        if minor_slot and minor_parent in (None, ""):
            raise ValueError("minor_slot needs minor_parent (the slot's id_sp from minor_plan)")
        mine = {c.id: c for c in self.courses(op).courses}
        for cid in ids:
            c = mine.get(cid)
            if c and c.status not in _CAN_APPLY:
                raise ValueError(f"{c.name or cid}: there is already a request ({c.status}); withdraw it first")
        pending = sum(1 for c in mine.values() if c.status in _PENDING)
        if pending + len(ids) > _MAX_PENDING:
            raise ValueError(f"at most {_MAX_PENDING} requests may be in processing; {pending} already are")
        found: dict[str, tuple[CatalogCourse, int, Any]] = {}

        def take(courses: list[CatalogCourse], tab: int, parent: Any, pool: bool) -> None:
            for c in courses:
                if c.id in ids and c.id not in found:
                    if pool and c.places is not None and c.places <= 0:
                        raise ValueError(f"{c.name or c.id}: no free places")
                    found[c.id] = (c, tab, parent)

        for tab in [int(tab_id)] if tab_id is not None else _APPLY_TABS:
            if len(found) == len(ids):
                break
            take(self.catalog(tab, op).courses, tab, None, False)
        if len(found) < len(ids) and tab_id is None:
            slot = next((s for s in self.study_plan(op).sections if s.pool and s.course_id), None)
            if slot is not None:
                take(self.magolego(slot.course_id, op).courses, _MAGOLEGO_TAB, slot.id, True)
        if len(found) < len(ids) and minor_slot:
            take(self.minor(minor_slot, op).courses, _MINOR_TAB, minor_parent, True)
        missing = [cid for cid in ids if cid not in found]
        if missing:
            where = f"catalog tab {tab_id}" if tab_id is not None else "any catalog tab, МагоЛего or the minor"
            raise ValueError(f"not on offer in {where}: {', '.join(missing)}")
        requests: list[dict[str, Any]] = []
        for tab, parent in dict.fromkeys((t, p) for _, t, p in found.values()):
            body: dict[str, Any] = {
                "result": [{"id": cid, "deselected": False} for cid in ids if found[cid][1:] == (tab, parent)],
                "tab_id": tab,
            }
            if tab in (_MAGOLEGO_TAB, _MINOR_TAB):
                body["parent_id"] = parent
            requests.append(body)
        write = ElectivesWrite(
            action="apply",
            courses=[found[cid][0].name or cid for cid in ids],
            sent=False,
            requests=requests,
            note="status goes 'Заявка в обработке' -> 'Принята' or 'Отменена.Нет мест' within an hour; then choose "
            "the schedule (choose_schedule), or the request is cancelled",
        )
        return self._send(op, write, dry_run)

    def choose_schedule(
        self,
        course_id: str,
        group_ids: list[str] | None = None,
        *,
        op_id: str | None = None,
        dry_run: bool = False,
    ) -> ElectivesWrite:
        """Pick the study groups of a course the student has a request for: one group of every type the course
        has (lecture stream, seminar group...). Without ``group_ids`` this works only when each type has a
        single group. Groups picked before and not picked now are released."""
        op = self.resolve_op(op_id)
        mine = {c.id: c for c in self.courses(op).courses}
        course = mine.get(course_id)
        if course is None or course.status in _CAN_APPLY:
            raise ValueError(f"{course.name if course else course_id}: apply for the course first")
        (sched,) = self.schedule(course_id, op)
        if not sched.groups:
            raise ValueError(f"{course.name or course_id}: no study groups are published yet")
        by_type: dict[str, list[ScheduleGroup]] = {}
        for g in sched.groups:
            by_type.setdefault(g.type or "", []).append(g)
        known = {g.id: g for g in sched.groups}
        if group_ids is None:
            many = {t: gs for t, gs in by_type.items() if len(gs) > 1}
            if many:
                listed = "; ".join(f"{t}: " + ", ".join(f"{g.id} = {g.name}" for g in gs) for t, gs in many.items())
                raise ValueError(f"pick one group of each type: {listed}")
            chosen = [gs[0].id for gs in by_type.values()]
        else:
            chosen = list(dict.fromkeys(group_ids))
            unknown = [g for g in chosen if g not in known]
            if unknown:
                raise ValueError(f"not groups of {course.name or course_id}: {', '.join(unknown)}")
            picked = [known[g].type or "" for g in chosen]
            twice = sorted({t for t in picked if picked.count(t) > 1})
            missing = sorted(set(by_type) - set(picked))
            if twice or missing:
                raise ValueError(
                    "pick exactly one group of each type"
                    + (f"; several of: {', '.join(twice)}" if twice else "")
                    + (f"; none of: {', '.join(missing)}" if missing else "")
                )
        for gid in chosen:
            if (known[gid].quota or 0) <= 0 and not known[gid].mine:
                raise ValueError(f"{known[gid].name or gid}: no free places")
        before = [g.id for g in course.groups]
        item = {
            "id": course.id,
            "name": course.name,
            "completely_online": _int(course.extra.get("completely_online")) or 0,
            "course_ddp": _int(course.extra.get("tab_id")) == _MAGOLEGO_TAB,
            "max_groups": len(by_type),
            "wave": course.wave,
            "group_id": chosen,
            "groups": [{"group_id": g, "deselected": False} for g in chosen]
            + [{"group_id": g, "deselected": True} for g in before if g not in chosen],
            "deselected": False,
        }
        write = ElectivesWrite(
            action="schedule",
            courses=[course.name or course.id],
            sent=False,
            requests=[{"result": [item]}],
            note="the groups get the status 'В расписании' after processing (minutes up to an hour)",  # noqa: RUF001
        )
        return self._send(op, write, dry_run)

    def withdraw(
        self, course_ids: list[str] | str, *, op_id: str | None = None, dry_run: bool = False
    ) -> ElectivesWrite:
        """Withdraw requests together with their study groups. The place is not kept: applying again is only
        possible while there are free places."""
        op = self.resolve_op(op_id)
        ids = list(dict.fromkeys([course_ids] if isinstance(course_ids, str) else course_ids))
        if not ids:
            raise ValueError("no courses given")
        mine = {c.id: c for c in self.courses(op).courses}
        items = []
        names = []
        for cid in ids:
            c = mine.get(cid)
            if c is None or c.status in _CAN_APPLY:
                raise ValueError(f"{c.name if c else cid}: there is no request to withdraw")
            items.append(
                {
                    "id": c.id,
                    "deselected": True,
                    "groups": [{"group_id": g.id, "deselected": True} for g in c.groups if g.status],
                }
            )
            names.append(c.name or c.id)
        write = ElectivesWrite(
            action="withdraw",
            courses=names,
            sent=False,
            requests=[{"result": items}],
            note="the request shows 'Заявка в обработке' while the site processes the withdrawal",
        )
        return self._send(op, write, dry_run)
