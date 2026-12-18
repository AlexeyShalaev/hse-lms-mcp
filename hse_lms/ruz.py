"""Public HSE class timetable (RUZ): any study group or teacher, no login.

ruz.hse.ru itself answers only inside the HSE network: from outside every path, ``/api/...`` included, redirects
to www.hse.ru/eduland/schedule/. The same timetable is public on www.hse.ru, where programme pages
(``<programme site>/timetable``) and staff pages show it through a JSON API:

* ``GET /n/api/timetable2/lessons?fromdate=YYYY.MM.DD&todate=YYYY.MM.DD&receiverType=3&groupoid=<id>``: lessons
  of a study group; ``receiverType=1&lectureroid=<id>`` of a teacher. ``language=2`` asks for English.
  The answer is ``{Count, Lessons, StatusCode: {Code, Description}}``, always HTTP 200. ``todate`` may be at most
  180 days after ``fromdate`` (``Code 400``). ``Code 21`` (group) and ``22`` (teacher) mean "no data": an unknown
  id and a period without classes look the same. Students, rooms and e-mails (``receiverType`` 0, 2, ``email``)
  are refused outside the HSE network.
* ``GET /n/api/timetable2/settings/<unit>``: class times of the campus and the study modules with their dates.
* ``GET /n/api/timetable2/lecturer?oid=<id>&oid=...``: staff page of each lecturer id.
* ``<programme site>/timetable``: HTML with ``data-unit`` and, for every year of study, ``data-groups``:
  ``[[name, id], ...]``.
* ``www.hse.ru/org/persons/<id>``: HTML with ``data-oids="[...]"``, the lecturer ids of a staff member.
* GraphQL ``POST /n/gql`` ``educationPrograms(query, type)``: programmes; ``POST /n/gqlu`` ``orgPersons(search)``:
  staff (at least 3 letters).

Nothing here changes anything; the client still waits between requests to be polite to the public server.
"""

from __future__ import annotations

import html
import json
import re
import threading
import time
from datetime import date, datetime, timedelta
from types import TracebackType
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

import httpx

from .__version__ import __version__
from .errors import LmsError, UnsafeRedirectError
from .models import (
    RuzCourse,
    RuzLecturer,
    RuzLesson,
    RuzModule,
    RuzPair,
    RuzProgram,
    RuzProgramTimetable,
    RuzRef,
    RuzTeacher,
)

__all__ = ["RUZ_API", "Ruz"]

RUZ_HOST = "www.hse.ru"
RUZ_API = f"https://{RUZ_HOST}/n/api/timetable2"
_GQL = f"https://{RUZ_HOST}/n/gql"
_GQL_PERSONS = f"https://{RUZ_HOST}/n/gqlu"
_PERSON_PAGE = f"https://{RUZ_HOST}/org/persons/"
_MAX_WINDOW = 180  # todate may be at most this many days after fromdate
_MAX_DAYS = 366
_NO_DATA = {21, 22}
_KINDS = {"group": ("groupoid", 3), "lecturer": ("lectureroid", 1)}
_LEVELS = {"bachelor": "ba", "master": "ma"}

Lang = Literal["ru", "en"]
Kind = Literal["group", "lecturer", "person"]

_PROGRAMS_QUERY = """query($page: Int, $pageSize: Int, $type: EducationProgramType, $q: String, $lang: String) {
  educationPrograms(page: $page, pageSize: $pageSize, type: $type, query: $q, lang: $lang) {
    total results { id title type campusLabel learningFormLabel url }
  }
}"""
_PERSONS_QUERY = """query($search: String, $language: String, $limit: Int, $offset: Int) {
  orgPersons(search: $search, language: $language, limit: $limit, offset: $offset) {
    persons { id title url positions { title units { title } } }
  }
}"""


