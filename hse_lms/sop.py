"""Student evaluation of teaching (СОП) at lms.hse.ru/rt.

The site is a server-rendered Yii app under ``/rt``, next to the newer lms.hse.ru app (``/api/*``); the two keep
separate sessions. Both are reached from the HSE Keycloak SSO session that edu.hse.ru uses: the chain
``lms.hse.ru/auth/elk-login`` -> ``lk.hse.ru/signin`` -> ``saml.hse.ru`` -> ``lk.hse.ru/api/sso/adfs-side-auth``
-> ``lms.hse.ru/elk_auth.php`` sets ``PHPSESSID`` and ``_csrf`` without a password while the SSO session lives.

Reading is always allowed. Submitting a questionnaire needs ``allow_submit=True``: the survey is anonymous but
mandatory and counts in decisions about courses and teachers, so answers must come from the user, never be made up.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any
from urllib.parse import parse_qs, urlencode, urljoin, urlparse
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup, Tag

from . import parsing
from .client import _REDIRECT, SSO_HOST, Lms, _describe, _host_ok
from .errors import LmsError, SessionExpiredError, SubmissionError, UnsafeRedirectError, WriteNotAllowedError
from .models import SopEvent, SopEvents, SopForm, SopOption, SopQuestion, SopSubmitResult

__all__ = ["RT_BASE", "Sop"]

RT_HOST = "lms.hse.ru"
LK_HOST = "lk.hse.ru"
RT_BASE = f"https://{RT_HOST}"
LIST_PATH = "/rt/hse-rt-student-event-list"
FORM_PATH = "/rt/hse-rt-student-vote-item/lt2t-list"
_MSK = ZoneInfo("Europe/Moscow")
_HEADINGS = ["h2", "h3", "h4", "h5", "legend"]


def _dt(raw: str, tz: ZoneInfo) -> datetime | None:
    m = re.search(r"(\d{1,2}):(\d{2})\s+(\d{2})\.(\d{2})\.(\d{4})", raw)
    if not m:
        return None
    hh, mm, d, mo, y = (int(x) for x in m.groups())
    return datetime(y, mo, d, hh, mm, tzinfo=_MSK).astimezone(tz)


def parse_events(html: str, tz: ZoneInfo = _MSK) -> SopEvents:
    """The list of СОП rounds with their status and, for open ones, the event id."""
    page = parsing.soup(html)
    program = None
    for h in page.find_all("h5"):
        if "статусу обучения" in parsing.text(h) and h.find("b"):
            program = parsing.text(h.find("b"))
            break
    events = []
    table = page.select_one("table.event-table") or page.find("table")
    for tr in table.select("tbody tr") if table else []:
        cells = tr.find_all("td")
        if len(cells) < 5:
            continue
        link = tr.find("a", href=re.compile(r"event_id="))
        event_id = url = None
        if link is not None:
            url = urljoin(RT_BASE, parsing.attr(link, "href"))
            raw_id = (parse_qs(urlparse(url).query).get("event_id") or [""])[0]
            event_id = int(raw_id) if raw_id.isdigit() else None
        number = parsing.text(cells[0])
        events.append(
            SopEvent(
                number=int(number) if number.isdigit() else None,
                period=parsing.text(cells[1]),
                starts=_dt(parsing.text(cells[2]), tz),
                ends=_dt(parsing.text(cells[3]), tz),
                status=parsing.text(cells[4]),
                event_id=event_id,
                url=url,
            )
        )
    return SopEvents(program=program, events=events)


# ---------------------------------------------------------------- form


def _column_header(cell: Tag) -> str:
    """Text of the table header above ``cell``: Likert grids put option labels there."""
    tr = cell.find_parent("tr")
    table = cell.find_parent("table")
    if tr is None or table is None:
        return ""
    idx = tr.find_all(["td", "th"], recursive=False).index(cell)
    for row in table.find_all("tr"):
        if row is tr:
            break
        heads = row.find_all(["td", "th"], recursive=False)
        if row.find("th") is not None and idx < len(heads):
            return parsing.text(heads[idx])
    return ""


def _option_label(page: BeautifulSoup, inp: Tag) -> str:
    iid = parsing.attr(inp, "id")
    lab = page.find("label", attrs={"for": iid}) if iid else None
    if lab is None:
        lab = inp.find_parent("label")
    if lab is not None and parsing.text(lab):
        return parsing.text(lab)
    sib = inp.next_sibling
    if sib is not None and str(sib).strip() and not isinstance(sib, Tag):
        return str(sib).strip()
    cell = inp.find_parent(["td", "th"])
    if cell is not None:
        head = _column_header(cell)
        if head:
            return head
    return parsing.attr(inp, "value")


def _common_ancestor(inputs: list[Tag]) -> Tag | None:
    first = inputs[0]
    for anc in first.parents:
        if all(anc in i.parents for i in inputs[1:]):
            return anc
    return None


def _question_text(inputs: list[Tag], labels: list[str]) -> str:
    anc = _common_ancestor(inputs)
    if anc is not None and anc.name == "tr":
        for cell in anc.find_all(["td", "th"], recursive=False):
            if cell.find(["input", "select", "textarea"]) is None and parsing.text(cell):
                return parsing.text(cell)
    if anc is not None:
        own = parsing.text(anc)
        for lab in sorted(labels, key=len, reverse=True):
            own = own.replace(lab, " ")
        own = re.sub(r"\s+", " ", own).strip()
        if len(own) > 2:
            return own
    prev = inputs[0].find_previous(["label", "legend", "p", "h5", "h6", "th", "td", "b", "strong"])
    return parsing.text(prev) if prev is not None else ""


def _context(el: Tag) -> list[str]:
    found = [parsing.text(h) for h in el.find_all_previous(_HEADINGS, limit=2)]
    return [t for t in reversed(found) if t]


def _field_label(page: BeautifulSoup, el: Tag) -> str:
    iid = parsing.attr(el, "id")
    lab = page.find("label", attrs={"for": iid}) if iid else None
    if lab is not None and parsing.text(lab):
        return parsing.text(lab)
    if parsing.attr(el, "placeholder"):
        return parsing.attr(el, "placeholder")
    prev = el.find_previous(["label", "legend", "p", "h5", "h6", "th", "b", "strong"])
    return parsing.text(prev) if prev is not None else ""


class _ParsedForm:
    def __init__(self, form: SopForm, action: str, hidden: list[tuple[str, str]], button: tuple[str, str] | None):
        self.form, self.action, self.hidden, self.button = form, action, hidden, button


def parse_form(html: str, event_id: int) -> _ParsedForm:
    """Questions of a СОП questionnaire keyed by the form's own field names, plus what a browser would post."""
    page = parsing.soup(html)
    h1 = page.find("h1")
    title = parsing.text(h1) if h1 else ""
    if "уже проголосовали" in title.lower():
        raise LmsError(f"СОП {event_id}: the questionnaire is already submitted")
    form = next((f for f in page.find_all("form") if parsing.attr(f, "method").lower() == "post"), None)
    if form is None:
        raise LmsError(f"СОП {event_id}: no questionnaire form on the page ({title or 'no title'})")
    action = urljoin(f"{RT_BASE}{FORM_PATH}", parsing.attr(form, "action") or f"{FORM_PATH}?event_id={event_id}")
    hidden: list[tuple[str, str]] = []
    radios: dict[str, list[Tag]] = {}
    questions: list[SopQuestion] = []
    order: list[str] = []
    for el in form.find_all(["input", "textarea", "select"]):
        name = parsing.attr(el, "name")
        if not name or el.has_attr("disabled"):
            continue
        kind = parsing.attr(el, "type").lower() if el.name == "input" else el.name
        if kind == "hidden":
            hidden.append((name, parsing.attr(el, "value")))
        elif kind in ("radio", "checkbox"):
            if name not in radios:
                order.append(name)
            radios.setdefault(name, []).append(el)
        elif kind in ("textarea", "text", ""):
            order.append(name)
            questions.append(
                SopQuestion(
                    name=name,
                    kind="text",
                    question=_field_label(page, el),
                    context=_context(el),
                    required=el.has_attr("required"),
                )
            )
        elif kind == "select":
            opts = [
                SopOption(value=parsing.attr(o, "value"), label=parsing.text(o))
                for o in el.find_all("option")
                if parsing.attr(o, "value")
            ]
            order.append(name)
            questions.append(
                SopQuestion(
                    name=name,
                    kind="choice",
                    question=_field_label(page, el),
                    context=_context(el),
                    options=opts,
                    required=el.has_attr("required"),
                )
            )
    for name, inputs in radios.items():
        opts = [SopOption(value=parsing.attr(i, "value"), label=_option_label(page, i)) for i in inputs]
        questions.append(
            SopQuestion(
                name=name,
                kind="choice",
                question=_question_text(inputs, [o.label for o in opts]),
                context=_context(inputs[0]),
                options=opts,
                required=any(i.has_attr("required") for i in inputs),
            )
        )
    questions.sort(key=lambda q: order.index(q.name))
    btn = form.find(["button", "input"], attrs={"type": "submit", "name": True})
    button = (parsing.attr(btn, "name"), parsing.attr(btn, "value")) if btn is not None else None
    notes = [parsing.text(n) for n in page.select(".alert, .note, .warning") if parsing.text(n)][:5]
    return _ParsedForm(
        SopForm(event_id=event_id, title=title, notes=notes, questions=questions), action, hidden, button
    )


