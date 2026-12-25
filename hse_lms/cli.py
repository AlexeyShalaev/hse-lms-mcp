"""``hse-lms`` command line. Prints no secrets."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from collections.abc import Callable, Sequence
from datetime import date
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from .client import Lms
from .config import keyring_set, private_write
from .electives import CATALOG_TABS, Electives
from .errors import LmsError
from .lk import Lk
from .models import Deadline, ElectivesWrite, LkLesson, LkPerson, LkService, LkWrite, RuzLesson, SdWrite, VkrWork
from .ruz import Ruz
from .servicedesk import ServiceDesk
from .sop import Sop
from .vkr import Vkr

_HOW = {
    "session": "session is alive",
    "sso": "new session via SSO, no password",
    "password": "logged in with the password",
}


def _dump(obj: Any) -> str:
    if isinstance(obj, BaseModel):
        return obj.model_dump_json(indent=1)
    if isinstance(obj, list):
        items = [o.model_dump(mode="json") if isinstance(o, BaseModel) else o for o in obj]
        return json.dumps(items, ensure_ascii=False, indent=1)
    return json.dumps(obj, ensure_ascii=False, indent=1, default=str)


def _setup(lms: Lms) -> None:
    current = lms.creds.username()
    user = input(f"HSE login (e-mail){f' [{current}]' if current else ''}: ").strip() or current
    if not user:
        sys.exit("empty login")
    pw = getpass.getpass(f"Password for {user} (not echoed): ")
    if not pw:
        sys.exit("empty password")
    lms.creds.remember_username(user)
    if keyring_set(user, pw):
        print("password saved to the system keyring (service hse-lms)")
    else:
        private_write(lms.creds.credentials_file, json.dumps({"username": user, "password": pw}))
        print(f"no keyring backend; password saved to {lms.creds.credentials_file} (mode 600)")


def _deadlines_table(items: list[Deadline]) -> str:
    return "\n".join(
        f"{d.due:%a %d.%m.%Y %H:%M} | {d.course[:50]} | {d.name}{' [can submit]' if d.actionable else ''}"
        for d in items
    )


def _cmd_login(lms: Lms, a: argparse.Namespace) -> str:
    if a.setup:
        _setup(lms)
    prompt: Callable[[str], str | None] | None = None
    if sys.stdin.isatty() and not a.no_password:

        def prompt(user: str) -> str | None:
            return getpass.getpass(f"Password for {user}: ")

    info = lms.login(password_prompt=prompt)
    return _dump(info) if a.json else f"OK: {_HOW[info.login_path]}; userid {info.userid}"


def _cmd_courses(lms: Lms, a: argparse.Namespace) -> str:
    res = lms.courses(a.classification)
    return _dump(res) if a.json else "\n".join(f"{c.id:>8}  {c.fullname}" for c in res)


def _cmd_course(lms: Lms, a: argparse.Namespace) -> str:
    res = lms.course(a.course_id, a.text)
    if a.json:
        return _dump(res)
    lines = []
    for s in res.sections:
        lines.append(f"== [{s.number}] {s.title}")
        for m in s.modules:
            lines.append(f"   {m.cmid:>9} {m.type:<9} {m.name}")
            if m.text:
                lines.append(f"             {m.text[:200]}")
    return "\n".join(lines)


def _cmd_deadlines(lms: Lms, a: argparse.Namespace) -> str:
    res = lms.deadlines(a.back, a.ahead)
    return _dump(res) if a.json else _deadlines_table(res)


def _cmd_module(lms: Lms, a: argparse.Namespace) -> str:
    return _dump(lms.module(a.cmid, a.type))


def _cmd_grades(lms: Lms, a: argparse.Namespace) -> str:
    res = lms.grades(a.course_id)
    return _dump(res) if a.json else "\n".join(f"{g.grade or '-':>8} / {g.range or '':<8} {g.name}" for g in res)


def _cmd_quiz(lms: Lms, a: argparse.Namespace) -> str:
    if a.review or a.attempt is not None:
        return _dump(lms.quiz_review(a.cmid, a.attempt))
    res = lms.quiz_attempts(a.cmid)
    if a.json:
        return _dump(res)
    return "\n".join(
        f"#{t.number or '?'}  {t.attempt_id or (t.note or 'no review')}  {' | '.join(t.summary.values())}" for t in res
    )


def _cmd_forum(lms: Lms, a: argparse.Namespace) -> str:
    return _dump(lms.forum(a.cmid, limit=a.limit))


def _cmd_download(lms: Lms, a: argparse.Namespace) -> str:
    return str(lms.download(a.target, a.out))


def _cmd_submit(lms: Lms, a: argparse.Namespace) -> str:
    if not a.yes:
        detail = lms.assignment(a.cmid)
        print(f"Assignment: {detail.title}\nFiles: {', '.join(f.name for f in a.files)}")
        old = detail.submission.files if detail.submission else []
        if old:
            action = "Replaces" if a.replace else "Already submitted (pass --replace to replace)"
            print(f"{action}: {', '.join(f.name for f in old)}")
        if input("Submit? [y/N] ").strip().lower() not in ("y", "yes"):
            sys.exit("cancelled")
    res = lms.submit_assignment(a.cmid, a.files, replace=a.replace)
    return _dump(res) if a.json else f"submitted and verified: {', '.join(res.verified)}"


def _cmd_sop(lms: Lms, a: argparse.Namespace) -> str:
    sop = Sop(lms, allow_submit=a.sop_cmd == "submit")
    if a.sop_cmd == "list":
        listed = sop.events()
        if a.json:
            return _dump(listed)
        lines = [f"programme: {listed.program or '?'}"]
        lines += [
            f"{e.period} | until {e.ends:%d.%m.%Y %H:%M} | {e.status}"
            + (f" | event_id {e.event_id}" if e.event_id else "")
            if e.ends
            else f"{e.period} | {e.status}"
            for e in listed.events
        ]
        return "\n".join(lines)
    if a.sop_cmd == "form":
        form = sop.form(a.event_id)
        if a.json:
            return _dump(form)
        lines = [form.title, *form.notes]
        for q in form.questions:
            lines.append(f"\n[{q.name}] {' / '.join(q.context)}\n  {q.question}")
            lines += [f"    {o.value} = {o.label}" for o in q.options]
        return "\n".join(lines)
    answers = json.loads(Path(a.answers).read_text())
    if not isinstance(answers, dict):
        raise TypeError("answers file must be a JSON object {question name: answer}")
    answers = {str(k): str(v) for k, v in answers.items()}
    if not a.yes:
        form = sop.form(a.event_id)
        texts = {q.name: q.question for q in form.questions}
        for name, value in answers.items():
            print(f"{(texts.get(name) or name)[:90]}: {value}")
        if input("Send this questionnaire? It cannot be changed afterwards. [y/N] ").strip().lower() not in (
            "y",
            "yes",
        ):
            sys.exit("cancelled")
    res = sop.submit(a.event_id, answers, allow_partial=a.partial)
    return _dump(res) if a.json else f"sent: {res.message}; status now: {res.status_after}"


def _desk_text(plan: SdWrite) -> str:
    lines = [f"{plan.action} {plan.target}:", *(f"  {x}" for x in plan.summary)]
    return "\n".join(lines + [f"warning: {w}" for w in plan.warnings])


def _desk_write(a: argparse.Namespace, act: Callable[[bool], SdWrite]) -> str:
    plan = act(True)
    if a.json and a.dry_run:
        return _dump(plan)
    text = _desk_text(plan)
    if a.dry_run:
        return f"dry run, nothing sent. {text}\n{_dump(plan.calls)}"
    if not a.yes:
        if not sys.stdin.isatty():
            sys.exit("refusing to send to the service desk without a terminal; pass --yes")
        if input(f"{text}\nSend this to pmo.hse.ru? [y/N] ").strip().lower() not in ("y", "yes", "д", "да"):
            return "not sent"
    done = act(False)
    if a.json:
        return _dump(done)
    where = f"\n{done.key}{f' {done.url}' if done.url else ''}" if done.action == "create" and done.key else ""
    return f"sent. {text}{where}\n{done.note or ''}".rstrip()


def _desk_values(a: argparse.Namespace) -> dict[str, Any]:
    """Form values from ``--values file.json`` and ``--field name=value`` (repeated names become lists)."""
    values: dict[str, Any] = {}
    if a.values:
        loaded = json.loads(Path(a.values).expanduser().read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("--values must hold a JSON object {field id or name: value}")
        values.update(loaded)
    given: dict[str, list[str]] = {}
    for item in a.field or []:
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            raise ValueError(f"--field takes name=value, got {item!r}")
        given.setdefault(name.strip(), []).append(value)
    values.update({name: vals[0] if len(vals) == 1 else vals for name, vals in given.items()})
    return values


def _cmd_desk(lms: Lms, a: argparse.Namespace) -> str:
    desk = ServiceDesk(lms)
    if a.desk_cmd == "transitions":
        moves = desk.transitions(a.key)
        return _dump(moves) if a.json else "\n".join(f"{t.id:>5}  {t.name}" for t in moves) or "no transitions"
    if a.desk_cmd == "approvals":
        return _dump(desk.approvals(a.key))
    if a.desk_cmd == "create":
        values, files = _desk_values(a), a.file or None
        return _desk_write(
            a, lambda dry: desk.create_request(a.service_desk_id, a.request_type_id, values, files, dry_run=dry)
        )
    if a.desk_cmd == "comment":
        return _desk_write(a, lambda dry: desk.comment(a.key, a.text, dry_run=dry))
    if a.desk_cmd == "attach":
        return _desk_write(a, lambda dry: desk.attach(a.key, a.files, comment=a.comment, dry_run=dry))
    if a.desk_cmd == "transition":
        return _desk_write(a, lambda dry: desk.transition(a.key, a.transition, comment=a.comment, dry_run=dry))
    if a.desk_cmd in ("approve", "decline"):
        decision: Literal["approve", "decline"] = "approve" if a.desk_cmd == "approve" else "decline"
        return _desk_write(
            a, lambda dry: desk.answer_approval(a.key, a.approval_id, decision, comment=a.comment, dry_run=dry)
        )
    if a.desk_cmd == "requests":
        reqs = desk.requests(status=a.status, search=a.search, limit=a.limit)
        if a.json:
            return _dump(reqs)
        return "\n".join(
            f"{r.key:<16} {f'{r.created:%d.%m.%Y}' if r.created else '':<10} {r.status or '-':<14} {r.summary}"
            for r in reqs
        )
    if a.desk_cmd == "request":
        return _dump(desk.request(a.key))
    if a.desk_cmd == "desks":
        found = desk.desks()
        return _dump(found) if a.json else "\n".join(f"{d.id:>5}  {d.name}" for d in found)
    if a.desk_cmd == "types":
        kinds = desk.request_types(a.service_desk_id, a.search)
        return _dump(kinds) if a.json else "\n".join(f"{t.id:>6}  {t.name}" for t in kinds)
    return _dump(desk.request_type_fields(a.service_desk_id, a.request_type_id))


def _cmd_lk(lms: Lms, a: argparse.Namespace) -> str:
    lk = Lk(lms)
    if a.lk_cmd == "profile":
        return _dump(lk.profile())
    if a.lk_cmd == "schedule":
        lessons = lk.schedule(date.fromisoformat(a.start) if a.start else None, a.days)
        return _dump(lessons) if a.json else _lessons_table(lessons)
    if a.lk_cmd == "grants":
        return _dump(lk.grants())
    if a.lk_cmd == "notifications":
        return _dump(lk.notifications(unread_only=a.unread, limit=a.limit))
    if a.lk_cmd == "news":
        items = lk.news(limit=a.limit)
        return (
            _dump(items) if a.json else "\n".join(f"{n.day or ''!s:<10} {n.title}\n           {n.url}" for n in items)
        )
    if a.lk_cmd in ("claims", "tasks"):
        found = lk.claims(a.limit) if a.lk_cmd == "claims" else lk.tasks(a.limit)
        if a.json:
            return _dump(found)
        return "\n".join(
            f"{c.number:<10} {f'{c.created:%d.%m.%Y}' if c.created else '':<10} {c.state or '-':<12} "
            f"{c.system or '-':<12} {c.service or c.title}"
            for c in found
        )
    if a.lk_cmd == "sections":
        found_sections = lk.sections(include_dpo=a.all)
        return _dump(found_sections) if a.json else "\n".join(f"{x.id:>5}  {x.name}  ({x.url})" for x in found_sections)
    if a.lk_cmd in _LK_WRITES:
        return _lk_write(lk, a)
    return _LK_READS[a.lk_cmd](lk, a)


def _lessons_table(lessons: list[LkLesson]) -> str:
    return "\n".join(
        f"{x.day:%a %d.%m} {x.begin}-{x.end} | {x.room or '-':<6} | {x.kind or '':<12.12} | {x.name}" for x in lessons
    )


def _service_line(x: LkService) -> str:
    where = (
        f"folder: {x.folder}" if x.folder else f"form: {x.form_slug} type {x.form_type}" if x.form_slug else x.url or ""
    )
    return f"{x.id or '':>6}  {x.name}  [{where}]" + (f"  ({x.path})" if x.path else "")


def _person_line(p: LkPerson) -> str:
    job = "; ".join(f"{x.position or '?'}, {x.unit or '?'}" for x in p.positions)
    return f"{p.id or '':>8}  {p.name}  <{p.email or '-'}>  {job}"


def _lk_next(lk: Lk, a: argparse.Namespace) -> str:
    lessons = lk.next_classes()
    return _dump(lessons) if a.json else _lessons_table(lessons) or "no classes ahead"


def _lk_unread(lk: Lk, a: argparse.Namespace) -> str:
    return str(lk.unread_count())


def _lk_important(lk: Lk, a: argparse.Namespace) -> str:
    return _dump(lk.important_notifications())


def _lk_announcements(lk: Lk, a: argparse.Namespace) -> str:
    res = lk.announcements(unread_only=a.unread, limit=a.limit)
    if a.json:
        return _dump(res)
    lines = [f"{res.total} announcements"]
    lines += [
        f"{x.id:>6} {'*' if not x.read else ' '} {x.title}" + (f" | {x.summary}" if x.summary else "")
        for x in res.items
    ]
    return "\n".join(lines)


def _lk_news_item(lk: Lk, a: argparse.Namespace) -> str:
    return _dump(lk.news_item(a.url))


def _lk_contacts(lk: Lk, a: argparse.Namespace) -> str:
    people = lk.contacts()
    return _dump(people) if a.json else "\n".join(map(_person_line, people)) or "no contacts"


def _lk_staff(lk: Lk, a: argparse.Namespace) -> str:
    res = lk.staff(a.query, unit_id=a.unit, limit=a.limit, offset=a.offset)
    return _dump(res) if a.json else "\n".join([f"{res.total} people", *map(_person_line, res.items)])


def _lk_person(lk: Lk, a: argparse.Namespace) -> str:
    ref = a.who.strip()
    return _dump(lk.person(email=ref) if "@" in ref else lk.person(user_id=int(ref)))


def _lk_units(lk: Lk, a: argparse.Namespace) -> str:
    if a.search:
        found = lk.search_units(a.search)
    elif a.path is not None:
        found = lk.unit_tree(a.path)
    else:
        found = lk.units(a.parent)
    if a.json:
        return _dump(found)
    lines = []
    for u in found:
        lines.append(
            f"{u.id:>6}  {u.name}  ({u.staff or 0} people)" + (f"  in {' / '.join(u.parents)}" if u.parents else "")
        )
        lines += [f"         {c.id:>6}  {c.name}" for c in u.children]
    return "\n".join(lines)


def _lk_services(lk: Lk, a: argparse.Namespace) -> str:
    if a.search:
        found = lk.search_services(a.search, limit=a.limit)
    elif a.mine:
        found = lk.my_services()
    elif a.popular:
        found = lk.popular_services(a.popular, limit=a.limit)
    else:
        cat = lk.services(a.folder)
        if a.json:
            return _dump(cat)
        head = " / ".join(cat.breadcrumbs) or "catalog"
        return "\n".join([head, *map(_service_line, cat.items)])
    return _dump(found) if a.json else "\n".join(map(_service_line, found))


def _lk_form(lk: Lk, a: argparse.Namespace) -> str:
    form = lk.claim_form(a.service, a.type, all_fields=a.all)
    if a.json:
        return _dump(form)
    lines = [f"form {form.slug}, type {form.form_type or '-'}: {len(form.fields)} of {form.total_fields} fields"]
    if form.allowed is False or form.limit:
        lines.append(f"limit: {form.limit or 'the site does not take a new request now'}")
    for f in form.fields:
        flags = ", ".join(
            x
            for x in ("required" if f.required else "", "filled by the site" if f.prefilled else "", f.component or "")
            if x
        )
        lines.append(f"- {f.title} [{f.name}] ({flags})")
        lines += [f"    {o.value}" for o in f.options]
    lines.append(form.note or "")
    return "\n".join(lines).rstrip()


def _lk_faq(lk: Lk, a: argparse.Namespace) -> str:
    if a.search:
        found = lk.search_faq(a.search)
        return _dump(found) if a.json else "\n\n".join(f"Q: {x.question}\nA: {x.answer}" for x in found)
    res = lk.faq(a.category)
    if a.json:
        return _dump(res)
    lines = [f"{c.url:<16} {c.title}" for c in res.categories]
    lines += [f"Q: {x.question}\nA: {x.answer}\n" for x in res.items]
    return "\n".join(lines)


_LK_READS: dict[str, Callable[[Lk, argparse.Namespace], str]] = {
    "next": _lk_next,
    "unread": _lk_unread,
    "important": _lk_important,
    "announcements": _lk_announcements,
    "news-item": _lk_news_item,
    "contacts": _lk_contacts,
    "staff": _lk_staff,
    "person": _lk_person,
    "units": _lk_units,
    "services": _lk_services,
    "form": _lk_form,
    "faq": _lk_faq,
}


def _lk_act(lk: Lk, a: argparse.Namespace, dry: bool) -> LkWrite:
    cmd = a.lk_cmd
    if cmd == "mark-read":
        return lk.mark_notification_read(a.id, dry_run=dry)
    if cmd == "mark-announcement":
        return lk.mark_announcement_read(a.id, read=not a.unread, dry_run=dry)
    if cmd in ("add-contact", "remove-contact"):
        act = lk.add_contact if cmd == "add-contact" else lk.remove_contact
        return act(a.id, dry_run=dry)
    if cmd in ("add-service", "remove-service"):
        fav = lk.add_favorite_service if cmd == "add-service" else lk.remove_favorite_service
        return fav(a.id, dry_run=dry)
    text = Path(a.file).read_text() if a.file else a.text
    if not text:
        raise ValueError("give the text or --file")
    return lk.send_feedback(text, topic=a.topic, dry_run=dry)


_LK_WRITES = frozenset(
    {"mark-read", "mark-announcement", "add-contact", "remove-contact", "add-service", "remove-service", "feedback"}
)


def _lk_write(lk: Lk, a: argparse.Namespace) -> str:
    plan = _lk_act(lk, a, True)
    if a.json and a.dry_run:
        return _dump(plan)
    text = f"{plan.action}: {plan.target}"
    if plan.action == "feedback":
        text += f"\n---\n{plan.body.get('text')}\n---\nsigned: {plan.body.get('fio')} <{plan.body.get('email')}>"
    if a.dry_run:
        return f"dry run, nothing sent. {text}"
    if not a.yes:
        if not sys.stdin.isatty():
            sys.exit("refusing to change the personal cabinet without a terminal; pass --yes")
        if input(f"{text}\nSend this to lk.hse.ru? [y/N] ").strip().lower() not in ("y", "yes", "д", "да"):
            return "not sent"
    done = _lk_act(lk, a, False)
    return _dump(done) if a.json else f"sent. {text}" + (f"\n{done.note}" if done.note else "")


_COMMANDS: dict[str, Callable[[Lms, argparse.Namespace], str]] = {
    "login": _cmd_login,
    "courses": _cmd_courses,
    "course": _cmd_course,
    "deadlines": _cmd_deadlines,
    "module": _cmd_module,
    "grades": _cmd_grades,
    "quiz": _cmd_quiz,
    "forum": _cmd_forum,
    "download": _cmd_download,
    "submit": _cmd_submit,
    "sop": _cmd_sop,
    "desk": _cmd_desk,
    "lk": _cmd_lk,
}


# ------------------------------------------------------------- electives (courseselect.hse.ru)


def _el_login(el: Electives, a: argparse.Namespace) -> str:
    prompt: Callable[[str], str | None] | None = None
    if sys.stdin.isatty():

        def prompt(user: str) -> str | None:
            return getpass.getpass(f"Password for {user}: ")

    user = el.login(password_prompt=prompt)
    where = f"saved to {el.token_file}" if el.token_file else "kept in memory"
    return _dump(user) if a.json else f"OK: logged in via ADFS as {user.fio or user.email}; token {where}"


def _el_token(el: Electives, a: argparse.Namespace) -> str:
    raw = sys.stdin.readline() if a.stdin or not sys.stdin.isatty() else getpass.getpass("courseselect token: ")
    el.save_token(raw)
    user = el.user()
    return f"saved to {el.token_file}; token belongs to {user.fio or user.email or user.id}"


def _el_whoami(el: Electives, a: argparse.Namespace) -> str:
    u = el.user()
    return _dump(u) if a.json else f"{u.fio} <{u.email}>, student {u.student_id}"


def _el_ops(el: Electives, a: argparse.Namespace) -> str:
    res = el.operations()
    return _dump(res) if a.json else "\n".join(f"{o.id}  {o.name}" for o in res)


def _el_campaign(el: Electives, a: argparse.Namespace) -> str:
    c = el.campaign(a.op)
    return _dump(c) if a.json else f"campaign {c.campaign}, stage {c.stage}, wave {c.wave}, year {c.ed_year}"


def _el_courses(el: Electives, a: argparse.Namespace) -> str:
    res = el.courses(a.op)
    if a.json:
        return _dump(res)
    rows = [c for c in res.courses if c.status or a.all]
    lines = [f"stage {res.stage}, wave {res.wave}; {len(rows)} of {len(res.courses)} courses"]
    lines += [
        f"{c.status or '-':<24} {c.credits if c.credits is not None else '':>4}  {c.name or '?'}  [{c.id}]"
        for c in sorted(rows, key=lambda c: (c.status is None, c.name or ""))
    ]
    return "\n".join(lines)


def _el_catalog(el: Electives, a: argparse.Namespace) -> str:
    res = el.catalog(a.tab, a.op)
    if a.json:
        return _dump(res)
    rows = [c for c in res.courses if not a.module or a.module in c.modules]
    name = CATALOG_TABS.get(res.tab_id or 0, "")
    head = f"tab {res.tab_id}{f' ({name})' if name else ''}, stage {res.stage}, wave {res.wave}"
    lines = [f"{head}; {len(rows)} of {len(res.courses)} courses"]
    for c in sorted(rows, key=lambda c: (c.modules, c.name or "")):
        mods = ",".join(map(str, c.modules)) or "?"
        flags = "; ".join(
            x
            for x in (
                c.campus if c.campus and c.campus != "Москва" else "",
                "PAID" if c.paid else "",
                f"min grade {c.min_grade:g}" if c.min_grade else "",
                c.status or "",
            )
            if x
        )
        cr = f"{c.credits:g}" if c.credits is not None else "?"
        free = f"{c.places}" if c.places is not None else "?"
        lines.append(
            f"{cr:>3} cr  m{mods:<5} free {free:>3}  {c.name or '?'}{f'  ({flags})' if flags else ''}  [{c.id}]"
        )
    return "\n".join(lines)


def _el_minor(el: Electives, a: argparse.Namespace) -> str:
    if not a.slot:
        return _dump(el.minor_plan(a.op))
    res = el.minor(a.slot, a.op)
    if a.json:
        return _dump(res)
    lines = [f"minor slot {res.slot_id}: {len(res.courses)} courses"]
    for c in res.courses:
        free = f"{c.places}" if c.places is not None else "?"
        lines.append(f"free {free:>3}  {c.name or '?'}  [{c.id}]")
    return "\n".join(lines)


def _el_magolego(el: Electives, a: argparse.Namespace) -> str:
    res = el.magolego(a.slot, a.op)
    rows = [
        c
        for c in res.courses
        if (not a.module or a.module in c.modules)
        and (not a.free or (c.places or 0) > 0)
        and (not a.search or a.search.lower() in f"{c.name} {c.faculty}".lower())
    ]
    if a.json:
        return _dump(res.model_copy(update={"courses": rows}))
    lines = [f"МагоЛего, slot {res.slot_id}; {len(rows)} of {len(res.courses)} courses"]
    for c in sorted(rows, key=lambda c: (c.modules, c.name or ""))[: a.limit]:
        mods = ",".join(map(str, c.modules)) or "?"
        flags = "; ".join(
            x for x in (c.campus if c.campus and c.campus != "Москва" else "", "PAID" if c.paid else "") if x
        )
        cr = f"{c.credits:g}" if c.credits is not None else "?"
        free = f"{c.places}" if c.places is not None else "?"
        lines.append(
            f"{cr:>3} cr  m{mods:<5} free {free:>3}  {c.name or '?'}{f'  ({flags})' if flags else ''}  [{c.id}]"
        )
    if len(rows) > a.limit:
        lines.append(f"... {len(rows) - a.limit} more; narrow with --search/--module/--free or raise --limit")
    return "\n".join(lines)


def _el_plan(el: Electives, a: argparse.Namespace) -> str:
    res = el.study_plan(a.op)
    if a.json:
        return _dump(res)
    lines = []
    for s in res.sections:
        pad = "  " * max((s.level or 1) - 1, 0)
        cr = f"{s.credits:g}" if s.credits is not None else "?"
        if s.kind == "course":
            mods = f", modules {','.join(map(str, s.modules))}" if s.modules else ""
            free = f"; free {s.places}" if s.places is not None else ""
            lines.append(f"{pad}- {s.name} ({cr} cr.{mods}; {s.type or '?'}{free})  [{s.course_id}]")
        else:
            lines.append(f"{pad}{s.name} ({cr} cr.)")
    return "\n".join(lines)


def _el_history(el: Electives, a: argparse.Namespace) -> str:
    res = el.request_history(a.op)
    return _dump(res) if a.json or res else "no request status changes in this campaign"


def _el_schedule(el: Electives, a: argparse.Namespace) -> str:
    res = el.schedule(a.proposal_id, a.op)
    if a.json:
        return _dump(res)
    lines = []
    for c in res:
        lines.append(f"{c.name or c.course_id}  [{c.status or 'no request'}]")
        if not c.groups:
            lines.append("  no classes published")
        for g in c.groups:
            mark = "*" if g.mine else " "
            parts = (
                f"places {g.quota}" if g.quota is not None else "",
                f"in group {g.filled}" if g.filled is not None else "",
                f"waiting {g.waiting}" if g.waiting else "",
                g.status or "",
            )
            extra = "; ".join(x for x in parts if x)
            lines.append(f" {mark} {g.name or g.id} ({g.type or '?'}{'; ' + extra if extra else ''})")
            for k in g.classes if a.classes else []:
                when = f"{k.day:%a %d.%m.%Y}" if k.day else "?"
                lines.append(
                    f"      {when} {k.begin or '?'}-{k.end or '?'}  {k.kind or ''}  {k.room or ''}  {k.lecturer or ''}"
                )
            if not a.classes and g.classes:
                first, last = g.classes[0], g.classes[-1]
                slots = sorted({f"{k.day:%a} {k.begin}" for k in g.classes if k.day and k.begin})
                span = f"{first.day:%d.%m}-{last.day:%d.%m.%Y}" if first.day and last.day else "?"
                lines.append(f"      {len(g.classes)} classes, {span}: {', '.join(slots)}")
    return "\n".join(lines)


def _el_write(el: Electives, a: argparse.Namespace, act: Callable[[bool], ElectivesWrite]) -> str:
    plan = act(True)
    if a.json and a.dry_run:
        return _dump(plan)
    text = f"{plan.action}: " + "; ".join(plan.courses)
    if a.dry_run:
        return f"dry run, nothing sent. {text}\n{_dump(plan.requests)}"
    if not a.yes:
        if not sys.stdin.isatty():
            sys.exit("refusing to change course requests without a terminal; pass --yes")
        if input(f"{text}\nSend this to courseselect.hse.ru? [y/N] ").strip().lower() not in ("y", "yes", "д", "да"):
            return "not sent"
    done = act(False)
    return _dump(done) if a.json else f"sent. {text}\n{done.note or ''}".rstrip()


def _el_apply(el: Electives, a: argparse.Namespace) -> str:
    return _el_write(
        el,
        a,
        lambda dry: el.apply(
            a.course_ids,
            tab_id=getattr(a, "tab", None),
            minor_slot=getattr(a, "minor_slot", None),
            minor_parent=getattr(a, "minor_parent", None),
            op_id=a.op,
            dry_run=dry,
        ),
    )


def _el_choose(el: Electives, a: argparse.Namespace) -> str:
    return _el_write(el, a, lambda dry: el.choose_schedule(a.course_id, a.group or None, op_id=a.op, dry_run=dry))


def _el_withdraw(el: Electives, a: argparse.Namespace) -> str:
    return _el_write(el, a, lambda dry: el.withdraw(a.course_ids, op_id=a.op, dry_run=dry))


_EL_COMMANDS: dict[str, Callable[[Electives, argparse.Namespace], str]] = {
    "login": _el_login,
    "token": _el_token,
    "whoami": _el_whoami,
    "ops": _el_ops,
    "campaign": _el_campaign,
    "courses": _el_courses,
    "plan": _el_plan,
    "catalog": _el_catalog,
    "magolego": _el_magolego,
    "minor": _el_minor,
    "apply": _el_apply,
    "choose-schedule": _el_choose,
    "withdraw": _el_withdraw,
    "history": _el_history,
    "schedule": _el_schedule,
}


def build_electives_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="hse-lms electives", description="Course selection (courseselect.hse.ru / SmartWay)"
    )
    ap.add_argument("--host", help="courseselect.hse.ru (default) or smartway.hse.ru")
    ap.add_argument("--op", help="selection operation id, when you have several (see `ops`)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("login", help="log in via ADFS with the stored HSE password and save the token")
    p = sub.add_parser("token", help="save the `token` cookie copied from the browser (it lives about an hour)")
    p.add_argument("--stdin", action="store_true", help="read the token from stdin instead of prompting")
    sub.add_parser("whoami", help="check the token")
    sub.add_parser("ops", help="your selection operations (programme and year)")
    sub.add_parser("campaign", help="stage and wave of the campaign")
    p = sub.add_parser("courses", help="courses with your request status")
    p.add_argument("--all", action="store_true", help="also courses you have not requested")
    sub.add_parser("plan", help="your study plan: sections and courses")
    p = sub.add_parser("catalog", help="courses on offer in a catalog tab: факультативы (tab 3) by default")
    tabs = ", ".join(f"{k} = {v}" for k, v in CATALOG_TABS.items())
    p.add_argument("--tab", type=int, default=3, help=f"catalog tab id: {tabs}")
    p.add_argument("--module", type=int, choices=range(1, 5), help="only courses that run in this module")
    p = sub.add_parser("magolego", help="МагоЛего: courses of other master's programmes with free places")
    p.add_argument("--search", help="substring of the course or faculty name")
    p.add_argument("--module", type=int, choices=range(1, 5), help="only courses that run in this module")
    p.add_argument("--free", action="store_true", help="only courses with free places")
    p.add_argument("--limit", type=int, default=50, help="show at most this many (default 50)")
    p.add_argument("--slot", help="plan slot id, when the plan has several МагоЛего slots")
    p = sub.add_parser("minor", help="your minor: the minor plan, or the courses of a minor slot")
    p.add_argument("--slot", help="minor slot id from `minor` without arguments")
    for name, text in (
        ("apply", "apply for courses from `catalog`, `magolego` or `minor`"),
        ("withdraw", "withdraw course requests (the place is lost)"),
    ):
        p = sub.add_parser(name, help=text)
        p.add_argument("course_ids", nargs="+", help="course ids")
        if name == "apply":
            p.add_argument("--tab", type=int, help="look only in this catalog tab (default: all tabs and МагоЛего)")
            p.add_argument("--minor-slot", help="minor slot id (see `minor`), to apply for its courses")
            p.add_argument("--minor-parent", help="the minor slot's id_sp (see `minor`)")
        p.add_argument("--dry-run", action="store_true", help="only check and show what would be sent")
        p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p = sub.add_parser("choose-schedule", help="pick the study groups of a course you have a request for")
    p.add_argument("course_id")
    p.add_argument("--group", action="append", help="group id from `schedule`, one per type; repeat")
    p.add_argument("--dry-run", action="store_true", help="only check and show what would be sent")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    sub.add_parser("history", help="status changes of your requests")
    p = sub.add_parser("schedule", help="class schedule of one course or of all your courses")
    p.add_argument("proposal_id", nargs="?", help="course id from `courses`; omit for all")
    p.add_argument("--classes", action="store_true", help="list every class, not a summary per group")
    return ap


def electives_main(argv: Sequence[str]) -> None:
    a = build_electives_parser().parse_args(list(argv))
    try:
        el = Electives(host=a.host, op_id=a.op)
    except (LmsError, ValueError) as e:
        sys.exit(f"{type(e).__name__}: {e}")
    try:
        print(_EL_COMMANDS[a.cmd](el, a))
    except (LmsError, ValueError) as e:
        sys.exit(f"{type(e).__name__}: {e}")
    finally:
        el.close()


def _vkr_line(w: VkrWork) -> str:
    who = ", ".join(p.name for p in w.supervisors)
    grade = f" | {w.rating}" if w.rating is not None else ""
    return f"[{w.id}] {w.year or '?'} | {w.title} | {w.student or '?'} | {who or '?'} | {w.program or '?'}{grade}"


def _vkr_search(v: Vkr, a: argparse.Namespace) -> str:
    page = v.search(
        title=a.title,
        student=a.student,
        supervisor=a.supervisor,
        faculty=a.faculty,
        program=a.program,
        year=a.year,
        level=a.level,
        min_rating=a.min_rating,
        full_text=a.full_text,
        language=a.language,
        page=a.page,
    )
    if a.json:
        return _dump(page)
    head = f"{page.total} works, page {page.page} of {page.pages}"
    return "\n".join([head, *(_vkr_line(w) for w in page.works)])


def _vkr_work(v: Vkr, a: argparse.Namespace) -> str:
    w = v.work(a.work_id, lang="en" if a.en else None)
    if a.json:
        return _dump(w)
    rows = [
        w.title,
        f"student: {w.student or '?'}",
        f"supervisor: {', '.join(p.name for p in w.supervisors) or '?'}",
        f"{w.faculty or '?'} / {w.program or '?'} ({w.level or '?'}), {w.year or '?'}",
    ]
    if w.rating is not None:
        rows.append(f"grade: {w.rating}")
    rows.append(f"full text: {w.file_url or 'not published'}")
    rows.append(w.url)
    if w.abstract:
        rows += ["", w.abstract]
    return "\n".join(rows)


def _vkr_filters(v: Vkr, a: argparse.Namespace) -> str:
    f = v.filters()
    if a.json:
        return _dump(f)
    key = (a.search or "").casefold()
    rows = []
    for c in f.campuses:
        units = [o for o in c.faculties if key in o.title.casefold()] if key not in c.title.casefold() else c.faculties
        if units or key in c.title.casefold():
            rows.append(f"{c.title} [{c.id}]")
            rows += [f"  {o.title} [{o.value}]" for o in units]
    progs = [o for o in f.programs if key in o.title.casefold()]
    if progs:
        rows += ["", "programmes:", *(f"  {o.title} [{o.value}]" for o in progs)]
    if not key:
        rows += ["", f"years: {', '.join(map(str, f.years))}"]
    return "\n".join(rows) or "nothing matches"


def _vkr_suggest(v: Vkr, a: argparse.Namespace) -> str:
    items = v.suggest(a.kind, a.query)
    return _dump(items) if a.json else "\n".join(items)


def _vkr_download(v: Vkr, a: argparse.Namespace) -> str:
    return str(v.download(a.work_id, a.out))


_VKR_COMMANDS: dict[str, Callable[[Vkr, argparse.Namespace], str]] = {
    "search": _vkr_search,
    "work": _vkr_work,
    "filters": _vkr_filters,
    "suggest": _vkr_suggest,
    "download": _vkr_download,
}


def build_vkr_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="hse-lms vkr", description="Public catalog of HSE graduation theses (www.hse.ru/edu/vkr/), no login"
    )
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("search", help="search theses; filters combine, 10 per page")
    p.add_argument("--title", help="words of the title")
    p.add_argument("--student", help="author's name, any part")
    p.add_argument("--supervisor", help="supervisor's name, any part")
    p.add_argument("--faculty", help="campus or faculty: id from `filters` or its name")
    p.add_argument("--program", help="programme: p-value from `filters` or its name")
    p.add_argument("--year", type=int, help="year of the defence")
    p.add_argument("--level", choices=("bachelor", "master"))
    p.add_argument("--min-rating", type=int, choices=range(7, 11), help="grade this high or higher")
    p.add_argument("--full-text", action=argparse.BooleanOptionalAction, help="only with (or without) full text")
    p.add_argument("--language", choices=("ru", "en"), help="language of the work")
    p.add_argument("--page", type=int, default=1)
    p = sub.add_parser("work", help="one thesis with its abstract and full-text link")
    p.add_argument("work_id", type=int)
    p.add_argument("--en", action="store_true", help="English title and abstract, when there are")
    p = sub.add_parser("filters", help="campuses, faculties and programmes with their ids")
    p.add_argument("--search", help="only names containing this")
    p = sub.add_parser("suggest", help="names or titles the catalog knows")
    p.add_argument("kind", choices=("title", "student", "supervisor"))
    p.add_argument("query")
    p = sub.add_parser("download", help="save the published full text")
    p.add_argument("work_id", type=int)
    p.add_argument("-o", "--out", type=Path, default=Path.cwd())
    return ap


def vkr_main(argv: Sequence[str]) -> None:
    a = build_vkr_parser().parse_args(list(argv))
    with Vkr() as v:
        try:
            print(_VKR_COMMANDS[a.cmd](v, a))
        except (LmsError, ValueError) as e:
            sys.exit(f"{type(e).__name__}: {e}")


def _ruz_line(x: RuzLesson) -> str:
    room = "online" if x.online and not x.auditorium else (x.auditorium or "-")
    who = ", ".join(p.name for p in x.lecturers)
    return f"{x.day:%a %d.%m} {x.begin}-{x.end} | {room:<8} | {x.kind or '':<14.14} | {x.discipline} | {who or '-'}"


def _ruz_programs(r: Ruz, a: argparse.Namespace) -> str:
    found = r.programs(a.query, level=a.level, limit=a.limit)
    if a.json:
        return _dump(found)
    rows = [f"{p.title} | {p.level or '?'} | {p.campus or '?'} | {p.form or '?'} | {p.url}" for p in found]
    return "\n".join(rows) or "nothing found"


def _ruz_program(r: Ruz, a: argparse.Namespace) -> str:
    tt = r.program(a.url)
    if a.json:
        return _dump(tt)
    rows = [f"{tt.title} ({tt.campus or '?'})", tt.url]
    for c in tt.courses:
        rows += ["", f"{c.course}:", *(f"  {g.name} [{g.id}]" for g in c.groups)]
    if tt.pairs:
        rows += ["", "pairs: " + ", ".join(f"{p.number} {p.begin}-{p.end}" for p in tt.pairs)]
    return "\n".join(rows)


def _ruz_teachers(r: Ruz, a: argparse.Namespace) -> str:
    found = r.teachers(a.query, limit=a.limit)
    if a.json:
        return _dump(found)
    return "\n".join(f"[{t.person_id}] {t.name} | {'; '.join(t.positions) or '-'}" for t in found) or "nothing found"


def _ruz_schedule(r: Ruz, a: argparse.Namespace) -> str:
    lessons = r.schedule(a.kind, a.id, date.fromisoformat(a.start) if a.start else None, a.days)
    if a.json:
        return _dump(lessons)
    return "\n".join(_ruz_line(x) for x in lessons) or "no lessons in this period"


_RUZ_COMMANDS: dict[str, Callable[[Ruz, argparse.Namespace], str]] = {
    "programs": _ruz_programs,
    "program": _ruz_program,
    "teachers": _ruz_teachers,
    "schedule": _ruz_schedule,
}


def build_ruz_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="hse-lms ruz", description="Public HSE class timetable (RUZ) of any group or teacher, no login"
    )
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--en", action="store_true", help="English names where the site has them")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("programs", help="find a degree programme and its site")
    p.add_argument("query", help="words of the programme name")
    p.add_argument("--level", choices=("bachelor", "master"))
    p.add_argument("--limit", type=int, default=20)
    p = sub.add_parser("program", help="study groups of a programme with their timetable ids")
    p.add_argument("url", help="programme site, e.g. https://www.hse.ru/ba/ami/")
    p = sub.add_parser("teachers", help="find a teacher: staff page id for `schedule person`")
    p.add_argument("query", help="at least 3 letters of the name")
    p.add_argument("--limit", type=int, default=10)
    p = sub.add_parser("schedule", help="lessons of a group or a teacher")
    p.add_argument("kind", choices=("group", "lecturer", "person"), help="person = staff page id from `teachers`")
    p.add_argument("id", type=int)
    p.add_argument("--from", dest="start", help="first day, YYYY-MM-DD (default today)")
    p.add_argument("--days", type=int, default=7, help="how many days, at most 366")
    return ap


def ruz_main(argv: Sequence[str]) -> None:
    a = build_ruz_parser().parse_args(list(argv))
    with Ruz(lang="en" if a.en else "ru") as r:
        try:
            print(_RUZ_COMMANDS[a.cmd](r, a))
        except (LmsError, ValueError) as e:
            sys.exit(f"{type(e).__name__}: {e}")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="hse-lms", description="HSE SmartLMS and other HSE systems from the terminal")
    ap.add_argument(
        "--cookie", default=os.environ.get("HSE_LMS_COOKIE"), help="MoodleSession cookie (or HSE_LMS_COOKIE)"
    )
    ap.add_argument("--no-session-file", action="store_true", help="do not read or write the saved session")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("login", help="check the session and log in again if needed")
    p.add_argument("--setup", action="store_true", help="save login and password (keyring or credentials.json)")
    p.add_argument("--no-password", action="store_true", help="only a live session or SSO, never the password")
    p = sub.add_parser("courses", help="your courses")
    p.add_argument("--classification", default="inprogress", help="inprogress|all|future|past|favourites|hidden")
    p = sub.add_parser("course", help="sections and modules of a course")
    p.add_argument("course_id", type=int)
    p.add_argument("--text", action="store_true", help="include label texts and section summaries")
    p = sub.add_parser("deadlines", help="due dates across all courses")
    p.add_argument("--back", type=int, default=0, help="days back")
    p.add_argument("--ahead", type=int, default=60, help="days ahead")
    p = sub.add_parser("module", help="one activity: description, dates, files, submission status")
    p.add_argument("cmid", type=int)
    p.add_argument("--type", help="assign|quiz|page|url|folder|resource|forum")
    p = sub.add_parser("grades", help="your grade report for a course")
    p.add_argument("course_id", type=int)
    p = sub.add_parser("quiz", help="your attempts at a quiz; --review shows a finished one with answers")
    p.add_argument("cmid", type=int)
    p.add_argument("--review", action="store_true", help="questions and answers of the latest reviewable attempt")
    p.add_argument("--attempt", type=int, help="review this attempt id")
    p = sub.add_parser("forum", help="latest discussions of a forum")
    p.add_argument("cmid", type=int)
    p.add_argument("--limit", type=int, default=5)
    p = sub.add_parser("download", help="save a course file")
    p.add_argument("target", help="pluginfile.php URL or resource cmid")
    p.add_argument("-o", "--out", type=Path, default=Path.cwd())
    p = sub.add_parser("submit", help="upload files as your submission (asks for confirmation)")
    p.add_argument("cmid", type=int)
    p.add_argument("files", nargs="+", type=Path)
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.add_argument("--replace", action="store_true", help="replace files already submitted")
    p = sub.add_parser("sop", help="student evaluation of teaching (СОП) on lms.hse.ru")
    sop = p.add_subparsers(dest="sop_cmd", required=True)
    sop.add_parser("list", help="rounds and their status")
    q = sop.add_parser("form", help="questions of an open questionnaire")
    q.add_argument("event_id", type=int)
    q = sop.add_parser("submit", help="send your answers (asks for confirmation)")
    q.add_argument("event_id", type=int)
    q.add_argument("answers", type=Path, help="JSON file {question name: option value or label | text}")
    q.add_argument("--partial", action="store_true", help="allow unanswered choice questions")
    q.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p = sub.add_parser("desk", help="your requests on the HSE service desk (pmo.hse.ru)")
    desk = p.add_subparsers(dest="desk_cmd", required=True)
    q = desk.add_parser("requests", help="your requests")
    q.add_argument("--status", default="ALL_REQUESTS", help="OPEN_REQUESTS|CLOSED_REQUESTS|ALL_REQUESTS")
    q.add_argument("--search", help="text in the summary")
    q.add_argument("--limit", type=int, default=100)
    q = desk.add_parser("request", help="one request with comments")
    q.add_argument("key", help="e.g. ITSUPP-123")
    desk.add_parser("desks", help="service desks (portals)")
    q = desk.add_parser("types", help="request types of a service desk")
    q.add_argument("service_desk_id", type=int)
    q.add_argument("--search")
    q = desk.add_parser("fields", help="fields of a request form")
    q.add_argument("service_desk_id", type=int)
    q.add_argument("request_type_id", type=int)
    for name, text in (("transitions", "status changes you may make (e.g. cancel)"), ("approvals", "approval steps")):
        q = desk.add_parser(name, help=f"{text} of a request")
        q.add_argument("key")
    writes: list[argparse.ArgumentParser] = []
    q = desk.add_parser("create", help="file a new request from a form (asks for confirmation)")
    writes.append(q)
    q.add_argument("service_desk_id", type=int)
    q.add_argument("request_type_id", type=int)
    q.add_argument("--field", action="append", metavar="NAME=VALUE", help="field id or name and value; repeat")
    q.add_argument("--values", metavar="FILE", help="JSON file {field id or name: value}")
    q.add_argument("--file", action="append", type=Path, help="file to attach; repeat")
    q = desk.add_parser("comment", help="add a public comment to a request (asks for confirmation)")
    writes.append(q)
    q.add_argument("key")
    q.add_argument("text")
    q = desk.add_parser("attach", help="attach files to a request (asks for confirmation)")
    writes.append(q)
    q.add_argument("key")
    q.add_argument("files", nargs="+", type=Path)
    q.add_argument("--comment")
    q = desk.add_parser("transition", help="change the status of your request, e.g. cancel it (asks)")
    writes.append(q)
    q.add_argument("key")
    q.add_argument("transition", help="id or name from `desk transitions`")
    q.add_argument("--comment")
    for name in ("approve", "decline"):
        q = desk.add_parser(name, help=f"{name} an approval step where you are an approver (asks)")
        writes.append(q)
        q.add_argument("key")
        q.add_argument("approval_id")
        q.add_argument("--comment")
    for q in writes:
        q.add_argument("--dry-run", action="store_true", help="only check and show what would be sent")
        q.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p = sub.add_parser("lk", help="your personal cabinet on lk.hse.ru: timetable, requests, services, people")
    lk = p.add_subparsers(dest="lk_cmd", required=True)
    lk.add_parser("profile", help="name, roles and study programmes")
    q = lk.add_parser("schedule", help="timetable")
    q.add_argument("--from", dest="start", help="first day, YYYY-MM-DD (default today)")
    q.add_argument("--days", type=int, default=7, help="how many days, at most 62")
    lk.add_parser("grants", help="scholarships in force")
    q = lk.add_parser("notifications", help="notifications")
    q.add_argument("--unread", action="store_true")
    q.add_argument("--limit", type=int, default=20)
    q = lk.add_parser("news", help="news picked for you")
    q.add_argument("--limit", type=int, default=15)
    q = lk.add_parser("claims", help="your requests in all HSE back offices")
    q.add_argument("--limit", type=int, default=100)
    q = lk.add_parser("tasks", help="BPM tasks assigned to you")
    q.add_argument("--limit", type=int, default=100)
    q = lk.add_parser("sections", help="pages of the cabinet available to you")
    q.add_argument("--all", action="store_true", help="include the continuing-education marketplace")
    lk.add_parser("next", help="classes of the nearest day with classes")
    lk.add_parser("unread", help="number of unread notifications")
    lk.add_parser("important", help="important unread notifications")
    q = lk.add_parser("announcements", help="announcements for you")
    q.add_argument("--unread", action="store_true")
    q.add_argument("--limit", type=int, default=20)
    q = lk.add_parser("news-item", help="full text of a news item published in the cabinet")
    q.add_argument("url", help="its url from `news`")
    lk.add_parser("contacts", help="people in your contacts")
    q = lk.add_parser("staff", help="find employees by name or list a unit's staff")
    q.add_argument("query", nargs="?")
    q.add_argument("--unit", type=int, help="unit id from `units`")
    q.add_argument("--limit", type=int, default=10)
    q.add_argument("--offset", type=int, default=0)
    q = lk.add_parser("person", help="an employee's card")
    q.add_argument("who", help="user id from `staff`, or a work e-mail")
    q = lk.add_parser("units", help="units of the university")
    q.add_argument("--parent", type=int, help="units inside this one; top level without it")
    q.add_argument("--search", help="units whose name matches")
    q.add_argument("--path", type=int, metavar="UNIT_ID", help="the way from the top down to this unit")
    q = lk.add_parser("services", help="the service catalog")
    q.add_argument("folder", nargs="?", help="a folder's `folder` value; the top without it")
    q.add_argument("--search", help="find services by words")
    q.add_argument("--mine", action="store_true", help="your favourite services")
    q.add_argument("--popular", choices=("global", "personal"), help="services opened most")
    q.add_argument("--limit", type=int, default=20)
    q = lk.add_parser("form", help="fields of a request form (nothing is sent)")
    q.add_argument("service", help="form_slug of a service or its url /student-service/<slug>?components=<type>")
    q.add_argument("--type", help="request type inside the form (components)")
    q.add_argument("--all", action="store_true", help="every field of the form, not only those of the type")
    q = lk.add_parser("faq", help="help articles")
    q.add_argument("category", nargs="?", help="category url; the list of categories without it")
    q.add_argument("--search", help="find questions by words")
    for name, text in (
        ("mark-read", "mark a notification as read"),
        ("mark-announcement", "mark an announcement as read"),
        ("add-contact", "add an employee to your contacts"),
        ("remove-contact", "remove a person from your contacts"),
        ("add-service", "add a catalog service to your favourites"),
        ("remove-service", "remove a service from your favourites"),
        ("feedback", "send a question or a bug report to the cabinet team"),
    ):
        q = lk.add_parser(name, help=text)
        if name == "feedback":
            q.add_argument("text", nargs="?")
            q.add_argument("--file", type=Path, help="read the text from a file")
            q.add_argument("--topic", choices=("elk", "postgraduate"), default="elk")
        else:
            q.add_argument("id", type=int)
        if name == "mark-announcement":
            q.add_argument("--unread", action="store_true", help="mark it unread again")
        q.add_argument("--dry-run", action="store_true", help="only show what would be sent")
        q.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    sub.add_parser("electives", help="course selection, courseselect.hse.ru (see `electives -h`)", add_help=False)
    sub.add_parser("vkr", help="public catalog of graduation theses, www.hse.ru/edu/vkr (see `vkr -h`)", add_help=False)
    sub.add_parser(
        "ruz", help="public class timetable of any group or teacher, no login (see `ruz -h`)", add_help=False
    )
    sub.add_parser("mcp", help="run the MCP server (same as hse-lms-mcp)", add_help=False)
    return ap


def main(argv: Sequence[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if args[:1] == ["mcp"]:
        from .mcp_server import run  # noqa: PLC0415 - keep the CLI start fast

        run(args[1:])
        return
    if args[:1] == ["electives"]:
        electives_main(args[1:])
        return
    if args[:1] == ["vkr"]:
        vkr_main(args[1:])
        return
    if args[:1] == ["ruz"]:
        ruz_main(args[1:])
        return
    a = build_parser().parse_args(args)
    lms = Lms(
        cookie=a.cookie,
        session_file=None if a.no_session_file else True,
        allow_password=not getattr(a, "no_password", False),
        allow_write=a.cmd == "submit",
    )
    try:
        print(_COMMANDS[a.cmd](lms, a))
    except (LmsError, ValueError, TypeError) as e:
        sys.exit(f"{type(e).__name__}: {e}")
    finally:
        lms.close()


if __name__ == "__main__":
    main()
