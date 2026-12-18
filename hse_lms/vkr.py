"""Public catalog of HSE graduation theses (VKR), www.hse.ru/edu/vkr/: search, abstracts, full texts.

No login: the catalog is open to everyone. The page is a Vue app over a JSON API at ``/n/vkr/api``:

* ``GET /n/vkr/api/?title&author&supervisor&faculty&program&year&level&rating&text_available&language&page``:
  10 works per page, ``{success, total, totalPages, currentPage, data}``; nothing found is
  ``{success: false, error: {code: 404}}``. ``rating=N`` means "N and above".
* ``GET /n/vkr/api/<id>``: one work with the abstract and, when the author allowed it, ``file.url`` (a public
  download on lms.hse.ru). An unknown id is an HTML 404.
* ``GET /n/vkr/api/filter``: campuses with faculties, programmes, years, grades.
* ``GET /n/vkr/api/{titles,students,supervisors}?q=``: suggestions, a flat list of strings (at most 100).

The header ``x-portal-language: en`` returns the English title and abstract where ``hasEnVersion`` is true.
Nothing here changes anything; the client still waits between requests to be polite to the public server.
"""

from __future__ import annotations

import re
import threading
import time
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Literal
from urllib.parse import unquote, urlparse

import httpx

from .__version__ import __version__
from .client import _safe_name
from .errors import LmsError, UnsafeRedirectError
from .models import VkrCampus, VkrFilters, VkrOption, VkrPage, VkrPerson, VkrWork

__all__ = ["VKR_API", "Vkr"]

VKR_HOST = "www.hse.ru"
VKR_API = f"https://{VKR_HOST}/n/vkr/api"
VKR_PAGE = f"https://{VKR_HOST}/edu/vkr/"
_FILE_HOSTS = {"lms.hse.ru", "www.hse.ru", "hse.ru"}
_KINDS = {"title": "titles", "student": "students", "supervisor": "supervisors"}
_MAX_FILE = 200 * 1024 * 1024

Lang = Literal["ru", "en"]


def _s(v: Any) -> str | None:
    return None if v is None or str(v).strip() in ("", "-") else " ".join(str(v).split())


def _int(v: Any) -> int | None:
    try:
        return int(v) if v is not None and str(v).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _when(v: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v)) if v else None
    except ValueError:
        return None