def _s(v: Any) -> str | None:
    return None if v is None or str(v).strip() in ("", "-") else " ".join(str(v).split())


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _name(v: Any) -> str | None:
    """Group, flow and subgroup names come as ``code#kind#discipline``; the site shows the code."""
    text = _s(v)
    return _s(text.split("#")[0]) if text else None


def _day(v: Any) -> date | None:
    try:
        return datetime.strptime(str(v)[:10].replace(".", "-"), "%Y-%m-%d").date()  # noqa: DTZ007 - a bare date
    except ValueError:
        return None


def _list(v: Any) -> list[dict[str, Any]]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _lecturers(d: dict[str, Any]) -> list[RuzLecturer]:
    raw = _list(d.get("listOfLecturers")) or [d]
    out: list[RuzLecturer] = []
    for x in raw:
        name = _s(x.get("lecturer_title")) or _s(x.get("lecturer"))
        if name and all(p.name != name for p in out):
            out.append(
                RuzLecturer(
                    id=_int(x.get("lecturerOid")) or None,
                    name=name,
                    rank=_s(x.get("lecturer_rank")),
                    email=_s(x.get("lecturerEmail")),
                )
            )
    return out


def _groups(d: dict[str, Any]) -> list[RuzRef]:
    raw = _list(d.get("listGroups")) or [d]
    out: list[RuzRef] = []
    for x in raw:
        oid, name = _int(x.get("groupOid")), _name(x.get("group"))
        if oid and name and all(g.id != oid for g in out):
            out.append(RuzRef(id=oid, name=name))
    return out


def _links(d: dict[str, Any]) -> list[str]:
    links: list[str] = []
    for n in (1, 2):
        url = _s(d.get(f"url{n}"))
        if url:
            what = _s(d.get(f"url{n}_description"))
            links.append(f"{what}: {url}" if what else url)
    return links


def _lesson(d: dict[str, Any]) -> RuzLesson | None:
    day = _day(d.get("date"))
    begin, end = _s(d.get("beginLesson")), _s(d.get("endLesson"))
    if not (day and begin and end and d.get("lessonOid")):
        return None
    building, auditorium = _s(d.get("building")), _s(d.get("auditorium"))
    links = _links(d)
    notes = [n for n in (_s(d.get("note")), _s(d.get("note_description"))) if n and not any(n in x for x in links)]
    online = any("online" in (v or "").casefold() or "онлайн" in (v or "").casefold() for v in (building, auditorium))
    return RuzLesson(
        id=int(d["lessonOid"]),
        day=day,
        begin=begin,
        end=end,
        pair=_int(d.get("lessonNumberStart")) or None,
        discipline=_s(d.get("discipline")) or "",
        kind=_s(d.get("kindOfWork")),
        auditorium=auditorium,
        auditorium_id=_int(d.get("auditoriumOid")) or None,
        building=building,
        online=online,
        lecturers=_lecturers(d),
        groups=_groups(d),
        stream=_name(d.get("stream")),
        subgroup=_name(d.get("subGroup")),
        links=links,
        note="; ".join(dict.fromkeys(notes)) or None,
    )


def _windows(start: date, days: int) -> list[tuple[date, date]]:
    last = start + timedelta(days=days - 1)
    out = []
    while start <= last:
        end = min(start + timedelta(days=_MAX_WINDOW - 1), last)
        out.append((start, end))
        start = end + timedelta(days=1)
    return out


def _check_url(url: str) -> str:
    u = urlparse(url)
    host = u.hostname or ""
    if u.scheme != "https" or not (host == "hse.ru" or host.endswith(".hse.ru")):
        raise UnsafeRedirectError(f"not an HSE page: {url!r}")
    return url


