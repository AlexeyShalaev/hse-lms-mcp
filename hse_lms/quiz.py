"""Taking a Moodle quiz on edu.hse.ru: read an attempt in progress, save answers, flag, finish.

Moodle has no web service for this under a browser session, so the client posts the same forms as the page.
Every write names one question in ``slots`` and sends only its fields: the other answers are not touched.

Writing needs ``allow_attempts=True``. Starting and finishing cannot be undone, so without ``confirm=True`` they
only report what would happen. Answers to a graded quiz must be the student's own: the course rules and the
teacher decide whether a tool may be used there.
"""

from __future__ import annotations

import functools
import html as html_lib
import re
from collections.abc import Callable, Iterable
from typing import Any, Concatenate, ParamSpec, TypeVar
from urllib.parse import parse_qs, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup, Tag

from . import parsing
from .client import _REDIRECT, BASE_URL, FileInput, Lms, _is_login_path, _load_files, _SubmissionForm
from .errors import LmsError, SessionExpiredError, SubmissionError, WriteNotAllowedError
from .models import (
    QuizAnswerResult,
    QuizAttemptPage,
    QuizAttemptStatus,
    QuizChoice,
    QuizField,
    QuizFinishResult,
    QuizInfo,
    QuizSlot,
    QuizStartResult,
    QuizTask,
)
from .parsing import attr, classes, html_to_text, soup

__all__ = ["Answer", "Quiz"]

# An option value; several option values (all, in order, when ``ordered``); ``{field key: value}`` for gaps.
Answer = str | int | list[str] | list[int] | dict[str, str]

_CHOICE = frozenset({"multichoice", "truefalse", "calculatedmulti"})
_PROCESS = "/mod/quiz/processattempt.php"
_SEQUENCE = ":sequencecheck"
_ITEM = "ordering_item_"

_P = ParamSpec("_P")
_R = TypeVar("_R")


def _live(fn: Callable[Concatenate[Quiz, _P], _R]) -> Callable[Concatenate[Quiz, _P], _R]:
    """Run with a live LMS session; on expiry log in again once and retry."""

    @functools.wraps(fn)
    def wrapper(self: Quiz, *args: _P.args, **kwargs: _P.kwargs) -> _R:
        with self.lms._lock:
            if self.lms.sesskey is None:
                self.lms.login()
            try:
                return fn(self, *args, **kwargs)
            except SessionExpiredError:
                self.lms.sesskey = None
                self.lms.login()
                return fn(self, *args, **kwargs)

    return wrapper


# ---------------------------------------------------------------- parsing


def _seconds_left(html: str) -> int | None:
    m = re.search(r"M\.mod_quiz\.timer\.init\(\s*Y\s*,\s*(\d+)", html)
    return int(m.group(1)) if m else None


def _label(body: Tag, control: Tag) -> str:
    ref = attr(control, "aria-labelledby").split()
    label = body.find(id=ref[-1]) if ref else None
    label = label or body.find("label", attrs={"for": attr(control, "id")})
    if not isinstance(label, Tag):
        return ""
    return html_to_text(label) or " ".join(f"[{i.name}]" for i in parsing._images(label, BASE_URL))


def _shown(select: Tag) -> list[QuizChoice]:
    return [
        QuizChoice(value=attr(o, "value"), text=parsing._line(o), selected=o.has_attr("selected"))
        for o in select.select("option")
    ]


def _fields(que: Tag) -> dict[str, str]:
    """What a browser would send for this question, without the flag (it has its own request)."""
    out: dict[str, str] = {}
    for el in que.select("input[name], select[name], textarea[name]"):
        name, kind = attr(el, "name"), attr(el, "type")
        if name.endswith(":flagged") or kind in ("submit", "button", "file"):
            continue
        if el.name == "select":
            options = el.select("option")
            chosen = next((o for o in options if o.has_attr("selected")), options[0] if options else None)
            out[name] = attr(chosen, "value") if chosen is not None else ""
        elif el.name == "textarea":
            out[name] = el.get_text()
        elif kind not in ("radio", "checkbox") or el.has_attr("checked"):
            out[name] = attr(el, "value")
    return out


