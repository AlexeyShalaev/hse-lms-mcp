"""edu.hse.ru (HSE SmartLMS, Moodle) client.

Login chain: ``/auth/oidckc/`` -> Keycloak ``saml.hse.ru/realms/hse`` (form_post) -> back to ``/auth/oidckc/``.
A dead MoodleSession is renewed silently while the Keycloak SSO cookie lives; otherwise the password is used,
one attempt per process: Keycloak locks accounts after repeated failures.

Safety rules baked in: only https on edu.hse.ru and saml.hse.ru, any other redirect is an error; at most one
request per ``min_interval`` seconds; ``logout.php`` is never called; writes need ``allow_write=True``.
"""

from __future__ import annotations

import functools
import hashlib
import json
import mimetypes
import re
import threading
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from types import TracebackType
from typing import Any, Concatenate, ParamSpec, TypeVar
from urllib.parse import parse_qs, unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx

from . import parsing
from .__version__ import __version__
from .config import CredentialProvider, SessionStore, config_dir, parse_cookie
from .errors import (
    LmsError,
    LoginError,
    MethodNotAvailableError,
    SessionExpiredError,
    SubmissionError,
    UnsafeRedirectError,
    WriteNotAllowedError,
)
from .models import (
    Course,
    CourseContents,
    Deadline,
    Discussion,
    FileRef,
    GradeItem,
    Module,
    ModuleDetail,
    QuizAttempt,
    QuizReview,
    Section,
    SessionInfo,
    SubmissionStatus,
    SubmitResult,
)

__all__ = ["BASE_URL", "FileInput", "Lms"]

BASE_URL = "https://edu.hse.ru"
LMS_HOST = "edu.hse.ru"
SSO_HOST = "saml.hse.ru"
_REDIRECT = (301, 302, 303, 307, 308)
_ZIP_SUFFIXES = (".docx", ".pptx", ".xlsx", ".zip", ".odt", ".odp", ".ods")
_FETCH_ATTEMPTS = 4

# A file to submit: a path on disk, or ``(name, content)`` already in memory.
FileInput = Path | str | tuple[str, bytes]

_P = ParamSpec("_P")
_R = TypeVar("_R")


def _is_login_path(path: str) -> bool:
    return "/login/" in path or path.endswith("hselogin.php")


def _host_ok(url: str, hosts: Iterable[str]) -> bool:
    p = urlparse(url)
    return p.scheme == "https" and p.hostname in set(hosts) and p.port in (None, 443)


def _describe(url: str) -> str:
    p = urlparse(url)
    port = f":{p.port}" if p.port else ""
    return f"{p.scheme}://{p.hostname}{port}{p.path}"


def _safe_name(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1].strip().lstrip(".")
    return re.sub(r"[\x00-\x1f]", "", name) or "file"


def _looks_truncated(data: bytes, name: str) -> bool:
    """edu.hse.ru sometimes ends chunked transfers early without an error."""
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        return b"%%EOF" not in data[-2048:]
    if suffix in _ZIP_SUFFIXES:
        try:
            with zipfile.ZipFile(BytesIO(data)) as z:
                return z.testzip() is not None
        except zipfile.BadZipFile:
            return True
    return False


@dataclass(frozen=True)
class _Fetched:
    """What a GET of a file URL turned out to be."""

    kind: str  # "file" | "html" | "external"
    url: str
    name: str = ""
    content: bytes = b""
    html: str = ""