def _dict(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def _work(d: dict[str, Any]) -> VkrWork:
    org = _dict(d.get("orgUnit"))
    prog = _dict(d.get("learnProgram"))
    file = _dict(d.get("file"))
    people = [
        VkrPerson(name=name, url=_s(p.get("url")))
        for p in d.get("supervisors") or []
        if isinstance(p, dict) and (name := _s(p.get("name")))
    ]
    abstract = d.get("abstract")
    return VkrWork(
        id=int(d["id"]),
        title=_s(d.get("title")) or "",
        student=_s(d.get("student")),
        supervisors=people,
        year=_int(d.get("year")),
        level=_s(d.get("level")),
        rating=_int(d.get("rating")),
        faculty=_s(org.get("title")),
        faculty_url=_s(org.get("url")),
        program=_s(prog.get("title")),
        program_url=_s(prog.get("url")),
        has_en_version=bool(d.get("hasEnVersion")),
        abstract=str(abstract).replace("\r\n", "\n").strip() or None if abstract else None,
        file_url=_s(file.get("url")),
        file_date=_when(file.get("date")),
        url=f"{VKR_PAGE}{int(d['id'])}",
    )


def _pick(options: list[VkrOption], wanted: str, what: str) -> str:
    """The option value for a name: exact title (case-insensitive) first, then a unique substring."""
    key = wanted.strip().casefold()
    exact = [o for o in options if o.title.casefold() == key]
    found = exact or [o for o in options if key in o.title.casefold()]
    if len(found) == 1:
        return found[0].value
    if not found:
        raise ValueError(f"no {what} matches {wanted!r}; see vkr filters")
    names = "; ".join(o.title for o in found[:10])
    raise ValueError(f"{len(found)} {what}s match {wanted!r}: {names}{' ...' if len(found) > 10 else ''}")


class Vkr:
    """Client for the public catalog of graduation theses on www.hse.ru/edu/vkr/. Needs no account.

    Args:
        lang: ``ru`` or ``en`` (English titles and abstracts where the work has them).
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
        self._filters: VkrFilters | None = None
        self._last = 0.0
        self._lock = threading.Lock()

    def __repr__(self) -> str:
        return f"Vkr(lang={self.lang!r})"

    def __enter__(self) -> Vkr:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        self.http.close()

    # ------------------------------------------------------------ transport

    def _get(self, path: str, params: dict[str, Any] | None = None, *, lang: Lang | None = None) -> httpx.Response:
        with self._lock:
            dt = time.monotonic() - self._last
            if dt < self.min_interval:
                time.sleep(self.min_interval - dt)
            self._last = time.monotonic()
        headers = {"Accept": "application/json", "x-portal-language": lang or self.lang}
        try:
            return self.http.get(f"{VKR_API}{path}", params=params, headers=headers)
        except httpx.HTTPError as e:
            raise LmsError(f"www.hse.ru/edu/vkr is unreachable: {type(e).__name__}") from e

    @staticmethod
    def _json(r: httpx.Response) -> Any:
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            raise LmsError(f"www.hse.ru/edu/vkr answered HTTP {r.status_code}")
        try:
            return r.json()
        except ValueError as e:
            raise LmsError("www.hse.ru/edu/vkr answered with broken JSON") from e

    # -------------------------------------------------------------- reading

    def filters(self) -> VkrFilters:
        """Campuses with their faculties, programmes, defence years and grade thresholds (cached)."""
        if self._filters is None:
            d = self._json(self._get("/filter"))
            if not isinstance(d, dict):
                raise LmsError("unexpected answer from /n/vkr/api/filter")

            def data(key: str) -> list[Any]:
                block = d.get(key)
                return block.get("data") or [] if isinstance(block, dict) else []

            campuses = [
                VkrCampus(
                    id=str(c.get("id")),
                    title=_s(c.get("title")) or "",
                    faculties=[
                        VkrOption(value=str(f.get("id")), title=_s(f.get("title")) or "")
                        for f in c.get("faculties") or []
                        if isinstance(f, dict)
                    ],
                )
                for c in data("faculties")
                if isinstance(c, dict)
            ]
            self._filters = VkrFilters(
                campuses=campuses,
                programs=[
                    VkrOption(value=str(p.get("value")), title=_s(p.get("title")) or "")
                    for p in data("programs")
                    if isinstance(p, dict)
                ],
                years=[y for y in (_int(v) for v in data("years")) if y],
                ratings=[
                    VkrOption(value=str(o.get("value")), title=_s(o.get("title")) or "")
                    for o in data("ratings")
                    if isinstance(o, dict)
                ],
            )
        return self._filters

    def _faculty(self, faculty: str | int) -> str:
        text = str(faculty).strip()
        if text.isdigit():
            return text
        units = [
            option for c in self.filters().campuses for option in [VkrOption(value=c.id, title=c.title), *c.faculties]
        ]
        return _pick(units, text, "faculty")

    def _program(self, program: str) -> str:
        text = program.strip()
        if re.fullmatch(r"p\d+(;p\d+)*", text):
            return text
        return _pick(self.filters().programs, text, "programme")

    def search(
        self,
        *,
        title: str | None = None,
        student: str | None = None,
        supervisor: str | None = None,
        faculty: str | int | None = None,
        program: str | None = None,
        year: int | None = None,
        level: Literal["bachelor", "master"] | None = None,
        min_rating: int | None = None,
        full_text: bool | None = None,
        language: Literal["ru", "en"] | None = None,
        page: int = 1,
    ) -> VkrPage:
        """Search the catalog; every filter narrows the result (AND). 10 works per page, newest first.

        Args:
            title: words of the title.
            student: the author's name, any part of it.
            supervisor: the supervisor's name, any part of it.
            faculty: a campus or faculty id from `filters`, or its name (exact or a unique part of it).
            program: a programme value from `filters` (``p<id>``), or its name.
            year: year of the defence.
            level: ``bachelor`` or ``master``.
            min_rating: grade from 7 to 10 and above.
            full_text: only works whose full text is (True) or is not (False) published.
            language: language the work is written in.
            page: 1-based page number.
        """
        if page < 1:
            raise ValueError("page starts at 1")
        if min_rating is not None and not 7 <= min_rating <= 10:
            raise ValueError("min_rating is 7, 8, 9 or 10")
        params: dict[str, Any] = {
            "title": _s(title),
            "author": _s(student),
            "supervisor": _s(supervisor),
            "faculty": self._faculty(faculty) if faculty not in (None, "") else None,
            "program": self._program(program) if program else None,
            "year": year,
            "level": {"bachelor": 1, "master": 2}[level] if level else None,
            "rating": min_rating,
            "text_available": None if full_text is None else ("yes" if full_text else "no"),
            "language": language,
            "page": page if page > 1 else None,
        }
        d = self._json(self._get("/", {k: v for k, v in params.items() if v is not None}))
        if not isinstance(d, dict):
            raise LmsError("unexpected answer from /n/vkr/api/")
        if not d.get("success"):
            err = _dict(d.get("error"))
            if err.get("code") == 404:
                return VkrPage(total=0, page=page, pages=0)
            why = _s(err.get("message")) or repr(d)
            raise LmsError(f"www.hse.ru/edu/vkr refused the search: {why}")
        works = [_work(w) for w in d.get("data") or [] if isinstance(w, dict) and w.get("id")]
        return VkrPage(
            total=_int(d.get("total")) or 0,
            page=_int(d.get("currentPage")) or page,
            pages=_int(d.get("totalPages")) or 0,
            works=works,
        )

    def work(self, work_id: int, *, lang: Lang | None = None) -> VkrWork:
        """One work with its abstract and, when published, the link to the full text."""
        r = self._get(f"/{int(work_id)}", lang=lang)
        if r.status_code == 404:
            raise LmsError(f"no graduation thesis with id {int(work_id)}")
        d = self._json(r)
        if not isinstance(d, dict) or not d.get("id"):
            raise LmsError(f"unexpected answer for thesis {int(work_id)}")
        return _work(d)

    def suggest(self, kind: Literal["title", "student", "supervisor"], query: str) -> list[str]:
        """Names or titles the site suggests while typing (at most 100), to get the exact spelling."""
        if kind not in _KINDS:
            raise ValueError(f"kind is one of {', '.join(_KINDS)}")
        if not query.strip():
            return []
        d = self._json(self._get(f"/{_KINDS[kind]}", {"q": query.strip()}))
        return [s for s in (_s(x) for x in d) if s] if isinstance(d, list) else []

    def download(self, work_id: int, dest_dir: Path | str = ".") -> Path:
        """Save the full text of a work (when the author published it) into ``dest_dir``.

        Raises:
            LmsError: the work has no published full text, or the download failed.
        """
        w = self.work(work_id)
        if not w.file_url:
            raise LmsError(f"the full text of thesis {w.id} is not published")
        url = w.file_url
        host = urlparse(url).hostname or ""
        if urlparse(url).scheme != "https" or host not in _FILE_HOSTS:
            raise UnsafeRedirectError(f"full text link points to an unexpected host {host!r}")
        dest = Path(dest_dir).expanduser()
        try:
            with self.http.stream("GET", url) as r:
                if r.status_code != 200 or "text/html" in r.headers.get("content-type", ""):
                    raise LmsError(f"full text of thesis {w.id}: HTTP {r.status_code}")
                cd = r.headers.get("content-disposition", "")
                m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
                name = _safe_name(unquote(m.group(1))) if m else f"vkr-{w.id}"
                dest.mkdir(parents=True, exist_ok=True)
                path = dest / name
                size = 0
                with path.open("wb") as out:
                    for chunk in r.iter_bytes():
                        size += len(chunk)
                        if size > _MAX_FILE:
                            out.close()
                            path.unlink()
                            raise LmsError(f"full text of thesis {w.id} is larger than {_MAX_FILE >> 20} MB")
                        out.write(chunk)
        except httpx.HTTPError as e:
            raise LmsError(f"full text of thesis {w.id}: {type(e).__name__}") from e
        return path