def _task(que: Tag) -> QuizTask:
    kinds = classes(que)  # que <type> <behaviour> <state>
    prefix, slot = _prefix(que)
    kind = kinds[1] if len(kinds) > 1 else ""
    body = que.select_one(".formulation") or que
    task = QuizTask(
        slot=slot,
        number=parsing.text(que.select_one(".info .qno")),
        type=kind,
        state=kinds[3] if len(kinds) > 3 else "",
        mark=parsing.text(que.select_one(".info .grade")) or None,
        flagged=que.select_one('.questionflag input[type="checkbox"][checked]') is not None,
        images=parsing._images(body, BASE_URL),
    )
    essay = body.select_one("textarea[name$=_answer]")
    if essay is not None:
        task.response = html_to_text(essay.get_text()) or None
    if kind in _CHOICE:
        boxes = body.select('input[type="checkbox"], input[type="radio"]')
        task.multiple = any(attr(b, "type") == "checkbox" for b in boxes)
        for b in boxes:
            value = attr(b, "name").rsplit("_choice", 1)[-1] if task.multiple else attr(b, "value")
            if value != "-1":
                task.options.append(QuizChoice(value=value, text=_label(body, b), selected=b.has_attr("checked")))
    elif kind == "ordering":
        task.ordered = True
        for li in body.select(f'li[id^="{_ITEM}"]'):
            shown = li.select_one("[data-itemcontent]") or li
            task.options.append(QuizChoice(value=attr(li, "id").removeprefix(_ITEM), text=html_to_text(shown)))
    else:
        _read_gaps(body, prefix, task)
    task.accepts_files = body.select_one('input[name$="_attachments"]') is not None
    question = body.select_one(".qtext")
    if question is None:
        question = body
    for junk in question.select("textarea, .ablock, legend"):  # ordering keeps its items inside .qtext
        junk.decompose()
    task.text = html_to_text(question)
    task.supported = bool(task.options or task.fields or essay is not None or task.accepts_files)
    return task


def _read_gaps(body: Tag, prefix: str, task: QuizTask) -> None:
    """Text fields, drop-downs and radio groups inside the text; ``[key]`` is left in their place."""
    groups: dict[str, QuizField] = {}
    for el in body.select('input[type="text"], input[type="radio"], select'):
        key = attr(el, "name").removeprefix(prefix)
        if attr(el, "type") == "radio":
            if attr(el, "value") == "-1":
                continue
            if key not in groups:
                groups[key] = QuizField(key=key, label=f"[{key}]")
                el.insert_before(f"[{key}]")
            choice = QuizChoice(value=attr(el, "value"), text=_label(body, el), selected=el.has_attr("checked"))
            groups[key].choices.append(choice)
            if choice.selected:
                groups[key].value = choice.value
            continue
        row = el.find_parent("tr")
        item = row.select_one("td.text") if row is not None else None
        field = QuizField(key=key, label=html_to_text(item) if item is not None else f"[{key}]")
        if el.name == "select":
            field.choices = _shown(el)
            field.value = next((c.value for c in field.choices if c.selected), "")
        else:
            field.value = attr(el, "value")
        groups[key] = field
        el.replace_with(f"[{key}]")
    task.fields = list(groups.values())


def _prefix(que: Tag) -> tuple[str, int]:
    """``q<usage>:<slot>_`` and the slot, from the id ``question-<usage>-<slot>``."""
    m = re.fullmatch(r"question-(\d+)-(\d+)", attr(que, "id"))
    if m is None:
        raise LmsError("unexpected question markup: no question-<usage>-<slot> id")
    return f"q{m.group(1)}:{m.group(2)}_", int(m.group(2))


def _pages(page: BeautifulSoup) -> dict[int, int]:
    """Slot to page number, from the quiz navigation."""
    out = {}
    for b in page.select('[id^="quiznavbutton"][data-quiz-page]'):
        slot, number = attr(b, "id").removeprefix("quiznavbutton"), attr(b, "data-quiz-page")
        if slot.isdigit() and number.isdigit():
            out[int(slot)] = int(number)
    return out


def _error(html: str) -> str:
    page = soup(html)
    found = page.select_one(".errormessage") or page.select_one(".errorbox")
    shown = parsing._line(soup(parsing._line(found)))  # the reason itself may be escaped HTML
    return shown or "; ".join(parsing.form_errors(html)) or "no explanation on the page"


# ---------------------------------------------------------------- client


