"""HSE service desk (pmo.hse.ru, Jira Service Management Data Center 10.x): requests, forms and customer actions.

Login reuses the HSE Keycloak SSO session of an `Lms` client: ``pmo.hse.ru/login.jsp`` -> ``saml.hse.ru``
(client ``jira-pmo-openid``) -> ``pmo.hse.ru/plugins/servlet/oidc/callback``. Everything goes through Atlassian's
documented customer API ``/rest/servicedeskapi``. Anonymous REST calls are answered with 429, so a 429 without a
logged-in user means "log in first".

Writes (create a request, comment, attach files, customer transitions, approvals) are real applications and
actions on the user's record. Each write checks its input against the form or the request first and has
``dry_run``, which returns the exact calls and JSON bodies without sending anything. Notification subscriptions
(``/request/{key}/notification``) exist only in Jira Cloud; this Data Center answers 404, so they are absent.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import quote, urljoin, urlparse

import httpx

from .client import _REDIRECT, SSO_HOST, FileInput, Lms, _describe, _host_ok, _load_files
from .errors import LmsError, SessionExpiredError, UnsafeRedirectError
from .models import (
    SdApproval,
    SdApprover,
    SdCall,
    SdComment,
    SdField,
    SdFieldOption,
    SdRequest,
    SdRequestDetail,
    SdRequestType,
    SdTransition,
    SdWrite,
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
DECISIONS = ("approve", "decline")
_MSK = timezone(timedelta(hours=3))
_WRITE_HEADERS = {
    "Accept": "application/json",
    # XSRF check of Jira for cookie sessions (multipart uploads need it) and opt-in to experimental endpoints
    # (temporary files, attachments, customer transitions, approvals).
    "X-Atlassian-Token": "no-check",
    "X-ExperimentalApi": "opt-in",
}
_APWIDE = "com.apwide.document.file-field"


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


def _key(key: str) -> str:
    key = str(key).strip().upper()
    if not key or not key.replace("-", "").isalnum():
        raise ValueError(f"bad request key {key!r}")
    return key


def _norm(name: str) -> str:
    return " ".join(str(name).replace("*", "").strip().rstrip(":").split()).casefold()


def _label(field: SdField) -> str:
    return field.name.strip().rstrip(":").strip() or field.id


def _option(field: SdField, raw: Any, options: list[SdFieldOption] | None = None) -> SdFieldOption:
    """An allowed option by its value (id) or label."""
    opts = field.options if options is None else options
    text = str(raw.get("id") or raw.get("value") or "") if isinstance(raw, dict) else str(raw)
    found = next((o for o in opts if o.value == text.strip()), None) or next(
        (o for o in opts if _norm(o.label) == _norm(text)), None
    )
    if found is None:
        allowed = "; ".join(o.label for o in opts) or "none"
        raise ValueError(f"{_label(field)}: {text!r} is not an allowed value; allowed: {allowed}")
    return found


def _as_list(raw: Any) -> list[Any]:
    return list(raw) if isinstance(raw, (list, tuple)) else [raw]


def _scalar(field: SdField, raw: Any) -> str:
    if isinstance(raw, (dict, list, tuple)) or raw is None:
        raise ValueError(f"{_label(field)}: expected text, got {type(raw).__name__}")
    return str(raw)


def _datetime(field: SdField, raw: Any) -> datetime:
    if isinstance(raw, datetime):
        dt = raw
    else:
        try:
            dt = datetime.fromisoformat(_scalar(field, raw).strip().replace("Z", "+00:00"))
        except ValueError as e:
            raise ValueError(f"{_label(field)}: expected a date and time like 2026-12-18T10:00, got {raw!r}") from e
    return dt if dt.tzinfo else dt.replace(tzinfo=_MSK)


def _field_value(field: SdField, raw: Any) -> tuple[Any, str]:
    """A user value as Jira's input format for the field, plus a readable form. Raises ValueError."""
    kind = field.type or "string"
    if field.id == "attachment" or field.items == "attachment":
        raise ValueError(f"{_label(field)}: pass files separately, not as a field value")
    if kind == "option-with-child":
        parts = raw if isinstance(raw, (list, tuple)) else [p.strip() for p in str(raw).split("/", 1)]
        if isinstance(raw, dict):
            parts = [raw.get("id") or raw.get("value"), *([raw["child"]] if raw.get("child") else [])]
        top = _option(field, parts[0])
        out: dict[str, Any] = {"id": top.value}
        if len(parts) > 1 and parts[1] not in (None, ""):
            child = _option(field, parts[1], top.children)
            out["child"] = {"id": child.value}
            return out, f"{top.label} / {child.label}"
        return out, top.label
    if kind == "array":
        values = _as_list(raw)
        if field.options:
            picked = [_option(field, v) for v in values]
            return [{"id": o.value} for o in picked], ", ".join(o.label for o in picked)
        if field.items == "user":
            return [{"name": _scalar(field, v)} for v in values], ", ".join(map(str, values))
        if field.items in (None, "string"):
            return [_scalar(field, v) for v in values], ", ".join(map(str, values))
        return [{"name": _scalar(field, v)} for v in values], ", ".join(map(str, values))
    if field.options:
        if isinstance(raw, (list, tuple)):
            raise ValueError(f"{_label(field)}: takes one value")
        o = _option(field, raw)
        return {"id": o.value}, o.label
    if kind == "number":
        if isinstance(raw, bool):
            raise ValueError(f"{_label(field)}: expected a number")
        try:
            num = float(str(raw).replace(",", ".").strip()) if not isinstance(raw, (int, float)) else raw
        except ValueError as e:
            raise ValueError(f"{_label(field)}: expected a number, got {raw!r}") from e
        num = int(num) if isinstance(num, float) and num.is_integer() else num
        return num, str(num)
    if kind == "date":
        text = raw.isoformat() if isinstance(raw, date) else _scalar(field, raw).strip()
        try:
            date.fromisoformat(text)
        except ValueError as e:
            raise ValueError(f"{_label(field)}: expected a date YYYY-MM-DD, got {raw!r}") from e
        return text, text
    if kind == "datetime":
        dt = _datetime(field, raw)
        return dt.strftime("%Y-%m-%dT%H:%M:%S.000%z"), dt.isoformat()
    if kind == "user":
        return {"name": _scalar(field, raw)}, str(raw)
    text = _scalar(field, raw)
    return text, text