def _session(fn: Callable[Concatenate[Lms, _P], _R]) -> Callable[Concatenate[Lms, _P], _R]:
    """Run with a live session; on expiry log in again once and retry."""

    @functools.wraps(fn)
    def wrapper(self: Lms, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self._lock:
            if self.sesskey is None:
                self.login()
            try:
                return fn(self, *args, **kwargs)
            except SessionExpiredError:
                self.sesskey = None
                self.login()
                return fn(self, *args, **kwargs)

    return wrapper


class Lms:
    """Client for one user's account. Thread-safe: calls are serialized and rate-limited.

    Auth modes, combine freely; the first that works is used:

    * ``Lms(cookie="MoodleSession=...")``: a session copied from the browser;
    * ``Lms(username=..., password=...)`` or credentials from env, keyring or ``credentials.json``;
    * a saved session (``session_file``, default ``~/.config/hse-lms/session.json``) reused across runs.

    Args:
        cookie: ``MoodleSession`` value or a ``name=value; ...`` cookie header copied from the browser.
        username: HSE login (e-mail). Overrides env, config and ``credentials.json``.
        password: HSE password. Overrides env, keyring and ``credentials.json``.
        session_file: where the session is kept. ``True`` = default path, ``None``/``False`` = memory only.
        allow_password: ``False`` forbids the password step: only a live session or SSO renewal.
        allow_write: ``True`` enables `submit_assignment`.
        use_keyring: look up the password in the OS keyring.
        min_interval: minimum seconds between two requests.
        timeout: HTTP timeout in seconds.
        timezone: IANA zone for the datetimes the client returns.
        transport: custom httpx transport (tests use ``httpx.MockTransport``).
    """

    def __init__(
        self,
        *,
        cookie: str | None = None,
        username: str | None = None,
        password: str | None = None,
        session_file: Path | str | bool | None = True,
        allow_password: bool = True,
        allow_write: bool = False,
        use_keyring: bool = True,
        min_interval: float = 0.7,
        timeout: float = 30.0,
        timezone: str = "Europe/Moscow",
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        path: Path | None
        if session_file is True:
            path = config_dir() / "session.json"
        elif session_file:
            path = Path(session_file).expanduser()
        else:
            path = None
        self.store = SessionStore(path)
        self.creds = CredentialProvider(username, password, use_keyring=use_keyring)
        self.allow_password = allow_password
        self.allow_write = allow_write
        self.min_interval = min_interval
        self.tz = ZoneInfo(timezone)
        self.http = httpx.Client(
            follow_redirects=False,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": f"hse-lms-mcp/{__version__} (+https://github.com/AlexeyShalaev/hse-lms-mcp)"},
        )
        self.store.load(self.http.cookies)
        for name, value in parse_cookie(cookie or "").items():
            self.http.cookies.set(name, value, domain=LMS_HOST, path="/")
        self.sesskey: str | None = None
        self.userid: int | None = None
        self.login_path: str | None = None
        self._password_rejected = False
        self._last = 0.0
        self._lock = threading.RLock()
        self._cm_types: dict[int, str] = {}

    def __enter__(self) -> Lms:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        """Close the HTTP connection pool."""
        self.http.close()

    def __repr__(self) -> str:
        return f"Lms(userid={self.userid!r}, login_path={self.login_path!r}, allow_write={self.allow_write})"

    # ---------------------------------------------------------------- transport

    def _wait(self) -> None:
        dt = time.monotonic() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last = time.monotonic()

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        self._wait()
        return self.http.request(method, url, **kwargs)

    def _next(self, url: str, r: httpx.Response) -> str:
        """Location of a redirect inside edu.hse.ru, or raise."""
        loc = urljoin(url, str(r.headers.get("location", "")))
        if _is_login_path(urlparse(loc).path):
            raise SessionExpiredError("LMS redirected to the login page")
        if not _host_ok(loc, {LMS_HOST}):
            raise UnsafeRedirectError(_describe(loc))
        return loc

    def get(self, path: str, max_redirects: int = 5) -> httpx.Response:
        """GET a page of edu.hse.ru, following redirects only inside edu.hse.ru."""
        url = urljoin(BASE_URL, path)
        if not _host_ok(url, {LMS_HOST}):
            raise UnsafeRedirectError(_describe(url))
        for _ in range(max_redirects + 1):
            r = self._request("GET", url)
            if r.status_code not in _REDIRECT:
                return r
            url = self._next(url, r)
        raise UnsafeRedirectError("too many redirects")

    def ajax(self, method: str, args: dict[str, Any]) -> Any:
        """Call a Moodle AJAX web service (``lib/ajax/service.php``) under the browser session."""
        r = self._request(
            "POST",
            f"{BASE_URL}/lib/ajax/service.php",
            params={"sesskey": self.sesskey or "", "info": method},
            json=[{"index": 0, "methodname": method, "args": args}],
            headers={"X-Requested-With": "XMLHttpRequest"},
        )
        if r.status_code in _REDIRECT:
            raise SessionExpiredError("AJAX call was redirected")
        try:
            item = r.json()[0]
        except (ValueError, KeyError, IndexError) as e:
            raise SessionExpiredError("AJAX returned a non-JSON page") from e
        if item.get("error"):
            exc = item.get("exception") or {}
            code = exc.get("errorcode")
            if code == "servicenotavailable":
                raise MethodNotAvailableError(method)
            if code in ("servicerequireslogin", "invalidsesskey", "requireloginerror"):
                raise SessionExpiredError(code)
            raise LmsError(f"{method}: {code}: {exc.get('message')}")
        return item["data"]

    def _fetch(self, url: str, max_redirects: int = 5) -> _Fetched:
        """GET a file URL inside edu.hse.ru. Retries a body that looks truncated."""
        url = urljoin(BASE_URL, url)
        for attempt in range(_FETCH_ATTEMPTS):
            r = self._request("GET", url)
            for _ in range(max_redirects):
                if r.status_code not in _REDIRECT:
                    break
                loc = urljoin(url, str(r.headers.get("location", "")))
                if _is_login_path(urlparse(loc).path):
                    raise SessionExpiredError("LMS redirected to the login page")
                if not _host_ok(loc, {LMS_HOST}):
                    return _Fetched(kind="external", url=_describe(loc))
                url = loc
                r = self._request("GET", url)
            if r.status_code in _REDIRECT:
                raise UnsafeRedirectError("too many redirects")
            if r.status_code != 200:
                raise LmsError(f"HTTP {r.status_code} for {_describe(url)}")
            if "text/html" in r.headers.get("content-type", ""):
                return _Fetched(kind="html", url=url, html=r.text)
            cd = r.headers.get("content-disposition", "")
            m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
            name = _safe_name(unquote(m.group(1)) if m else parsing.file_name(url))
            if not _looks_truncated(r.content, name) or attempt == _FETCH_ATTEMPTS - 1:
                return _Fetched(kind="file", url=url, name=name, content=r.content)
        raise AssertionError("unreachable")

    # -------------------------------------------------------------------- login

    def _read_my(self) -> None:
        r = self.get("/my/")
        key = parsing.sesskey(r.text)
        if not key:
            raise SessionExpiredError("no sesskey on /my/")
        self.sesskey, self.userid = key, parsing.userid(r.text)

    def login(self, password_prompt: Callable[[str], str | None] | None = None) -> SessionInfo:
        """Make sure there is a live session: reuse it, renew it via SSO, or log in with the password.

        Args:
            password_prompt: asked for the password when no stored one is found (CLI uses getpass).

        Raises:
            SessionExpiredError: the session is dead and there are no credentials (or passwords are disallowed).
            LoginError: Keycloak rejected the password or asked for something the client cannot do.
            UnsafeRedirectError: the login chain left edu.hse.ru / saml.hse.ru.
        """
        with self._lock:
            try:
                self._read_my()
                self.login_path = "session"
            except SessionExpiredError:
                for c in list(self.http.cookies.jar):
                    if c.name.startswith("MoodleSession"):
                        self.http.cookies.jar.clear(c.domain, c.path, c.name)
                self.login_path = self._sso(password_prompt)
                self._read_my()
            self.store.save(self.http.cookies)
            return SessionInfo(userid=self.userid, login_path=self.login_path)

    def _password(self, password_prompt: Callable[[str], str | None] | None) -> tuple[str, str]:
        if self._password_rejected:
            raise LoginError("the password was already rejected in this process; not retrying (lockout risk)")
        user = self.creds.username()
        pw = self.creds.password(user) if user else None
        if not pw and user and password_prompt and self.allow_password:
            pw = password_prompt(user)
        if not self.allow_password or not user or not pw:
            raise SessionExpiredError(
                "session expired and no credentials to log in again: pass a fresh cookie "
                "or set HSE_LMS_USERNAME / HSE_LMS_PASSWORD (or run `hse-lms login --setup`)"
            )
        return user, pw

    def _sso(
        self,
        password_prompt: Callable[[str], str | None] | None,
        *,
        start: str = f"{BASE_URL}/auth/oidckc/",
        hosts: frozenset[str] = frozenset({LMS_HOST, SSO_HOST}),
        home: str = LMS_HOST,
        not_done: tuple[str, ...] = ("/login/", "/auth/"),
    ) -> str:
        """Walk an HSE Keycloak login chain from ``start`` until it lands on ``home`` outside ``not_done`` paths.

        The same Keycloak SSO session serves edu.hse.ru and the other HSE sites (lms.hse.ru via lk.hse.ru,
        pmo.hse.ru, lk.hse.ru). Returns ``sso`` or ``password``.
        """
        return self._sso_walk(password_prompt, start=start, hosts=hosts, home=home, not_done=not_done)[0]

    def _sso_walk(
        self,
        password_prompt: Callable[[str], str | None] | None,
        *,
        start: str,
        hosts: frozenset[str],
        home: str,
        not_done: tuple[str, ...],
    ) -> tuple[str, str]:
        """`_sso` that also returns the URL it landed on (not requested yet)."""
        url, method, data = start, "GET", None
        used_password = False
        for _ in range(12):
            r = self._request(method, url, data=data)
            if r.status_code in _REDIRECT:
                loc = urljoin(url, str(r.headers.get("location", "")))
                if not _host_ok(loc, hosts):
                    raise UnsafeRedirectError(_describe(loc))
                p = urlparse(loc)
                if p.hostname == home and not (not_done and p.path.startswith(not_done)):
                    return ("password" if used_password else "sso"), loc
                url, method, data = loc, "GET", None
                continue
            if r.status_code != 200:
                raise LoginError(f"HTTP {r.status_code} at {_describe(url)}")
            page = parsing.soup(r.text)
            back = next(
                (
                    f
                    for f in page.find_all("form")
                    if urlparse(urljoin(url, str(f.get("action", "")))).hostname in hosts - {SSO_HOST}
                ),
                None,
            )
            if back is not None:  # Keycloak form_post page: code and state go back to the site
                url, method = urljoin(url, str(back["action"])), "POST"
                data = {str(i["name"]): str(i.get("value", "")) for i in back.find_all("input") if i.get("name")}
                if not _host_ok(url, hosts - {SSO_HOST}):
                    raise UnsafeRedirectError(_describe(url))
                continue
            form = page.select_one("form#kc-form-login")
            if form is None:
                title = page.title.get_text(strip=True) if page.title else "?"
                raise LoginError(f"unexpected login page {title!r} at {_describe(url)}: second factor or captcha?")
            if used_password:
                self._password_rejected = True
                err = page.select_one("#input-error, .kc-feedback-text, .alert-error, .pf-c-alert__title")
                raise LoginError("Keycloak rejected the password: " + (parsing.text(err) if err else "no message"))
            user, pw = self._password(password_prompt)
            url = urljoin(url, str(form["action"]))
            if not _host_ok(url, {SSO_HOST}):
                raise UnsafeRedirectError(f"login form posts to {_describe(url)}")
            method, data, used_password = "POST", {"username": user, "password": pw, "credentialId": ""}, True
        raise UnsafeRedirectError("too many steps in SSO")

    # ------------------------------------------------------------------ reading

    def _dt(self, ts: int | None) -> datetime | None:
        return datetime.fromtimestamp(ts, self.tz) if ts else None

    @_session
    def whoami(self) -> SessionInfo:
        """Check the session (logging in again if needed) and return who is logged in."""
        return SessionInfo(userid=self.userid, login_path=self.login_path or "session")

    @_session
    def courses(self, classification: str = "inprogress") -> list[Course]:
        """Courses you are enrolled in.

        Args:
            classification: ``inprogress``, ``all``, ``future``, ``past``, ``favourites`` or ``hidden``.
        """
        offset, raw = 0, []
        while True:
            d = self.ajax(
                "core_course_get_enrolled_courses_by_timeline_classification",
                {"offset": offset, "limit": 12, "classification": classification, "sort": "fullname"},
            )
            raw += d["courses"]
            if not d["courses"] or d["nextoffset"] == offset:
                break
            offset = d["nextoffset"]
        return [
            Course(
                id=c["id"],
                fullname=c["fullname"],
                shortname=c.get("shortname", ""),
                category=c.get("coursecategory"),
                progress=c.get("progress") if c.get("hasprogress") else None,
                start=self._dt(c.get("startdate")),
                end=self._dt(c.get("enddate")),
                favourite=bool(c.get("isfavourite")),
                hidden=bool(c.get("hidden")),
                url=c.get("viewurl") or f"{BASE_URL}/course/view.php?id={c['id']}",
            )
            for c in raw
        ]

    @_session
    def course_state(self, course_id: int) -> dict[str, Any]:
        """Raw ``core_courseformat_get_state``: course, sections and modules as Moodle returns them."""
        raw = self.ajax("core_courseformat_get_state", {"courseid": int(course_id)})
        state: dict[str, Any] = json.loads(raw) if isinstance(raw, str) else raw
        return state

    @_session
    def course(self, course_id: int, include_text: bool = False) -> CourseContents:
        """Sections of a course with their visible modules.

        Args:
            course_id: course id from `courses`.
            include_text: also read label texts and section summaries (one extra page load).
        """
        st = self.course_state(course_id)
        labels: dict[int, str] = {}
        summaries: dict[int, str] = {}
        if include_text:
            labels, summaries = parsing.labels_and_summaries(self.get(f"/course/view.php?id={int(course_id)}").text)
        cms = {str(c["id"]): c for c in st["cm"]}
        sections = []
        for s in sorted(st["section"], key=lambda s: s["number"]):
            modules = []
            for cmid in s["cmlist"]:
                c = cms.get(str(cmid))
                if not c or not c.get("uservisible"):
                    continue
                kind = c.get("module") or (c.get("plugin") or "").removeprefix("mod_")
                self._cm_types[int(c["id"])] = kind
                url = c.get("url") or ""
                modules.append(
                    Module(
                        cmid=int(c["id"]),
                        name=c["name"],
                        type=kind,
                        url=url if url and "undefined" not in url else None,
                        visible=bool(c.get("visible", True)),
                        restricted=bool(c.get("hascmrestrictions")),
                        text=labels.get(int(c["id"])),
                    )
                )
            sections.append(
                Section(
                    id=int(s["id"]),
                    number=s["number"],
                    title=s["title"],
                    visible=bool(s.get("visible", True)),
                    restricted=bool(s.get("hasrestrictions")),
                    summary=summaries.get(s["number"]),
                    modules=modules,
                )
            )
        return CourseContents(course_id=int(course_id), sections=sections)

    @_session
    def deadlines(self, days_back: int = 0, days_ahead: int = 60, limit: int = 50) -> list[Deadline]:
        """Dated events (due dates, quiz closing times) from the LMS calendar across all courses."""
        now = int(time.time())
        d = self.ajax(
            "core_calendar_get_action_events_by_timesort",
            {"limitnum": limit, "timesortfrom": now - 86400 * days_back, "timesortto": now + 86400 * days_ahead},
        )
        out = []
        for e in d["events"]:
            url = e.get("url")
            cmid = (parse_qs(urlparse(url).query).get("id") or [""])[0] if url else ""
            action = e.get("action") or {}
            out.append(
                Deadline(
                    name=e["name"],
                    course_id=e["course"]["id"],
                    course=e["course"]["fullname"],
                    type=e.get("modulename"),
                    cmid=int(cmid) if cmid.isdigit() else None,
                    due=datetime.fromtimestamp(e["timesort"], self.tz),
                    overdue=bool(e.get("overdue")),
                    actionable=bool(action.get("actionable")),
                    action=action.get("name"),
                    url=url,
                )
            )
        return out

    def _module_by_redirect(self, cmid: int, kind: str) -> ModuleDetail | str:
        """url and resource modules: a redirect tells where they point. Returns the page HTML otherwise."""
        r = self._request("GET", f"{BASE_URL}/mod/{kind}/view.php?id={cmid}")
        if r.status_code in _REDIRECT:
            loc = urljoin(BASE_URL, str(r.headers.get("location", "")))
            if _is_login_path(urlparse(loc).path):
                raise SessionExpiredError("LMS redirected to the login page")
            inside = _host_ok(loc, {LMS_HOST})
            if inside and urlparse(loc).path.startswith("/course/view.php"):
                return ModuleDetail(
                    cmid=cmid, type=kind, description="The LMS sent you back to the course page: no access yet."
                )
            if kind == "resource" and inside:
                name = parsing.file_name(loc)
                return ModuleDetail(cmid=cmid, type=kind, title=name, files=[FileRef(name=name, url=loc)])
            return ModuleDetail(cmid=cmid, type=kind, target_url=loc)
        if r.status_code != 200:
            raise LmsError(f"HTTP {r.status_code} for module {cmid}")
        if "text/html" not in r.headers.get("content-type", ""):
            name = parsing.file_name(str(r.url))
            return ModuleDetail(cmid=cmid, type=kind, title=name, files=[FileRef(name=name, url=str(r.url))])
        return r.text

    @_session
    def module(self, cmid: int, type: str | None = None) -> ModuleDetail:
        """Contents of one activity: description, dates, files and, by type, submission status, page text,
        quiz info or link target.

        Args:
            cmid: course module id, the ``id=`` of ``/mod/<type>/view.php``.
            type: ``assign``, ``quiz``, ``page``, ``url``, ``folder``, ``resource``, ``forum``... Optional for
                modules this client already saw in `course`.

        Raises:
            ValueError: the type is unknown.
        """
        cmid = int(cmid)
        kind = type or self._cm_types.get(cmid)
        if not kind:
            raise ValueError("module type unknown: pass type (assign, quiz, page, url, folder, resource, forum)")
        if kind in ("url", "resource"):
            got = self._module_by_redirect(cmid, kind)
            if isinstance(got, ModuleDetail):
                return got
            html = got
        else:
            html = self.get(f"/mod/{kind}/view.php?id={cmid}").text
        info = parsing.common(html, BASE_URL)
        detail = ModuleDetail(
            cmid=cmid,
            type=kind,
            title=info.title,
            dates=info.dates,
            description=info.description,
            files=info.files,
        )
        if kind == "assign":
            detail.submission = parsing.submission_status(html, BASE_URL)
        elif kind == "quiz":
            detail.quiz_info = parsing.quiz_info(html)
        elif kind == "page":
            detail.text = parsing.page_body(html)
        elif kind == "url":
            detail.target_url = parsing.url_target(html)
        return detail

    def assignment(self, cmid: int) -> ModuleDetail:
        """Shortcut for ``module(cmid, "assign")``."""
        return self.module(cmid, "assign")

    @_session
    def grades(self, course_id: int) -> list[GradeItem]:
        """Your grade report for a course (``/grade/report/user``)."""
        return parsing.grades(self.get(f"/grade/report/user/index.php?id={int(course_id)}").text)

    @_session
    def quiz_attempts(self, cmid: int) -> list[QuizAttempt]:
        """Your attempts at a quiz with their marks, latest first. Does not start or open an attempt."""
        return parsing.quiz_attempts(self.get(f"/mod/quiz/view.php?id={int(cmid)}").text)

    @_session
    def quiz_review(self, cmid: int, attempt_id: int | None = None) -> QuizReview:
        """A finished attempt: questions, your answers, marks, feedback and right answers if the teacher shows them.

        Only attempts that the quiz page itself offers for review are opened, so an attempt in progress is never
        touched. Pictures in ``images`` can be saved with `download`.

        Args:
            cmid: the quiz's course module id.
            attempt_id: from `quiz_attempts`; the latest reviewable attempt by default.

        Raises:
            LmsError: there is no such attempt, or its review is closed.
        """
        cmid = int(cmid)
        attempts = self.quiz_attempts(cmid)
        open_ids = [a.attempt_id for a in attempts if a.attempt_id is not None]
        if not open_ids:
            notes = "; ".join(dict.fromkeys(a.note for a in attempts if a.note))
            why = f"the review is closed ({notes})" if notes else "there are no finished attempts to review"
            raise LmsError(f"quiz {cmid}: {why}")
        chosen = open_ids[0] if attempt_id is None else int(attempt_id)
        if chosen not in open_ids:
            raise LmsError(f"quiz {cmid}: attempt {chosen} is not open for review, available: {open_ids}")
        # No redirects here: Moodle sends an unfinished attempt to the page where it is taken.
        r = self._request("GET", f"{BASE_URL}/mod/quiz/review.php?attempt={chosen}&cmid={cmid}&showall=1")
        if r.status_code in _REDIRECT and _is_login_path(
            urlparse(urljoin(BASE_URL, str(r.headers.get("location", "")))).path
        ):
            raise SessionExpiredError("LMS redirected to the login page")
        if r.status_code != 200:
            raise LmsError(f"quiz {cmid}: the LMS did not show the review of attempt {chosen} (HTTP {r.status_code})")
        summary, feedback, questions = parsing.quiz_review(r.text, BASE_URL)
        return QuizReview(
            cmid=cmid,
            attempt_id=chosen,
            title=parsing.common(r.text, BASE_URL).title,
            summary=summary,
            feedback=feedback,
            questions=questions,
        )

    @_session
    def forum(self, cmid: int, limit: int = 10, posts_per_discussion: int = 20) -> list[Discussion]:
        """Latest discussions of a forum with their posts. Each discussion costs one request."""
        topics = parsing.forum_discussions(self.get(f"/mod/forum/view.php?id={int(cmid)}").text)
        out = []
        for did, title in topics[:limit]:
            d = parsing.discussion(did, title, self.get(f"/mod/forum/discuss.php?d={did}").text, BASE_URL)
            d.posts = d.posts[:posts_per_discussion]
            out.append(d)
        return out

    def _check_url(self, url: str) -> str:
        full = urljoin(BASE_URL, url)
        if not _host_ok(full, {LMS_HOST}):
            raise UnsafeRedirectError(f"not an edu.hse.ru URL: {_describe(full)}")
        return full

    @_session
    def read_file(self, target: str | int) -> tuple[str, bytes]:
        """``(file name, content)`` of a ``pluginfile.php`` URL or of a resource module (by cmid), in memory.

        Raises:
            ValueError: the target is a page with zero or several files.
            UnsafeRedirectError: the URL or its redirects leave edu.hse.ru.
        """
        url = f"/mod/resource/view.php?id={int(target)}" if str(target).isdigit() else self._check_url(str(target))
        got = self._fetch(url)
        if got.kind == "html":
            links = parsing.file_refs(parsing.soup(got.html), BASE_URL, own_submission=False)
            if len(links) != 1:
                shown = ", ".join(f.url for f in links[:10])
                raise ValueError(f"{url} is a page with {len(links)} files, pass one of their URLs: {shown}")
            got = self._fetch(links[0].url)
        if got.kind != "file":
            raise UnsafeRedirectError(f"points outside edu.hse.ru: {got.url}")
        return got.name, got.content

    def download(self, target: str | int, dest_dir: Path | str = ".") -> Path:
        """Save a file into ``dest_dir``: a ``pluginfile.php`` URL or the cmid of a resource module.

        Returns:
            The saved path; the name comes from the server, stripped of directories.
        """
        name, content = self.read_file(target)
        dest = Path(dest_dir).expanduser() / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return dest

    # ------------------------------------------------------------------ writing

    @_session
    def submit_assignment(self, cmid: int, files: Iterable[FileInput], *, replace: bool = False) -> SubmitResult:
        """Upload files as your submission and save it. Needs ``allow_write=True``.

        An assignment that already has submitted files is refused unless ``replace=True``; then the old files
        are removed from the draft and the new ones take their place in one save. Checks the number, size and
        extensions of the files against the assignment settings first, and after saving downloads every file
        back and compares SHA-256.

        Args:
            cmid: the assignment's course module id.
            files: paths, or ``(name, content)`` pairs.
            replace: replace the files already submitted instead of refusing.

        Raises:
            WriteNotAllowedError: the client is read-only.
            SubmissionError: Moodle refused, or a file did not come back intact.
        """
        if not self.allow_write:
            raise WriteNotAllowedError("this client is read-only; create it with allow_write=True to submit")
        items = _load_files(files)
        view = f"/mod/assign/view.php?id={int(cmid)}"
        before = parsing.submission_status(self.get(view).text, BASE_URL)
        if before is None:
            raise SubmissionError("no submission status on the page: not an assignment or no access")
        if before.files and not replace:
            names = ", ".join(f.name for f in before.files)
            raise SubmissionError(f"the submission already has files: {names}; pass replace=True to replace them")
        form = _SubmissionForm.read(self.get(f"{view}&action=editsubmission").text)
        form.check(items)
        if before.files:
            self._clear_draft(form, {f.name for f in before.files})
        for name, body in items:
            self._upload(form, name, body)
        r = self._request(
            "POST", f"{BASE_URL}/mod/assign/view.php", data={**form.hidden, "submitbutton": "Save changes"}
        )
        if r.status_code not in _REDIRECT:
            errors = parsing.form_errors(r.text)
            raise SubmissionError(
                "the form was not accepted: " + ("; ".join(errors) if errors else f"HTTP {r.status_code}")
            )
        self._next(f"{BASE_URL}/mod/assign/view.php", r)
        after = parsing.submission_status(self.get(view).text, BASE_URL) or SubmissionStatus()
        sent = {name: hashlib.sha256(body).hexdigest() for name, body in items}
        verified = [
            f.name
            for f in after.files
            if f.name in sent and hashlib.sha256(self.read_file(f.url)[1]).hexdigest() == sent[f.name]
        ]
        missing = sorted(set(sent) - set(verified))
        if missing:
            raise SubmissionError("saved, but these files did not come back intact: " + ", ".join(missing))
        leftover = sorted(f.name for f in after.files if f.name not in sent)
        if leftover:
            raise SubmissionError("saved, but old files are still in the submission: " + ", ".join(leftover))
        return SubmitResult(cmid=int(cmid), uploaded=list(sent), verified=verified, status=after)

    def _draft(self, form: _SubmissionForm, action: str, **extra: str) -> Any:
        r = self._request(
            "POST",
            f"{BASE_URL}/repository/draftfiles_ajax.php",
            params={"action": action},
            data={
                "sesskey": self.sesskey or "",
                "client_id": form.client_id,
                "itemid": form.hidden["files_filemanager"],
                "filepath": "/",
                **extra,
            },
        )
        try:
            return r.json()
        except ValueError as e:
            raise SubmissionError(f"draft {action} returned HTTP {r.status_code}, not JSON") from e

    def _clear_draft(self, form: _SubmissionForm, expected: set[str]) -> None:
        """Empty the draft copy of the submission, after checking it holds exactly the submitted files."""
        listed = {str(f.get("filename")) for f in self._draft(form, "list").get("list") or []}
        if listed != expected:
            raise SubmissionError(
                f"the draft holds {sorted(listed)}, the submission {sorted(expected)}; not touching it"
            )
        for name in sorted(listed):
            self._draft(form, "delete", filename=name)
        if self._draft(form, "list").get("list"):
            raise SubmissionError("old files are still in the draft after deleting them")

    def _upload(self, form: _SubmissionForm, name: str, body: bytes) -> None:
        r = self._request(
            "POST",
            f"{BASE_URL}/repository/repository_ajax.php",
            params={"action": "upload"},
            data={
                "sesskey": self.sesskey or "",
                "repo_id": form.repo_id,
                "itemid": form.hidden["files_filemanager"],
                "author": "",
                "savepath": "/",
                "title": name,
                "ctx_id": form.context_id,
                "client_id": form.client_id,
                "env": "filemanager",
                "accepted_types[]": form.accepted_types or ["*"],
                "maxbytes": str(form.maxbytes),
                "areamaxbytes": str(form.areamaxbytes),
                "license": form.license,
            },
            files={"repo_upload_file": (name, body, mimetypes.guess_type(name)[0] or "application/octet-stream")},
            timeout=max(120.0, self.http.timeout.read or 30.0),
        )
        try:
            j = r.json()
        except ValueError as e:
            raise SubmissionError(f"{name}: upload returned HTTP {r.status_code}, not JSON") from e
        if j.get("error") or j.get("event") == "fileexists" or not (j.get("file") or j.get("url")):
            raise SubmissionError(f"{name}: upload refused: {j.get('error') or j.get('event') or 'unknown'}")


def _load_files(files: Iterable[FileInput]) -> list[tuple[str, bytes]]:
    items = []
    for f in files:
        if isinstance(f, tuple):
            items.append((_safe_name(f[0]), f[1]))
        else:
            p = Path(f).expanduser()
            items.append((p.name, p.read_bytes()))
    if not items:
        raise ValueError("no files to submit")
    return items


@dataclass
class _SubmissionForm:
    """The edit-submission form and its file manager settings."""

    hidden: dict[str, str]
    repo_id: str
    context_id: str
    client_id: str
    maxfiles: int
    maxbytes: int
    areamaxbytes: int
    accepted_types: list[str]
    license: str

    @classmethod
    def read(cls, html: str) -> _SubmissionForm:
        form = parsing.soup(html).select_one("form.mform")
        opts = parsing.filemanager_options(html)
        if form is None or opts is None:
            raise SubmissionError("no file submission form: editing is closed or the assignment takes no files")
        hidden = parsing.hidden_inputs(form)
        if "files_filemanager" not in hidden:
            raise SubmissionError("the assignment does not accept file submissions")
        return cls.from_options(hidden, opts)

    @classmethod
    def from_options(cls, hidden: dict[str, str], opts: dict[str, Any]) -> _SubmissionForm:
        """From the settings of a file manager; ``hidden["files_filemanager"]`` is its draft area."""
        picker = opts.get("filepicker") or {}
        repos = picker.get("repositories") or {}
        repo_id = next((k for k, v in repos.items() if isinstance(v, dict) and v.get("type") == "upload"), None)
        context_id = (opts.get("context") or {}).get("id")
        if not repo_id or not context_id or not opts.get("client_id"):
            raise SubmissionError("upload repository not found on the form")
        return cls(
            hidden=hidden,
            repo_id=str(repo_id),
            context_id=str(context_id),
            client_id=str(opts["client_id"]),
            maxfiles=int(opts.get("maxfiles") or -1),
            maxbytes=int(opts.get("maxbytes") or -1),
            areamaxbytes=int(opts.get("areamaxbytes") or -1),
            # The picker lists extensions; the manager may name a group ("web_image"), which uploads reject.
            accepted_types=[str(t) for t in picker.get("accepted_types") or opts.get("accepted_types") or []],
            license=str(opts.get("defaultlicense") or "unknown"),
        )

    def check(self, items: list[tuple[str, bytes]]) -> None:
        if self.maxfiles > 0 and len(items) > self.maxfiles:
            raise SubmissionError(f"at most {self.maxfiles} files allowed")
        exts = [t.lower() for t in self.accepted_types]
        for name, body in items:
            if self.maxbytes > 0 and len(body) > self.maxbytes:
                raise SubmissionError(f"{name}: {len(body)} bytes, limit {self.maxbytes}")
            if exts and all(t.startswith(".") for t in exts) and Path(name).suffix.lower() not in exts:
                raise SubmissionError(f"{name}: accepted types are {', '.join(exts)}")