class Quiz:
    """Attempts at a quiz. Shares the session of `Lms`.

    ``cmid`` is the quiz's course module id; ``attempt_id`` comes from `start` or from ``attempt=`` in the
    address of the attempt page.

    Args:
        lms: an existing client; by default a new one is created from ``lms_kwargs``.
        allow_attempts: ``True`` enables everything that changes an attempt.
    """

    def __init__(self, lms: Lms | None = None, *, allow_attempts: bool = False, **lms_kwargs: Any) -> None:
        self.lms = lms or Lms(**lms_kwargs)
        self.allow_attempts = allow_attempts

    def __repr__(self) -> str:
        return f"Quiz(allow_attempts={self.allow_attempts})"

    # ------------------------------------------------------------ transport

    def _writable(self) -> None:
        if not self.allow_attempts:
            raise WriteNotAllowedError("create Quiz(allow_attempts=True) to change a quiz attempt")

    @staticmethod
    def _location(r: httpx.Response) -> str:
        where = urljoin(BASE_URL, str(r.headers.get("location", "")))
        if _is_login_path(urlparse(where).path):
            raise SessionExpiredError("LMS redirected to the login page")
        return where

    def _open(self, script: str, cmid: int, attempt_id: int, **params: int) -> str:
        """HTML of attempt.php or summary.php. A finished attempt redirects to its review."""
        query = "".join(f"&{k}={v}" for k, v in params.items())
        r = self.lms._request("GET", f"{BASE_URL}/mod/quiz/{script}.php?attempt={attempt_id}&cmid={cmid}{query}")
        if r.status_code in _REDIRECT:
            # A sequential quiz answers a wrong page with startattempt.php. Never follow it: it may start an attempt.
            if self._location(r).startswith(f"{BASE_URL}/mod/quiz/startattempt.php") and not params:
                return self._open(script, cmid, attempt_id, page=self._current_page(cmid, attempt_id))
            raise LmsError(f"attempt {attempt_id} is not in progress (finished or out of time)")
        if r.status_code != 200:
            raise LmsError(f"attempt {attempt_id}: {_error(r.text)}")
        return r.text

    def _current_page(self, cmid: int, attempt_id: int) -> int:
        """Where the "Return to attempt" button of the summary leads."""
        field = soup(self._open("summary", cmid, attempt_id)).select_one(
            'form[action*="/mod/quiz/attempt.php"] input[name="page"]'
        )
        if field is None or not attr(field, "value").isdigit():
            raise LmsError(f"attempt {attempt_id}: the LMS does not tell the current page")
        return int(attr(field, "value"))

    def _post(self, path: str, data: dict[str, str]) -> httpx.Response:
        return self.lms._request("POST", BASE_URL + path, data={**data, "sesskey": self.lms.sesskey or ""})

    # -------------------------------------------------------------- reading

    @_live
    def info(self, cmid: int) -> QuizInfo:
        """Dates, limits and attempts of a quiz. Starts nothing."""
        cmid = int(cmid)
        html = self.lms.get(f"/mod/quiz/view.php?id={cmid}").text
        common = parsing.common(html, BASE_URL)
        return QuizInfo(
            cmid=cmid,
            title=common.title,
            dates=common.dates,
            description=common.description,
            rules=parsing.quiz_info(html),
            can_attempt=soup(html).select_one('form[action*="/mod/quiz/startattempt.php"]') is not None,
            attempts=parsing.quiz_attempts(html),
        )

    @_live
    def status(self, cmid: int, attempt_id: int) -> QuizAttemptStatus:
        """Which questions of an attempt in progress are answered, and the time left."""
        return self._status(int(cmid), int(attempt_id))

    def _status(self, cmid: int, attempt_id: int) -> QuizAttemptStatus:
        html = self._open("summary", cmid, attempt_id)
        slots = []
        for tr in soup(html).select("table.quizsummaryofattempt tr"):
            m = re.search(r"\bquizsummary(\d+)\b", attr(tr, "class"))
            if m is None:
                continue
            state = next((c for c in classes(tr) if not c.startswith("quizsummary")), "")
            cells = tr.select("td")
            slots.append(
                QuizSlot(
                    slot=int(m.group(1)),
                    number=parsing.text(cells[0]) if cells else "",
                    state=state,
                    state_text=parsing.text(cells[1]) if len(cells) > 1 else "",
                    flagged=tr.select_one("img.questionflag, .questionflag") is not None,
                )
            )
        return QuizAttemptStatus(
            cmid=cmid,
            attempt_id=attempt_id,
            seconds_left=_seconds_left(html),
            answered=sum(s.state == "answersaved" for s in slots),
            total=len(slots),
            slots=slots,
        )

    @_live
    def questions(self, cmid: int, attempt_id: int, page: int | None = None) -> QuizAttemptPage:
        """Questions of one page of an attempt in progress, with the answers saved so far.

        Args:
            cmid: the quiz's course module id.
            attempt_id: the attempt.
            page: from 0. By default the first page, or the current one in a sequential quiz, where any other
                page is refused: opening it would close the current one for good (see `next_page`).
        """
        return self._read(self._page(int(cmid), int(attempt_id), page)[0], int(cmid), int(attempt_id))

    def _page(self, cmid: int, attempt_id: int, page: int | None) -> tuple[str, BeautifulSoup]:
        html = self._open("attempt", cmid, attempt_id)
        parsed = soup(html)
        current = self._current(parsed)
        if page is None or page == current:
            return html, parsed
        if page not in _pages(parsed).values():
            raise ValueError(f"no page {page} in this attempt")
        if self._sequential(parsed):
            raise LmsError(f"a sequential quiz: only the current page {current} can be opened, use next_page")
        html = self._open("attempt", cmid, attempt_id, page=page)
        return html, soup(html)

    @staticmethod
    def _current(page: BeautifulSoup) -> int:
        field = page.select_one('#responseform input[name="thispage"]')
        if field is None:
            raise LmsError("no question form on the attempt page")
        return int(attr(field, "value") or 0)

    @staticmethod
    def _sequential(page: BeautifulSoup) -> bool:
        return page.select_one('[id^="quiznavbutton"].sequential') is not None

    def _read(self, html: str, cmid: int, attempt_id: int) -> QuizAttemptPage:
        page = soup(html)
        return QuizAttemptPage(
            cmid=cmid,
            attempt_id=attempt_id,
            page=self._current(page),
            pages=max(_pages(page).values(), default=0) + 1,
            sequential=self._sequential(page),
            seconds_left=_seconds_left(html),
            questions=[self._described(q, html) for q in page.select("#responseform div.que")],
        )

    @staticmethod
    def _described(que: Tag, html: str) -> QuizTask:
        """The question with the names of its attached files, which only the page's script knows."""
        draft = que.select_one('input[name$="_attachments"]')
        task = _task(que)
        if draft is not None:
            opts = parsing.filemanager_for(html, attr(draft, "value")) or {}
            task.files = [str(f.get("filename")) for f in opts.get("list") or []]
        return task

    # -------------------------------------------------------------- writing

    @_live
    def start(self, cmid: int, *, password: str | None = None, confirm: bool = False) -> QuizStartResult:
        """Start an attempt, or open the one in progress. Uses up an attempt and starts the clock.

        Args:
            cmid: the quiz's course module id.
            password: the quiz password, if the teacher set one.
            confirm: without it nothing is sent and only the quiz rules are returned.
        """
        self._writable()
        cmid = int(cmid)
        info = self.info(cmid)
        if not info.can_attempt:
            raise LmsError(f"quiz {cmid} cannot be attempted now")
        if not confirm:
            return QuizStartResult(sent=False, info=info)
        r = self._post("/mod/quiz/startattempt.php", {"cmid": str(cmid)})
        if r.status_code == 200:  # a timed or password-protected quiz asks once more
            form = soup(r.text).select_one('form[action*="startattempt.php"]')
            if form is None:
                raise SubmissionError(f"quiz {cmid} did not start: {_error(r.text)}")
            data = {attr(i, "name"): attr(i, "value") for i in form.select('input[type="hidden"][name]')}
            if form.select_one('input[name="quizpassword"]') is not None:
                if password is None:
                    raise ValueError("this quiz needs a password")
                data["quizpassword"] = password
            data["submitbutton"] = "Start attempt"
            r = self._post("/mod/quiz/startattempt.php", data)
        where = urlparse(self._location(r)) if r.status_code in _REDIRECT else None
        attempt = (parse_qs(where.query).get("attempt") or [""])[0] if where is not None else ""
        if where is None or not where.path.endswith("/attempt.php") or not attempt.isdigit():
            raise SubmissionError(f"quiz {cmid} did not start: {_error(r.text)}")
        return QuizStartResult(sent=True, info=info, attempt_id=int(attempt))

    @_live
    def set_answer(
        self, cmid: int, attempt_id: int, slot: int, answer: Answer, *, dry_run: bool = False
    ) -> QuizAnswerResult:
        """Save the answer to one question and read it back.

        Args:
            cmid: the quiz's course module id.
            attempt_id: the attempt.
            slot: `QuizTask.slot`.
            answer: by question type: an option value; a list of option values when ``multiple``; every option
                value in the new order when ``ordered``; ``{key: value}``
                for ``fields`` (keys left out keep their value); plain text for an essay.
            dry_run: check the answer and return the fields without sending them.

        Raises:
            ValueError: the answer does not fit the question.
            SubmissionError: Moodle refused it or kept something else.
        """
        return self._save(int(cmid), int(attempt_id), int(slot), answer, dry_run)

    @_live
    def clear_answer(self, cmid: int, attempt_id: int, slot: int, *, dry_run: bool = False) -> QuizAnswerResult:
        """Remove the answer to one question."""
        return self._save(int(cmid), int(attempt_id), int(slot), None, dry_run)

    @_live
    def attach_files(
        self, cmid: int, attempt_id: int, slot: int, files: Iterable[FileInput], *, replace: bool = False
    ) -> QuizAnswerResult:
        """Attach files to an essay and save it. The text saved so far stays.

        Args:
            cmid: the quiz's course module id.
            attempt_id: the attempt.
            slot: `QuizTask.slot` of a question with ``accepts_files``.
            files: paths, or ``(name, content)`` pairs.
            replace: remove the files attached before instead of refusing.
        """
        self._writable()
        cmid, attempt_id, slot = int(cmid), int(attempt_id), int(slot)
        items = _load_files(files)
        que, page, html = self._question(cmid, attempt_id, slot)
        prefix, fields = _prefix(que)[0], _fields(que)
        draft = fields.get(f"{prefix}attachments")
        opts = parsing.filemanager_for(html, draft) if draft else None
        if draft is None or opts is None:
            raise ValueError(f"slot {slot} does not take files")
        form = _SubmissionForm.from_options({"files_filemanager": draft}, opts)
        form.check(items)
        old = {str(f.get("filename")) for f in opts.get("list") or []}
        if old and not replace:
            raise SubmissionError(f"slot {slot} already has files: {', '.join(sorted(old))}; pass replace=True")
        if old:
            self.lms._clear_draft(form, old)
        for name, body in items:
            self.lms._upload(form, name, body)
        self._send(cmid, attempt_id, slot, page, fields)
        after, _, html = self._question(cmid, attempt_id, slot)
        saved = self._described(after, html)
        if set(saved.files) != {name for name, _ in items}:
            raise SubmissionError(f"slot {slot}: the LMS shows files {saved.files}, check them in the browser")
        return QuizAnswerResult(slot=slot, sent=True, fields=fields, question=saved)

    def _question(self, cmid: int, attempt_id: int, slot: int) -> tuple[Tag, int, str]:
        html, page = self._page(cmid, attempt_id, None)
        pages = _pages(page)
        if slot not in pages:
            raise ValueError(f"no question in slot {slot}, slots: {sorted(pages)}")
        if pages[slot] != self._current(page):
            html, page = self._page(cmid, attempt_id, pages[slot])
        for que in page.select("#responseform div.que"):
            if _prefix(que)[1] == slot:
                return que, pages[slot], html
        raise LmsError(f"slot {slot} is not on its page")

    def _save(self, cmid: int, attempt_id: int, slot: int, answer: Answer | None, dry_run: bool) -> QuizAnswerResult:
        self._writable()
        que, page, _ = self._question(cmid, attempt_id, slot)
        prefix, _ = _prefix(que)
        fields = _fields(que)
        if f"{prefix}{_SEQUENCE}" not in fields:  # Moodle would silently ignore the answer
            raise LmsError(f"slot {slot} does not accept answers")
        task = _task(soup(str(que)).select("div.que")[0])
        wanted = _answer_fields(task, prefix, fields, answer)
        for name in [n for n in wanted if wanted[n] is None]:
            fields.pop(name, None)
        fields.update({n: v for n, v in wanted.items() if v is not None})
        if dry_run:
            return QuizAnswerResult(slot=slot, sent=False, fields=fields, question=task)
        self._send(cmid, attempt_id, slot, page, fields)
        after, _, html = self._question(cmid, attempt_id, slot)
        kept, saved = _fields(after), self._described(after, html)
        if answer is None:
            ok = saved.state != "answersaved" and saved.response is None
        else:
            ok = all(
                kept.get(n) == v for n, v in wanted.items() if not (task.type == "essay" and n.endswith("_answer"))
            ) and (task.type != "essay" or saved.response is not None)
        if not ok:
            raise SubmissionError(f"slot {slot}: the LMS did not keep the answer, check it in the browser")
        return QuizAnswerResult(slot=slot, sent=True, fields=fields, question=saved)

    def _send(self, cmid: int, attempt_id: int, slot: int, page: int, fields: dict[str, str]) -> None:
        """Save one question and stay on its page."""
        data = {
            "attempt": str(attempt_id),
            "thispage": str(page),
            "nextpage": str(page),
            "timeup": "0",
            "mdlscrollto": "",
            "slots": str(slot),
            **fields,
        }
        self._accepted(self._post(f"{_PROCESS}?cmid={cmid}", data), "the answer")

    def _accepted(self, r: httpx.Response, what: str) -> None:
        if r.status_code not in _REDIRECT:
            raise SubmissionError(f"{what} was not accepted: {_error(r.text)}")
        path = urlparse(self._location(r)).path
        if not path.endswith(("/attempt.php", "/summary.php")):
            raise SubmissionError(f"{what} was not accepted: the attempt is closed (finished or out of time)")

    @_live
    def set_flag(self, cmid: int, attempt_id: int, slot: int, flagged: bool = True) -> None:
        """Flag a question to come back to it, or remove the flag."""
        self._writable()
        que, _, _ = self._question(int(cmid), int(attempt_id), int(slot))
        data = que.select_one("input.questionflagpostdata")
        if data is None:
            raise LmsError(f"slot {slot} cannot be flagged")
        query = {k: v[0] for k, v in parse_qs(attr(data, "value")).items()}
        r = self._post("/question/toggleflag.php", {**query, "newstate": str(int(flagged))})
        if r.status_code != 200 or r.text.strip() != "OK":
            raise SubmissionError(f"the flag was not saved (HTTP {r.status_code})")

    @_live
    def next_page(self, cmid: int, attempt_id: int, *, confirm: bool = False) -> QuizAttemptPage:
        """Go to the next page of a sequential quiz. The current page cannot be opened again.

        Without ``confirm`` the current page is returned and nothing moves.
        """
        self._writable()
        cmid, attempt_id = int(cmid), int(attempt_id)
        html = self._page(cmid, attempt_id, None)[0]
        here = self._read(html, cmid, attempt_id)
        if not here.sequential:
            raise LmsError("the pages of this quiz are free to open: use questions(page=...)")
        if here.page + 1 >= here.pages:
            raise LmsError("this is the last page")
        if not confirm:
            return here
        data = {
            "attempt": str(attempt_id),
            "thispage": str(here.page),
            "nextpage": str(here.page + 1),
            "next": "Next page",
            "timeup": "0",
            "mdlscrollto": "",
            "slots": "",
        }
        self._accepted(self._post(f"{_PROCESS}?cmid={cmid}", data), "the next page")
        # The redirect itself is what moves Moodle's current page.
        return self._read(self._open("attempt", cmid, attempt_id, page=here.page + 1), cmid, attempt_id)

    @_live
    def finish(self, cmid: int, attempt_id: int, *, confirm: bool = False) -> QuizFinishResult:
        """Submit all answers and finish the attempt. Cannot be undone.

        Without ``confirm`` nothing is sent: look at ``status`` for questions left without an answer.
        Afterwards `Lms.quiz_review` shows the result if the teacher opened it.
        """
        self._writable()
        cmid, attempt_id = int(cmid), int(attempt_id)
        status = self._status(cmid, attempt_id)
        if not confirm:
            return QuizFinishResult(sent=False, status=status)
        r = self._post(
            _PROCESS,
            {"attempt": str(attempt_id), "finishattempt": "1", "timeup": "0", "slots": "", "cmid": str(cmid)},
        )
        if r.status_code not in _REDIRECT:
            raise SubmissionError(f"the attempt was not finished: {_error(r.text)}")
        path = urlparse(self._location(r)).path
        if not path.endswith(("/review.php", "/view.php")):
            raise SubmissionError("the attempt was not finished, check it in the browser")
        return QuizFinishResult(sent=True, status=status)