def _form_values(fields: list[SdField], values: Mapping[str, Any]) -> tuple[dict[str, Any], list[str], list[str]]:
    """Check values against a request form: Jira ``requestFieldValues``, readable lines and warnings."""
    by_id = {f.id: f for f in fields}
    out: dict[str, Any] = {}
    lines: list[str] = []
    for name, raw in values.items():
        field = by_id.get(str(name).strip())
        if field is None:
            same = [f for f in fields if _norm(f.name) == _norm(name)]
            if len(same) > 1:
                raise ValueError(f"{name!r} matches several fields; use the field id: {', '.join(f.id for f in same)}")
            if not same:
                known = "; ".join(f"{f.id} ({f.name})" for f in fields)
                raise ValueError(f"the form has no field {name!r}; fields: {known}")
            field = same[0]
        if field.id in out:
            raise ValueError(f"{_label(field)}: given twice")
        if raw is None or raw == "" or raw == []:
            continue
        out[field.id], shown = _field_value(field, raw)
        lines.append(f"{_label(field)}: {shown}")
    missing = [_label(f) for f in fields if f.required and f.id not in out and f.id != "attachment"]
    if missing:
        raise ValueError(f"required fields are empty: {'; '.join(missing)}")
    warnings = [
        f"{_label(f)}: a file field of the Apwide plugin; the API cannot upload into it, attach the file in the browser"
        for f in fields
        if (f.custom or "").startswith(_APWIDE) and f.id not in out
    ]
    return out, lines, warnings


def _options(raw: Any) -> list[SdFieldOption]:
    return [
        SdFieldOption(
            value=str(o.get("value")), label=str(o.get("label") or o.get("value")), children=_options(o.get("children"))
        )
        for o in raw or []
        if isinstance(o, dict)
    ]