class Ruz:
    """Client for the public HSE class timetable (the data of ruz.hse.ru, served by www.hse.ru). Needs no account.

    Args:
        lang: ``ru`` or ``en`` for programme and staff names; lesson names usually stay in Russian.
        min_interval: minimum seconds between two requests.
        timeout: seconds per request.
        transport: custom httpx transport (tests use ``httpx.MockTransport``).
    """

    def __init__(
        self,
        *,
        lang: Lang = "ru",
        min_interval: float = 0.5,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if lang not in ("ru", "en"):
            raise ValueError("lang must be 'ru' or 'en'")
        self.lang: Lang = lang
        self.min_interval = min_interval
        self.http = httpx.Client(
            follow_redirects=False,
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": f"hse-lms-mcp/{__version__} (+https://github.com/AlexeyShalaev/hse-lms-mcp)"},
        )
        self._settings: dict[int, dict[str, Any]] = {}
        self._last = float("-inf")  # the first request never waits, even right after boot
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"Ruz(lang={self.lang!r})"

    def __enter__(self) -> Ruz:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        self.http.close()

    # ------------------------------------------------------------ transport

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        with self._lock:
            dt = time.monotonic() - self._last
            if dt < self.min_interval:
                time.sleep(self.min_interval - dt)
            self._last = time.monotonic()
        try:
            return self.http.request(method, url, **kwargs)
        except httpx.HTTPError as e:
            raise LmsError(f"{urlparse(url).hostname} is unreachable: {type(e).__name__}") from e

    def _json(self, method: str, url: str, **kwargs: Any) -> Any:
        r = self._send(method, url, headers={"Accept": "application/json"}, **kwargs)
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            raise LmsError(f"{urlparse(url).hostname}{urlparse(url).path} answered HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise LmsError(f"{urlparse(url).hostname} answered with broken JSON") from e

    def _gql(self, url: str, query: str, variables: dict[str, Any], field: str) -> Any:
        d = self._json("POST", url, json={"query": query, "variables": variables})
        data = d.get("data") if isinstance(d, dict) else None
        if not isinstance(data, dict) or not isinstance(data.get(field), dict):
            errors = d.get("errors") if isinstance(d, dict) else None
            why = "; ".join(str(e.get("message")) for e in _list(errors)) or "no data"
            raise LmsError(f"www.hse.ru refused the {field} query: {why}")
        return data[field]

    def _page(self, url: str) -> tuple[str, str]:
        """An HSE HTML page, following at most three redirects inside *.hse.ru; returns (final url, text)."""
        for _ in range(4):
            r = self._send("GET", _check_url(url), headers={"Accept": "text/html"})
            if r.is_redirect and r.headers.get("location"):
                url = urljoin(url, r.headers["location"])
                continue
            if r.status_code == 404:
                raise LmsError(f"no such page: {url}")
            if r.status_code != 200:
                raise LmsError(f"{url} answered HTTP {r.status_code}")
            return url, r.text
        raise LmsError(f"too many redirects from {url}")

    # -------------------------------------------------------------- finding

    def programs(
        self, query: str, *, level: Literal["bachelor", "master"] | None = None, limit: int = 20
    ) -> list[RuzProgram]:
        """Degree programmes whose name matches ``query``, every campus; ``url`` goes to `program`."""
        if not query.strip():
            raise ValueError("query is empty")
        if level is not None and level not in _LEVELS:
            raise ValueError("level is 'bachelor' or 'master'")
        found = self._gql(
            _GQL,
            _PROGRAMS_QUERY,
            {
                "page": 1,
                "pageSize": max(1, min(limit, 100)),
                "type": _LEVELS[level] if level else None,
                "q": query.strip(),
                "lang": self.lang,
            },
            "educationPrograms",
        )
        out: list[RuzProgram] = []
        for p in _list(found.get("results")):
            pid, url = _int(p.get("id")), _s(p.get("url"))
            if pid and url and all(o.url != url or o.form != _s(p.get("learningFormLabel")) for o in out):
                out.append(
                    RuzProgram(
                        id=pid,
                        title=_s(p.get("title")) or "",
                        level=_s(p.get("type")),
                        campus=_s(p.get("campusLabel")),
                        form=_s(p.get("learningFormLabel")),
                        url=url,
                    )
                )
        return out[:limit]

    def program(self, url: str) -> RuzProgramTimetable:
        """Study groups of a programme by year of study, with the campus class times and study modules.

        Args:
            url: the programme site (``https://www.hse.ru/ba/ami/``) or its ``/timetable`` page.
        """
        base = url.strip().split("?")[0].split("#")[0].rstrip("/")
        if not base.startswith("http"):
            base = f"https://{RUZ_HOST}/{base.lstrip('/')}"
        page_url = base if base.endswith("/timetable") else f"{base}/timetable"
        page_url, text = self._page(page_url)
        courses = []
        for m in re.finditer(r"<option value=\"[^\"]*\" data-groups='(.*?)'\s*>([^<]*)</option>", text, re.S):
            try:
                raw = json.loads(html.unescape(m.group(1)))
            except ValueError:
                continue
            groups = [
                RuzRef(id=int(g[1]), name=str(g[0]).strip())
                for g in raw
                if isinstance(g, list) and len(g) == 2 and str(g[1]).isdigit()
            ]
            courses.append(RuzCourse(course=_s(m.group(2)) or "", groups=groups))
        if not courses:
            raise LmsError(f"no timetable with study groups on {page_url}")
        title_m = re.search(r"<title>(.*?)</title>", text, re.S)
        title = html.unescape(title_m.group(1)) if title_m else ""
        quoted = re.search(r"«(.+?)»", title)
        unit_m = re.search(r'data-unit="(\d+)"', text)
        unit = _int(unit_m.group(1)) if unit_m else None
        tt = RuzProgramTimetable(
            title=quoted.group(1) if quoted else _s(title) or "",
            url=page_url,
            unit=unit,
            courses=courses,
        )
        if unit:
            settings = self.settings(unit)
            tt.campus = _s(settings.get("campus"))
            tt.pairs = [
                RuzPair(number=i, begin=str(t[0]), end=str(t[1]))
                for i, t in enumerate(settings.get("timetableTimings") or [], 1)
                if isinstance(t, list) and len(t) == 2
            ]
            mods = [
                RuzModule(name=name, start=start, end=end)
                for x in _list(settings.get("modules"))
                if (name := _s(x.get("Name")))
                and (start := _day(x.get("StartDate")))
                and (end := _day(x.get("EndDate")))
            ]
            tt.modules = sorted(mods, key=lambda x: x.start)
        return tt

    def settings(self, unit: int) -> dict[str, Any]:
        """Raw timetable settings of an org unit: ``campus``, ``timetableTimings``, ``modules`` (cached)."""
        if unit not in self._settings:
            d = self._json("GET", f"{RUZ_API}/settings/{int(unit)}")
            if not isinstance(d, dict):
                raise LmsError(f"unexpected timetable settings for unit {unit}")
            self._settings[unit] = d
        return self._settings[unit]

    def teachers(self, query: str, *, limit: int = 10) -> list[RuzTeacher]:
        """HSE staff whose name matches ``query`` (at least 3 letters), with their positions."""
        if len(query.strip()) < 3:
            raise ValueError("type at least 3 letters of the name")
        found = self._gql(
            _GQL_PERSONS,
            _PERSONS_QUERY,
            {"search": query.strip(), "language": self.lang, "limit": max(1, min(limit, 100)), "offset": 0},
            "orgPersons",
        )
        out = []
        for p in _list(found.get("persons")):
            pid, name = _int(p.get("id")), _s(p.get("title"))
            if not (pid and name):
                continue
            positions = []
            for pos in _list(p.get("positions")):
                titles = pos.get("title")
                what = ", ".join(t for t in (_s(x) for x in titles) if t) if isinstance(titles, list) else _s(titles)
                where = ", ".join(u for u in (_s(x.get("title")) for x in _list(pos.get("units"))) if u)
                line = ", ".join(x for x in (what, where) if x)
                if line:
                    positions.append(line)
            out.append(
                RuzTeacher(
                    person_id=pid,
                    name=name,
                    url=_s(p.get("url")) or f"{_PERSON_PAGE}{pid}",
                    positions=positions,
                )
            )
        return out[:limit]

    def lecturer_ids(self, person_id: int) -> list[int]:
        """Lecturer ids of a staff member (from www.hse.ru/org/persons/<id>), for `schedule` with kind='lecturer'."""
        _, text = self._page(f"{_PERSON_PAGE}{int(person_id)}")
        m = re.search(r'data-oids="\[([\d,\s]*)\]"', text)
        ids = [int(x) for x in re.findall(r"\d+", m.group(1))] if m else []
        if not ids:
            raise LmsError(f"staff member {int(person_id)} has no timetable on www.hse.ru")
        return ids

    def lecturer_pages(self, lecturer_ids: list[int]) -> dict[int, str]:
        """Staff page of each lecturer id from a lesson, where the site knows one."""
        if not lecturer_ids:
            return {}
        params = [("oid", str(int(i))) for i in dict.fromkeys(lecturer_ids)] + [("locale", self.lang)]
        d = self._json("GET", f"{RUZ_API}/lecturer", params=params)
        if not isinstance(d, dict):
            return {}
        return {
            int(k): url for k, v in d.items() if str(k).isdigit() and isinstance(v, dict) and (url := _s(v.get("url")))
        }

    # -------------------------------------------------------------- lessons

    def schedule(self, kind: Kind, id: int, start: date | None = None, days: int = 7) -> list[RuzLesson]:
        """Lessons of a study group or a teacher from ``start`` (today by default) for ``days`` days.

        Args:
            kind: ``group`` (id from `program`), ``lecturer`` (id from a lesson or `lecturer_ids`) or ``person``
                (staff page id from `teachers`; all lecturer ids of that person are merged).
            id: the id for that kind.
            start: first day.
            days: how many days, 1 to 366; longer periods are fetched in 180-day pieces.

        An unknown id gives an empty list, like a period without classes: the site does not tell them apart.
        """
        if not 1 <= days <= _MAX_DAYS:
            raise ValueError(f"days is from 1 to {_MAX_DAYS}")
        if kind == "person":
            found: dict[int, RuzLesson] = {}
            for oid in self.lecturer_ids(id):
                for x in self.schedule("lecturer", oid, start, days):
                    found.setdefault(x.id, x)
            return sorted(found.values(), key=lambda x: (x.day, x.begin, x.discipline))
        if kind not in _KINDS:
            raise ValueError("kind is 'group', 'lecturer' or 'person'")
        key, receiver = _KINDS[kind]
        lessons: dict[int, RuzLesson] = {}
        for a, b in _windows(start or date.today(), days):  # noqa: DTZ011 - the user's local day
            params: dict[str, Any] = {
                "fromdate": f"{a:%Y.%m.%d}",
                "todate": f"{b:%Y.%m.%d}",
                key: int(id),
                "receiverType": receiver,
            }
            if self.lang == "en":
                params["language"] = 2
            d = self._json("GET", f"{RUZ_API}/lessons", params=params)
            if isinstance(d, list):
                d = {"Lessons": d}
            if not isinstance(d, dict):
                raise LmsError("unexpected answer from the timetable")
            status: dict[str, Any] = d["StatusCode"] if isinstance(d.get("StatusCode"), dict) else {}
            code = _int(status.get("Code")) or 0
            if code in _NO_DATA:
                continue
            if code:
                raise LmsError(f"the timetable refused: {_s(status.get('Description')) or code}")
            for raw in _list(d.get("Lessons")):
                one = _lesson(raw)
                if one:
                    lessons.setdefault(one.id, one)
        return sorted(lessons.values(), key=lambda x: (x.day, x.begin, x.discipline))