def _answer_fields(task: QuizTask, prefix: str, fields: dict[str, str], answer: Answer | None) -> dict[str, str | None]:
    """Form fields for an answer; ``None`` means the field must be absent. ``answer=None`` clears."""
    if not task.supported:
        raise LmsError(f"slot {task.slot}: questions of type {task.type} are not supported, answer in the browser")
    if task.ordered:
        return _order_fields(task, prefix, fields, answer)
    if task.options:
        return _choice_fields(task, prefix, answer)
    if task.fields:
        return _gap_fields(task, prefix, answer)
    if answer is not None and (not isinstance(answer, str) or not answer.strip()):
        raise ValueError(f"slot {task.slot} is an essay: pass its text")
    body = answer or ""
    if body and fields.get(f"{prefix}answerformat") == "1":  # FORMAT_HTML
        body = "".join(f"<p>{html_lib.escape(p)}</p>" for p in body.split("\n") if p.strip())
    return {f"{prefix}answer": body}


def _order_fields(task: QuizTask, prefix: str, fields: dict[str, str], answer: Answer | None) -> dict[str, str | None]:
    if answer is None:
        raise ValueError(f"slot {task.slot}: an order cannot be cleared, only changed")
    known = [o.value for o in task.options]
    if not isinstance(answer, list) or sorted(map(str, answer)) != sorted(known):
        raise ValueError(f"slot {task.slot} takes all its items in the new order: {known}")
    name = next((n for n in fields if n.startswith(f"{prefix}response_")), None)
    if name is None:
        raise LmsError(f"slot {task.slot}: no field for the order")
    return {name: ",".join(f"{_ITEM}{v}" for v in answer)}