def build_answers(form: SopForm, answers: dict[str, str], *, allow_partial: bool = False) -> list[tuple[str, str]]:
    """Check answers against the form and return them in form order. Choice answers may be a value or a label."""
    by_name = {q.name: q for q in form.questions}
    unknown = sorted(set(answers) - set(by_name))
    if unknown:
        raise ValueError(f"unknown question names: {', '.join(unknown)}")
    out = []
    missing = []
    for q in form.questions:
        raw = answers.get(q.name)
        if raw is None or str(raw).strip() == "":
            if q.kind == "choice" or q.required:
                missing.append(q.name)
            continue
        value = str(raw).strip()
        if q.kind == "choice":
            match = next((o.value for o in q.options if value in (o.value, o.label)), None)
            if match is None:
                allowed = ", ".join(f"{o.value}={o.label}" for o in q.options)
                raise ValueError(f"{q.name}: {value!r} is not an option ({allowed})")
            value = match
        out.append((q.name, value))
    if missing and not allow_partial:
        raise ValueError(f"no answer for {len(missing)} question(s): {', '.join(missing)}")
    return out


class Sop:
    """СОП (student evaluation of teaching) for the account of an `Lms` client.

    Args:
        lms: the edu.hse.ru client whose Keycloak SSO session (or credentials) is reused. Created if omitted.
        allow_submit: ``True`` enables `submit`.
        **lms_kwargs: passed to `Lms` when ``lms`` is omitted.
    """

    def __init__(self, lms: Lms | None = None, *, allow_submit: bool = False, **lms_kwargs: Any) -> None:
        self.lms = lms or Lms(**lms_kwargs)
        self.allow_submit = allow_submit

    def __repr__(self) -> str:
        return f"Sop(allow_submit={self.allow_submit})"

    # ------------------------------------------------------------ session

    def _logged_in(self) -> bool:
        r = self.lms._request("GET", f"{RT_BASE}/api/me", headers={"Accept": "application/json"})
        try:
            return r.status_code == 200 and bool(r.json().get("isLogged"))
        except (ValueError, AttributeError):
            return False

    def login(self, *, force: bool = False) -> str:
        """Make sure lms.hse.ru has a session: ``session`` if it had one, else ``sso`` or ``password``.

        Args:
            force: walk the SSO chain even if ``/api/me`` says logged in. The СОП pages (``/rt``, Yii) keep their
                own session next to the new lms.hse.ru app, so one can be dead while the other lives.
        """
        with self.lms._lock:
            if not force and self._logged_in():
                return "session"
            how = self.lms._sso(
                None,
                start=f"{RT_BASE}/auth/elk-login",
                hosts=frozenset({RT_HOST, LK_HOST, SSO_HOST}),
                home=RT_HOST,
                not_done=("/auth/", "/elk_auth.php"),
            )
            if not self._logged_in():
                raise SessionExpiredError("lms.hse.ru did not accept the SSO login")
            self.lms.store.save(self.lms.http.cookies)
            return how

    def _send(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        """One request inside lms.hse.ru, following redirects there; a login redirect means no session."""
        for _ in range(6):
            if not _host_ok(url, {RT_HOST}):
                raise UnsafeRedirectError(_describe(url))
            r = self.lms._request(method, url, **kwargs)
            if r.status_code not in _REDIRECT:
                if r.status_code == 500 and "Not logged in" in r.text:
                    raise SessionExpiredError("lms.hse.ru: not logged in")
                return r
            url = urljoin(url, str(r.headers.get("location", "")))
            if urlparse(url).hostname != RT_HOST or urlparse(url).path.startswith(("/auth/", "/elk_auth.php")):
                raise SessionExpiredError("lms.hse.ru redirected to login")
            method, kwargs = "GET", {}
        raise UnsafeRedirectError("too many redirects")

    def _page(self, path: str, params: dict[str, Any] | None = None) -> str:
        with self.lms._lock:
            try:
                r = self._send("GET", f"{RT_BASE}{path}", params=params)
            except SessionExpiredError:
                self.login(force=True)
                r = self._send("GET", f"{RT_BASE}{path}", params=params)
        if r.status_code != 200:
            raise LmsError(f"HTTP {r.status_code} for {path}")
        return r.text

    # ------------------------------------------------------------ reading

    def events(self) -> SopEvents:
        """Rounds of the evaluation (one per module) with their status; open ones carry ``event_id``."""
        return parse_events(self._page(LIST_PATH), self.lms.tz)

    def form(self, event_id: int) -> SopForm:
        """Questions of an open questionnaire. Opening it starts the site's 2-hour window to answer."""
        return parse_form(self._page(FORM_PATH, {"event_id": int(event_id)}), int(event_id)).form

    # ------------------------------------------------------------ writing

    def submit(self, event_id: int, answers: dict[str, str], *, allow_partial: bool = False) -> SopSubmitResult:
        """Fill and send the questionnaire exactly as the browser does: one POST with the form's own fields.

        Args:
            event_id: the open round from `events`.
            answers: ``{question name: option value or label | text}``; names come from `form`.
            allow_partial: send even if some choice questions have no answer.

        Raises:
            WriteNotAllowedError: the client was created without ``allow_submit=True``.
            ValueError: unknown question, an answer that is not an option, or missing answers.
            SubmissionError: the site did not show its thank-you page.
        """
        if not self.allow_submit:
            raise WriteNotAllowedError("create Sop(allow_submit=True) to submit a questionnaire")
        event_id = int(event_id)
        before = next((e for e in self.events().events if e.event_id == event_id), None)
        if before is None:
            raise LmsError(f"СОП {event_id} is not open for filling")
        with self.lms._lock:
            parsed = parse_form(self._page(FORM_PATH, {"event_id": event_id}), event_id)
            body = parsed.hidden + build_answers(parsed.form, answers, allow_partial=allow_partial)
            if parsed.button:
                body.append(parsed.button)
            r = self._send(
                "POST",
                parsed.action,
                content=urlencode(body).encode(),
                headers={"Content-Type": "application/x-www-form-urlencoded", "Referer": f"{RT_BASE}{FORM_PATH}"},
            )
            page = parsing.soup(r.text)
            message = parsing.text(page.find("h1")) or parsing.text(page.select_one(".container"))[:300]
            accepted = r.status_code == 200 and "спасибо" in r.text.lower()
            if accepted and "send-email-notification" in r.text:
                self._send(
                    "GET", f"{RT_BASE}/rt/hse-rt-student-voted/send-email-notification", params={"ev_id": event_id}
                )
        if not accepted:
            raise SubmissionError(f"СОП {event_id}: no confirmation page (HTTP {r.status_code}): {message[:200]}")
        after = next((e for e in self.events().events if e.period == before.period), None)
        return SopSubmitResult(
            event_id=event_id, accepted=True, message=message, status_after=after.status if after else None
        )