def _approval(d: dict[str, Any]) -> SdApproval:
    return SdApproval(
        id=str(d.get("id")),
        name=str(d.get("name") or ""),
        decision=d.get("finalDecision"),
        can_answer=bool(d.get("canAnswerApproval")),
        approvers=[
            SdApprover(name=(a.get("approver") or {}).get("displayName"), decision=a.get("approverDecision"))
            for a in d.get("approvers") or []
            if isinstance(a, dict)
        ],
        created=_when(d.get("createdDate")),
        completed=_when(d.get("completedDate")),
    )


def _refusal(r: httpx.Response) -> str:
    """Jira's own words for a refused write: ``errorMessage`` or the per-field ``errors``."""
    try:
        d = r.json()
    except ValueError:
        return ""
    if not isinstance(d, dict):
        return ""
    parts = [str(d.get("errorMessage") or d.get("message") or "")]
    errors = d.get("errors")
    if isinstance(errors, dict):
        parts += [f"{k}: {v}" for k, v in errors.items()]
    parts += [str(m) for m in d.get("errorMessages") or []]
    return "; ".join(p for p in parts if p)


class ServiceDesk:
    """Client for the user's requests on pmo.hse.ru: reading, and writes with ``dry_run``.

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

    def _send(
        self, path: str, params: dict[str, Any] | None = None, method: str = "GET", **kwargs: Any
    ) -> httpx.Response:
        url = urljoin(PMO_BASE, path)
        if not _host_ok(url, {PMO_HOST}):
            raise UnsafeRedirectError(_describe(url))
        kwargs.setdefault("headers", {"Accept": "application/json"})
        r = self.lms._request(method, url, params=params, **kwargs)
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
        key = _key(key)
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
                options=_options(f.get("validValues")),
                type=(f.get("jiraSchema") or {}).get("type"),
                items=(f.get("jiraSchema") or {}).get("items"),
                custom=(f.get("jiraSchema") or {}).get("custom"),
            )
            for f in (d.get("requestTypeFields") if isinstance(d, dict) else None) or []
            if isinstance(f, dict)
        ]

    def transitions(self, key: str) -> list[SdTransition]:
        """Status changes the user may make on their request (e.g. cancel it); empty when there are none."""
        return [
            SdTransition(id=str(t.get("id")), name=str(t.get("name") or ""))
            for t in self._pages(f"{API}/request/{quote(_key(key))}/transition")
            if t.get("id") is not None
        ]

    def approvals(self, key: str) -> list[SdApproval]:
        """Approval steps of a request; the user can answer those with ``can_answer``."""
        return [_approval(a) for a in self._pages(f"{API}/request/{quote(_key(key))}/approval") if a.get("id")]

    # ------------------------------------------------------------ writing

    def _write(self, call: SdCall, files: list[tuple[str, bytes]] | None = None) -> Any:
        """Send one write. A login redirect, 401 or anonymous 429 means Jira did nothing, so it is retried once."""
        kwargs: dict[str, Any] = {"method": call.method, "headers": dict(_WRITE_HEADERS)}
        if files:
            kwargs["files"] = [("file", (name, body, "application/octet-stream")) for name, body in files]
        else:
            kwargs["json"] = call.json_body
        with self.lms._lock:
            try:
                r = self._send(call.path, **kwargs)
            except SessionExpiredError:
                self.login()
                r = self._send(call.path, **kwargs)
        if r.status_code == 429:
            raise LmsError("pmo.hse.ru rate limit hit; nothing was done, try again in a minute")
        if r.status_code not in (200, 201, 204):
            why = _refusal(r)
            raise LmsError(
                f"pmo.hse.ru refused {call.method} {call.path}: HTTP {r.status_code}{f': {why}' if why else ''}"
            )
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError:
            return None

    def _upload(self, service_desk_id: str, files: list[tuple[str, bytes]], call: SdCall) -> list[str]:
        d = self._write(call, files)
        temp = (d or {}).get("temporaryAttachments") if isinstance(d, dict) else None
        ids = [str(t.get("temporaryAttachmentId")) for t in temp or [] if isinstance(t, dict)]
        if len(ids) != len(files):
            raise LmsError(f"service desk {service_desk_id}: the upload returned {len(ids)} of {len(files)} files")
        return ids

    @staticmethod
    def _upload_call(service_desk_id: str, files: list[tuple[str, bytes]]) -> SdCall:
        return SdCall(
            method="POST",
            path=f"{API}/servicedesk/{service_desk_id}/attachTemporaryFile",
            files=[name for name, _ in files],
        )

    def create_request(
        self,
        service_desk_id: str | int,
        request_type_id: str | int,
        values: Mapping[str, Any],
        files: Iterable[FileInput] | None = None,
        *,
        dry_run: bool = False,
    ) -> SdWrite:
        """File a new request (an official application) from a request type form.

        Args:
            service_desk_id: the portal, from `desks`.
            request_type_id: the form, from `request_types`.
            values: ``{field id or field name: value}``. Options by value or label (lists for multi-selects,
                ``"parent / child"`` for cascading selects), dates ``YYYY-MM-DD``, date-times ISO (Moscow time
                when no offset), numbers, text. Checked against `request_type_fields` before anything is sent.
            files: paths or ``(name, content)`` pairs: uploaded as temporary files, then put into the form's
                ``attachment`` field, or attached right after creation when the form has none.
            dry_run: only check and return the calls and JSON bodies that would be sent.

        Raises:
            ValueError: unknown field, a value that is not allowed, required fields empty.
            LmsError: Jira refused the request; its own message is included.
        """
        sd, rt = str(int(service_desk_id)), str(int(request_type_id))
        form = self.request_type_fields(sd, rt)
        field_values, lines, warnings = _form_values(form, values)
        items = _load_files(files) if files else []
        has_attach = any(f.id == "attachment" for f in form)
        if not items and any(f.id == "attachment" and f.required for f in form):
            raise ValueError("this form requires files: pass files")
        temp = [f"<temporary id of {name}>" for name, _ in items]
        if items and has_attach:
            field_values["attachment"] = temp
        upload = self._upload_call(sd, items) if items else None
        body = {"serviceDeskId": sd, "requestTypeId": rt, "requestFieldValues": field_values}
        create = SdCall(method="POST", path=f"{API}/request", json_body=body)
        later = None
        if items and not has_attach:
            later = SdCall(
                method="POST",
                path=f"{API}/request/<new key>/attachment",
                json_body={"temporaryAttachmentIds": temp, "public": True},
            )
        write = SdWrite(
            action="create",
            target=f"{sd}/{rt}",
            sent=False,
            calls=[c for c in (upload, create, later) if c is not None],
            summary=lines + [f"file: {name}" for name, _ in items],
            warnings=warnings,
            note="the request appears in `requests`; staff answer in its comments and change its status",
        )
        if dry_run:
            return write
        ids = self._upload(sd, items, upload) if upload else []
        if has_attach and ids:
            field_values["attachment"] = ids
        created = self._write(create)
        key = str(created.get("issueKey") or "") if isinstance(created, dict) else ""
        if not key:
            raise LmsError("pmo.hse.ru did not return the key of the new request; check `requests`")
        if later is not None:
            later.path = f"{API}/request/{quote(key)}/attachment"
            later.json_body = {"temporaryAttachmentIds": ids, "public": True}
            self._write(later)
        url = (created.get("_links") or {}).get("web")
        calls = [c for c in (upload, create, later) if c is not None]
        return write.model_copy(update={"sent": True, "key": key, "url": url, "calls": calls})

    def comment(self, key: str, body: str, *, dry_run: bool = False) -> SdWrite:
        """Add a public comment to a request (visible to staff and the user, like the portal)."""
        key = _key(key)
        text = str(body or "").strip()
        if not text:
            raise ValueError("empty comment")
        self.get(f"{API}/request/{quote(key)}")
        call = SdCall(
            method="POST", path=f"{API}/request/{quote(key)}/comment", json_body={"body": text, "public": True}
        )
        write = SdWrite(action="comment", target=key, sent=False, calls=[call], summary=[f"comment: {text}"], key=key)
        if dry_run:
            return write
        self._write(call)
        return write.model_copy(update={"sent": True})

    def attach(
        self, key: str, files: Iterable[FileInput], *, comment: str | None = None, dry_run: bool = False
    ) -> SdWrite:
        """Attach files to an existing request, optionally with a comment. Attachments are public."""
        key = _key(key)
        items = _load_files(files)
        found = self.get(f"{API}/request/{quote(key)}")
        sd = str(found.get("serviceDeskId") or "") if isinstance(found, dict) else ""
        if not sd.isdigit():
            raise LmsError(f"{key}: pmo.hse.ru did not say which service desk the request belongs to")
        temp = [f"<temporary id of {name}>" for name, _ in items]
        body: dict[str, Any] = {"temporaryAttachmentIds": temp, "public": True}
        text = (comment or "").strip()
        if text:
            body["additionalComment"] = {"body": text}
        calls = [
            self._upload_call(sd, items),
            SdCall(method="POST", path=f"{API}/request/{quote(key)}/attachment", json_body=body),
        ]
        lines = [f"file: {name}" for name, _ in items] + ([f"comment: {text}"] if text else [])
        write = SdWrite(action="attach", target=key, sent=False, calls=calls, summary=lines, key=key)
        if dry_run:
            return write
        body["temporaryAttachmentIds"] = self._upload(sd, items, calls[0])
        self._write(calls[1])
        return write.model_copy(update={"sent": True})

    def transition(
        self, key: str, transition: str | int, *, comment: str | None = None, dry_run: bool = False
    ) -> SdWrite:
        """Make a customer transition on a request, e.g. cancel it. ``transition`` is an id or a name from
        `transitions`."""
        key = _key(key)
        available = self.transitions(key)
        want = str(transition).strip()
        found = next((t for t in available if t.id == want), None) or next(
            (t for t in available if _norm(t.name) == _norm(want)), None
        )
        if found is None:
            names = "; ".join(f"{t.id} ({t.name})" for t in available)
            raise ValueError(f"{key}: no transition {want!r}; available: {names or 'none'}")
        body: dict[str, Any] = {"id": found.id}
        text = (comment or "").strip()
        if text:
            body["additionalComment"] = {"body": text}
        call = SdCall(method="POST", path=f"{API}/request/{quote(key)}/transition", json_body=body)
        lines = [f"transition: {found.name}"] + ([f"comment: {text}"] if text else [])
        write = SdWrite(action="transition", target=key, sent=False, calls=[call], summary=lines, key=key)
        if dry_run:
            return write
        self._write(call)
        return write.model_copy(update={"sent": True})

    def answer_approval(
        self,
        key: str,
        approval_id: str | int,
        decision: Literal["approve", "decline"],
        *,
        comment: str | None = None,
        dry_run: bool = False,
    ) -> SdWrite:
        """Approve or decline an approval step where the user is an approver (``can_answer`` in `approvals`)."""
        key = _key(key)
        if decision not in DECISIONS:
            raise ValueError(f"decision must be one of {', '.join(DECISIONS)}")
        step = next((a for a in self.approvals(key) if a.id == str(approval_id).strip()), None)
        if step is None:
            raise ValueError(f"{key}: no approval {approval_id}")
        if not step.can_answer:
            raise ValueError(f"{key}: you cannot answer approval {step.id} ({step.decision or 'pending'})")
        body: dict[str, Any] = {"decision": decision}
        text = (comment or "").strip()
        if text:
            body.update({"comment": text, "commentPublic": True})
        call = SdCall(method="POST", path=f"{API}/request/{quote(key)}/approval/{step.id}", json_body=body)
        lines = [f"{decision}: {step.name or step.id}"] + ([f"comment: {text}"] if text else [])
        write = SdWrite(action="approval", target=key, sent=False, calls=[call], summary=lines, key=key)
        if dry_run:
            return write
        self._write(call)
        return write.model_copy(update={"sent": True})