def _choice_fields(task: QuizTask, prefix: str, answer: Answer | None) -> dict[str, str | None]:
    known = {o.value for o in task.options}
    if task.multiple:
        if answer is not None and not isinstance(answer, list):
            raise ValueError(f"slot {task.slot} takes a list of option values")
        chosen = {str(a) for a in answer or []}
        if answer is not None and not chosen:
            raise ValueError("an empty list: use clear_answer")
        _known(task, chosen, known)
        return {f"{prefix}choice{v}": "1" if v in chosen else "0" for v in sorted(known)}
    if answer is None:
        # True/false has no "clear my choice" button: an absent field is what clears it.
        return {f"{prefix}answer": None if task.type == "truefalse" else "-1"}
    if isinstance(answer, list | dict):
        raise ValueError(f"slot {task.slot} takes one option value")  # noqa: TRY004
    _known(task, {str(answer)}, known)
    return {f"{prefix}answer": str(answer)}


def _empty(field: QuizField) -> str | None:
    """The value of an unanswered field; radio groups have none, so theirs is left out."""
    if not field.choices:
        return ""
    return next((c.value for c in field.choices if c.value in ("", "0") and c is field.choices[0]), None)


def _gap_fields(task: QuizTask, prefix: str, answer: Answer | None) -> dict[str, str | None]:
    if answer is None:
        return {f"{prefix}{f.key}": _empty(f) for f in task.fields}
    if not isinstance(answer, dict) or not answer:
        raise ValueError(f"slot {task.slot} takes {{key: value}}, keys: {[f.key for f in task.fields]}")
    by_key = {f.key: f for f in task.fields}
    _known(task, set(answer), set(by_key))
    out: dict[str, str | None] = {}
    for key, value in answer.items():
        if by_key[key].choices:
            _known(task, {str(value)}, {c.value for c in by_key[key].choices})
        out[f"{prefix}{key}"] = str(value)
    return out


def _known(task: QuizTask, given: set[str], known: set[str]) -> None:
    if given - known:
        raise ValueError(f"slot {task.slot}: unknown {sorted(given - known)}, expected some of {sorted(known)}")
