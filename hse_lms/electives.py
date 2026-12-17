"""courseselect.hse.ru (SmartWay, "Курсы по выбору") client: read-only.

The site is an Angular app over a JSON API at ``/hse/<method>``. A session is the ``token`` cookie (32 hex
characters, lives about an hour) that the site sets after an ADFS login at auth.hse.ru. Every API call carries it
twice: as the cookie and as the ``p_key`` query parameter, next to the student uuid (``v_id`` = ``v_student_id``)
and the selection operation (``v_op``).

Only reading is implemented. Calls that file, withdraw or change course requests are deliberately absent.
The token never appears in errors, and ``p_key`` is masked in the ``httpx`` log.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from types import TracebackType
from typing import Any

import httpx

from .__version__ import __version__
from .config import config_dir, private_write
from .errors import LmsError, ServiceUnavailableError, SessionExpiredError, UnsafeRedirectError
from .models import (
    CampaignInfo,
    CourseSchedule,
    ElectiveCourse,
    ElectiveCourses,
    ElectiveGroup,
    ElectivesUser,
    PlanSection,
    SelectionOp,
    StudyPlan,
)

__all__ = ["ELECTIVES_HOSTS", "Electives"]

ELECTIVES_HOSTS = ("courseselect.hse.ru", "smartway.hse.ru")
_SECRET_KEYS = frozenset({"token", "password", "login", "p_key"})
_TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{8,256}")
_EXPIRED = (
    "the courseselect token is missing or expired (it lives about an hour): log in to courseselect.hse.ru in the "
    "browser, copy the `token` cookie and run `hse-lms electives token`, or set HSE_LMS_ELECTIVES_TOKEN"
)


class _MaskKey(logging.Filter):
    """httpx logs full request URLs at INFO; the session token travels in ``p_key``."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        if "p_key=" in msg:
            record.msg, record.args = re.sub(r"p_key=[^&\s\"']+", "p_key=***", msg), None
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
    return None if v is None or v == "" else str(v)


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
        ElectiveGroup(id=str(g["id"]), status=statuses.get(str(g["id"])))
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

    # ------------------------------------------------------------ transport

    def _wait(self) -> None:
        dt = time.monotonic() - self._last
        if dt < self.min_interval:
            time.sleep(self.min_interval - dt)
        self._last = time.monotonic()

    def call(self, method: str, params: dict[str, str] | None = None) -> Any:
        """GET ``/hse/<method>`` with the token cookie and return the parsed JSON. Read-only methods only."""
        if not re.fullmatch(r"[a-z0-9_]+", method):
            raise ValueError(f"bad method name {method!r}")
        token = self._token()
        with self._lock:
            self._wait()
            r = self.http.get(f"/hse/{method}", params=params, headers={"Cookie": f"token={token}"})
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
        """Courses on offer with the student's request status (``selected2_l`` merged with ``selected2_o``)."""
        op = self.resolve_op(op_id)
        params = self._params(op)
        full = self.call("selected2_l", params)
        short = self.call("selected2_o", params)
        merged: dict[str, dict[str, Any]] = {}
        for row in _rows(full) + _rows(short):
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

    def study_plan(self, op_id: str | None = None) -> StudyPlan:
        """Sections of the curriculum as a tree (``myplan2``): ``parent_id`` points to the parent section."""
        op = self.resolve_op(op_id)
        d = self.call("myplan2", self._params(op))
        data: dict[str, Any] = d["data"] if isinstance(d, dict) and isinstance(d.get("data"), dict) else {}
        return StudyPlan(
            op_id=op,
            stage=_int(data.get("stage")),
            wave=_int(data.get("wave")),
            base=data.get("base"),
            sections=[
                PlanSection(
                    id=s["id_sp"] if s.get("id_sp") is not None else "",
                    parent_id=s.get("parent_id"),
                    name=_str(s.get("section_name")),
                    level=_int(s.get("section_level")),
                    credits=_float(s.get("section_credits")),
                    capacity_from=s.get("group_capacity_from"),
                    capacity_to=s.get("group_capacity_to"),
                )
                for s in data.get("variable") or []
                if isinstance(s, dict)
            ],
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
        that has a request status (one call per course)."""
        op = self.resolve_op(op_id)
        if proposal_id:
            targets = [ElectiveCourse(id=str(proposal_id))]
        else:
            targets = [c for c in self.courses(op).courses if c.status]
        params = self._params(op)
        out = []
        for c in targets:
            raw = self.call("schedule", {**params, "p_id": c.id})
            out.append(CourseSchedule(course_id=c.id, name=c.name, status=c.status, schedule=raw))
        return out
