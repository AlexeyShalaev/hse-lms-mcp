"""An in-memory edu.hse.ru + saml.hse.ru for unit tests. All names and ids are made up."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx

from hse_lms import Lms

PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
MY = '<html><script>M.cfg = {"sesskey":"SK","userId":7};</script></html>'
KC_LOGIN = (
    '<html><title>Sign in</title><form id="kc-form-login" '
    'action="https://saml.hse.ru/realms/hse/login-actions/authenticate?x=1" method="post"></form></html>'
)
KC_ERROR = KC_LOGIN.replace("</form>", '</form><span id="input-error">Invalid username or password.</span>')
FORM_POST = (
    '<html><form method="post" action="https://edu.hse.ru/auth/oidckc/">'
    '<input name="code" value="c"><input name="state" value="s"></form></html>'
)
COURSE_STATE = {
    "course": {"id": 10},
    "section": [
        {"id": "501", "number": 1, "title": "Week 1", "cmlist": ["104", "105"], "visible": True},
        {"id": "500", "number": 0, "title": "General", "cmlist": ["101", "102", "103", "106"], "visible": True},
    ],
    "cm": [
        {
            "id": "101",
            "name": "Announcements",
            "module": "forum",
            "url": "https://edu.hse.ru/mod/forum/view.php?id=101",
            "uservisible": True,
        },
        {
            "id": "102",
            "name": "Homework 1",
            "module": "assign",
            "url": "https://edu.hse.ru/mod/assign/view.php?id=102",
            "uservisible": True,
        },
        {"id": "103", "name": "Hidden", "module": "page", "uservisible": False},
        {
            "id": "104",
            "name": "Slides",
            "plugin": "mod_resource",
            "url": "https://edu.hse.ru/mod/resource/view.php?id=104",
            "uservisible": True,
        },
        {"id": "105", "name": "label", "module": "label", "url": "https://edu.hse.ru/undefined", "uservisible": True},
        {
            "id": "106",
            "name": "Syllabus",
            "module": "page",
            "url": "https://edu.hse.ru/mod/page/view.php?id=106",
            "uservisible": True,
            "hascmrestrictions": True,
        },
    ],
}
COURSE_PAGE = """<ul><li id="section-1" class="section" data-number="1"><div class="summarytext">Read chapter 1</div>
<ul><li id="module-105" class="activity label"><div class="no-overflow"><p>Welcome to the course</p></div></li></ul>
</li></ul>"""
ASSIGN_EMPTY = """<div role="main"><h1>Homework 1</h1>
<div data-region="activity-dates"><div>Due: Monday, 8 December 2026, 21:00</div></div>
<div class="activity-description"><p>Upload a PDF.</p></div>
<table class="submissionstatustable"><tr><th>Submission status</th>
<td class="submissionstatusnew">No attempt</td></tr></table>
<form action="https://edu.hse.ru/mod/assign/view.php"><input type="hidden" name="action" value="editsubmission"></form>
</div>"""
EDIT_FORM = """<form class="mform" action="https://edu.hse.ru/mod/assign/view.php" method="post">
<input type="hidden" name="id" value="102"><input type="hidden" name="sesskey" value="SK">
<input type="hidden" name="action" value="savesubmission"><input type="hidden" name="files_filemanager" value="999">
</form><script>M.form_filemanager.init(Y, {"maxfiles":"2","maxbytes":1000,"areamaxbytes":-1,
"accepted_types":[".pdf"],"client_id":"cid","context":{"id":77},"defaultlicense":"unknown",
"filepicker":{"repositories":{"4":{"id":"4","type":"recent"},"5":{"id":"5","type":"upload"}}}});</script>"""
GRADES = """<table class="user-grade"><tr><th class="level2 column-itemname">
<span class="text-uppercase">Assignment</span>
<div class="rowtitle"><a href="/mod/assign/view.php?id=102">Homework 1</a></div>
</th><td class="column-grade"><div><div>9,00</div><div class="action-menu">
<a href="#"><span>Grade analysis</span></a></div></div></td><td class="column-range">0-10</td></tr></table>"""
FORUM = """<a href="https://edu.hse.ru/mod/forum/discuss.php?d=1">First news</a>
<a href="https://edu.hse.ru/mod/forum/discuss.php?d=1">1 reply</a>
<a href="https://edu.hse.ru/mod/forum/discuss.php?d=2">Second</a>"""
DISCUSSION = """<article class="forum-post-container"><header><a href="/user/view.php?id=1">Teacher</a>
<time datetime="2026-11-25T12:30:54+03:00">25 Nov</time></header>
<div class="post-content-container">
<p>See <a href="https://edu.hse.ru/pluginfile.php/9/mod_forum/attachment/1/plan.pdf">plan</a></p></div></article>"""

QUIZ_VIEW = """<div role="main"><h1>Quiz</h1><div class="quizinfo">Attempts allowed: 3</div><ul>
<li><div class="card"><h4 class="card-title">Attempt 3</h4><table class="quizreviewsummary">
<tr><th>Status</th><td>Finished</td></tr></table><div><span class="noreviewmessage">Not permitted</span></div></div>
</li>
<li><div class="card"><h4 class="card-title">Attempt 2</h4><table class="quizreviewsummary">
<tr><th>Status</th><td>Finished</td></tr><tr><th>Grade</th><td><b>7.50</b> out of 10.00 (<b>75</b>%)</td></tr></table>
<a href="https://edu.hse.ru/mod/quiz/review.php?attempt=902&amp;cmid=107">Review</a></div></li>
<li><div class="card"><h4 class="card-title">Attempt 1</h4><table class="quizreviewsummary">
<tr><th>Status</th><td>Finished</td></tr></table>
<a href="https://edu.hse.ru/mod/quiz/review.php?attempt=901&amp;cmid=107">Review</a></div></li></ul></div>"""
_IMG = "https://edu.hse.ru/pluginfile.php/9/question"
QUIZ_REVIEW = f"""<h1>Quiz</h1><div role="main"><table class="quizreviewsummary">
<tr><th>Marks</th><td>3.00/4.00</td></tr></table><div class="overallfeedback">Good work</div>
<div class="que multichoice deferredfeedback partiallycorrect" id="question-1-1"><div class="info">
<h3 class="no">Question <span class="qno">1</span></h3><div class="grade">Mark 0.50 out of 1.00</div>
<div class="questionflag"><input type="checkbox" name="q1:1_:flagged" value="1"></div></div>
<div class="content"><div class="formulation"><h4 class="accesshide">Question text</h4>
<div class="qtext"><p>Pick the enabled transitions.</p><img src="{_IMG}/net.png"></div><div class="answer">
<div class="r0 correct"><input type="checkbox" checked="checked" aria-labelledby="l0"><div id="l0"><p>t1</p></div></div>
<div class="r1 incorrect"><input type="checkbox" checked="checked" aria-labelledby="l1"><div id="l1"><p>t2</p></div>
</div>
<div class="r0"><input type="checkbox" aria-labelledby="l2"><div id="l2"><img src="{_IMG}/t3.png"></div></div></div>
</div>
<div class="outcome"><div class="feedback"><div class="specificfeedback">Partially correct.</div>
<div class="rightanswer">The correct answers are: t1, t3</div></div></div></div></div>
<div class="que truefalse deferredfeedback correct"><div class="info"><span class="qno">2</span></div>
<div class="formulation"><div class="qtext">Is it sound?</div><div class="answer">
<div class="r0 correct"><input type="radio" id="a1" value="1" checked><label for="a1">True</label></div>
<div class="r1"><input type="radio" id="a0" value="0"><label for="a0">False</label></div>
<div class="clear"><input type="radio" id="a-1" value="-1"><label for="a-1">Clear my choice</label></div></div></div>
</div>
<div class="que essay manualgraded complete"><div class="info"><span class="qno">3</span></div>
<div class="formulation"><div class="qtext">Explain.</div><div class="ablock"><div class="answer">
<div class="qtype_essay_response readonly"><p>Because of the invariant.</p></div></div>
<div class="attachments"><a href="{_IMG}/response_attachments/1/proof.pdf">proof.pdf</a></div></div></div>
<div class="comment"><h4 class="accesshide">Comments</h4>Comment: <p>Well done</p></div></div>
<div class="que essay manualgraded notanswered"><div class="info"><span class="qno">4</span></div>
<div class="formulation"><div class="qtext">Draw.</div><div class="answer"><div class="qtype_essay_response"></div>
</div></div>
<div class="comment"><h4 class="accesshide">Comments</h4>Comment: </div></div>
<div class="que match deferredfeedback correct"><div class="info"><span class="qno">5</span></div>
<div class="formulation"><div class="qtext">Match.</div><table class="answer"><tr><td class="text">P</td>
<td class="control correct"><select><option value="0">Choose...</option><option value="2" selected>place</option>
</select>
</td></tr></table></div></div>
<div class="que multianswer deferredfeedback incorrect"><div class="info"><span class="qno">6</span></div>
<div class="formulation"><p>2 + 2 = <input type="text" value="5" class="form-control incorrect">, 3 + 3 =
<select><option value="" selected>&nbsp;</option><option value="1">6</option></select></p></div></div></div>"""


@dataclass
class FakeLms:
    """Switchable server-side state; records every request in ``log``."""

    moodle_alive: bool = True
    sso_alive: bool = False
    password: str = "right"
    submitted: dict[str, bytes] = field(default_factory=dict)
    uploads: dict[str, bytes] = field(default_factory=dict)
    draft: dict[str, bytes] = field(default_factory=dict)
    draft_extra: dict[str, bytes] = field(default_factory=dict)
    ignore_delete: bool = False
    truncate_first: int = 0
    expire_after_first_ajax: bool = False
    upload_reply: dict[str, Any] | None = None
    save_status: int = 303
    corrupt_on_download: bool = False
    quiz_page: str = QUIZ_VIEW
    review_redirect: str | None = None
    password_posts: int = 0
    ajax_calls: int = 0
    log: list[tuple[str, str, str]] = field(default_factory=list)

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        self.log.append((req.method, host, path))
        handler = ROUTES.get((host, path))
        if handler is None:
            if path.startswith("/pluginfile.php/"):
                return self.pluginfile(req)
            return httpx.Response(404)
        return handler(self, req)

    # ---------------------------------------------------------------- login

    def my(self, req: httpx.Request) -> httpx.Response:
        if self.moodle_alive:
            return httpx.Response(200, text=MY)
        return redirect("https://edu.hse.ru/login/index.php")

    def oidc(self, req: httpx.Request) -> httpx.Response:
        if req.method == "GET":
            return redirect("https://saml.hse.ru/realms/hse/protocol/openid-connect/auth")
        self.moodle_alive = True
        return httpx.Response(
            303, headers={"location": "https://edu.hse.ru/my/", "set-cookie": "MoodleSession=new; path=/"}
        )

    def keycloak(self, req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=FORM_POST if self.sso_alive else KC_LOGIN)

    def authenticate(self, req: httpx.Request) -> httpx.Response:
        self.password_posts += 1
        form = parse_qs(req.content.decode())
        if form.get("password") == [self.password]:
            self.sso_alive = True
            return httpx.Response(200, text=FORM_POST)
        return httpx.Response(200, text=KC_ERROR)

    # ----------------------------------------------------------------- ajax

    def ajax(self, req: httpx.Request) -> httpx.Response:
        if not self.moodle_alive:
            return httpx.Response(200, json=[{"error": True, "exception": {"errorcode": "servicerequireslogin"}}])
        self.ajax_calls += 1
        if self.expire_after_first_ajax and self.ajax_calls == 1:
            self.moodle_alive = False
            return httpx.Response(200, json=[{"error": True, "exception": {"errorcode": "invalidsesskey"}}])
        call = json.loads(req.content)[0]
        method, args = call["methodname"], call["args"]
        data: Any
        if method == "core_course_get_enrolled_courses_by_timeline_classification":
            pages = {0: ([course(10, "Systems Analysis")], 12), 12: ([course(11, "Architecture")], 24), 24: ([], 24)}
            items, nxt = pages[args["offset"]]
            data = {"courses": items, "nextoffset": nxt}
        elif method == "core_courseformat_get_state":
            data = json.dumps(COURSE_STATE)
        elif method == "core_calendar_get_action_events_by_timesort":
            data = {"events": [event(102, "Homework 1 is due"), event(None, "Course event")]}
        elif method == "core_course_get_course_module":
            return httpx.Response(200, json=[{"error": True, "exception": {"errorcode": "servicenotavailable"}}])
        else:
            return httpx.Response(200, json=[{"error": True, "exception": {"errorcode": "x", "message": "boom"}}])
        return httpx.Response(200, json=[{"error": False, "data": data}])

    # ---------------------------------------------------------------- pages

    def course_page(self, req: httpx.Request) -> httpx.Response:
        return html(COURSE_PAGE)

    def assign(self, req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            if self.save_status != 303:
                return html('<div class="alert-danger">Required</div>', self.save_status)
            self.submitted = dict(self.draft)
            return redirect("https://edu.hse.ru/mod/assign/view.php?id=102")
        if req.url.params.get("action") == "editsubmission":
            self.draft = {**self.submitted, **self.draft_extra}
            return html(EDIT_FORM)
        if not self.submitted:
            return html(ASSIGN_EMPTY)
        links = "".join(
            f'<a href="https://edu.hse.ru/pluginfile.php/5/assignsubmission_file/submission_files/1/{n}">{n}</a>'
            for n in self.submitted
        )
        table = (
            '<table class="submissionstatustable"><tr><th>Submission status</th>'
            f'<td class="submissionstatussubmitted">Submitted</td></tr><tr><th>Files</th><td>{links}</td></tr></table>'
        )
        return html(f'<div role="main"><h1>Homework 1</h1>{table}</div>')

    def upload(self, req: httpx.Request) -> httpx.Response:
        if self.upload_reply is not None:
            return httpx.Response(200, json=self.upload_reply)
        body = req.content
        name = body.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
        start = body.index(b"\r\n\r\n", body.index(b'name="repo_upload_file"')) + 4
        if name in self.draft:
            return httpx.Response(200, json={"event": "fileexists", "newfile": {"filename": name}})
        self.uploads[name] = self.draft[name] = body[start : body.index(b"\r\n--", start)]
        return httpx.Response(200, json={"url": f"https://edu.hse.ru/draft/{name}", "file": name})

    def draftfiles(self, req: httpx.Request) -> httpx.Response:
        form = parse_qs(req.content.decode())
        if req.url.params.get("action") == "delete" and not self.ignore_delete:
            self.draft.pop(form["filename"][0], None)
            return httpx.Response(200, json={"filepath": "/"})
        return httpx.Response(200, json={"list": [{"filename": n} for n in self.draft]})

    def pluginfile(self, req: httpx.Request) -> httpx.Response:
        name = req.url.path.rsplit("/", 1)[-1]
        if "assignsubmission_file" in req.url.path:
            content = self.submitted.get(name, b"")
            if self.corrupt_on_download:
                content += b"x"
            return httpx.Response(200, content=content, headers={"content-type": "application/pdf"})
        if self.truncate_first > 0:
            self.truncate_first -= 1
            return httpx.Response(200, content=PDF[:10], headers={"content-type": "application/pdf"})
        headers = {"content-type": "application/pdf", "content-disposition": f'attachment; filename="../{name}"'}
        return httpx.Response(200, content=PDF, headers=headers)

    def resource(self, req: httpx.Request) -> httpx.Response:
        return redirect("https://edu.hse.ru/pluginfile.php/3/mod_resource/content/1/slides.pdf")

    def url_module(self, req: httpx.Request) -> httpx.Response:
        return redirect("https://example.org/sheet")

    def page(self, req: httpx.Request) -> httpx.Response:
        return html('<div role="main"><h1>Syllabus</h1><div class="box generalbox"><p>Ten weeks.</p></div></div>')

    def quiz(self, req: httpx.Request) -> httpx.Response:
        return html(self.quiz_page)

    def quiz_review(self, req: httpx.Request) -> httpx.Response:
        if self.review_redirect:
            return redirect(self.review_redirect)
        return html(QUIZ_REVIEW)

    def folder(self, req: httpx.Request) -> httpx.Response:
        return html(
            '<div role="main"><h1>Materials</h1>'
            '<a href="https://edu.hse.ru/pluginfile.php/4/mod_folder/content/0/a.pdf">a</a>'
            '<a href="https://edu.hse.ru/pluginfile.php/4/mod_folder/content/0/b.pdf">b</a></div>'
        )

    def forum(self, req: httpx.Request) -> httpx.Response:
        return html(FORUM)

    def discuss(self, req: httpx.Request) -> httpx.Response:
        return html(DISCUSSION)

    def grades(self, req: httpx.Request) -> httpx.Response:
        return html(GRADES)

    def evil(self, req: httpx.Request) -> httpx.Response:
        return redirect("http://edu.hse.ru:8080/my/")


ROUTES: dict[tuple[str, str], Callable[[FakeLms, httpx.Request], httpx.Response]] = {
    ("edu.hse.ru", "/my/"): FakeLms.my,
    ("edu.hse.ru", "/auth/oidckc/"): FakeLms.oidc,
    ("saml.hse.ru", "/realms/hse/protocol/openid-connect/auth"): FakeLms.keycloak,
    ("saml.hse.ru", "/realms/hse/login-actions/authenticate"): FakeLms.authenticate,
    ("edu.hse.ru", "/lib/ajax/service.php"): FakeLms.ajax,
    ("edu.hse.ru", "/course/view.php"): FakeLms.course_page,
    ("edu.hse.ru", "/mod/assign/view.php"): FakeLms.assign,
    ("edu.hse.ru", "/repository/repository_ajax.php"): FakeLms.upload,
    ("edu.hse.ru", "/repository/draftfiles_ajax.php"): FakeLms.draftfiles,
    ("edu.hse.ru", "/mod/resource/view.php"): FakeLms.resource,
    ("edu.hse.ru", "/mod/url/view.php"): FakeLms.url_module,
    ("edu.hse.ru", "/mod/page/view.php"): FakeLms.page,
    ("edu.hse.ru", "/mod/quiz/view.php"): FakeLms.quiz,
    ("edu.hse.ru", "/mod/quiz/review.php"): FakeLms.quiz_review,
    ("edu.hse.ru", "/mod/folder/view.php"): FakeLms.folder,
    ("edu.hse.ru", "/mod/forum/view.php"): FakeLms.forum,
    ("edu.hse.ru", "/mod/forum/discuss.php"): FakeLms.discuss,
    ("edu.hse.ru", "/grade/report/user/index.php"): FakeLms.grades,
    ("edu.hse.ru", "/evil"): FakeLms.evil,
}


def html(body: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, text=body, headers={"content-type": "text/html; charset=utf-8"})


def redirect(location: str) -> httpx.Response:
    return httpx.Response(303, headers={"location": location})


def course(cid: int, name: str) -> dict[str, Any]:
    return {
        "id": cid,
        "fullname": name,
        "shortname": name[:4],
        "coursecategory": "CS",
        "hasprogress": True,
        "progress": 50,
        "startdate": 1790000000,
        "enddate": 0,
        "viewurl": f"https://edu.hse.ru/course/view.php?id={cid}",
    }


def event(cmid: int | None, name: str) -> dict[str, Any]:
    url = f"https://edu.hse.ru/mod/assign/view.php?id={cmid}" if cmid else None
    return {
        "name": name,
        "course": {"id": 10, "fullname": "Systems Analysis"},
        "modulename": "assign" if cmid else None,
        "url": url,
        "timesort": 1796050800,
        "overdue": False,
        "action": {"name": "Add submission", "actionable": True} if cmid else None,
    }


def make_lms(fake: FakeLms, **kwargs: Any) -> Lms:
    kwargs.setdefault("session_file", None)
    kwargs.setdefault("use_keyring", False)
    return Lms(transport=fake.transport(), min_interval=0, **kwargs)
