"""A Moodle quiz with state: pages, saved answers, sequence checks, flags. Markup follows Moodle 5; data is made up."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx

from tests.unit.fake_lms import FakeLms, html, redirect

BASE = "https://edu.hse.ru"
QUIZ = f"{BASE}/mod/quiz"
KINDS = {
    1: "multichoice",
    2: "multichoice",
    3: "truefalse",
    4: "match",
    5: "multianswer",
    6: "essay",
    7: "ordering",
    8: "ddwtos",
}
PAGES = {1: 0, 2: 0, 3: 0, 4: 1, 5: 1, 6: 1, 7: 1, 8: 1}
START = f'<form action="{QUIZ}/startattempt.php" method="post"><input type="hidden" name="cmid" value="107"></form>'
PREFLIGHT = f"""<form action="{QUIZ}/startattempt.php" method="post"><input type="hidden" name="cmid" value="107">
<input type="hidden" name="_qf__mod_quiz_form_preflight_check_form" value="1">%s</form>"""


@dataclass
class FakeQuiz(FakeLms):
    quiz_page: str = f'<h1>Quiz</h1><div class="quizinfo">Time limit: 20 mins</div>{START}'
    sequential: bool = False
    preflight: bool = False
    quiz_password: str | None = None
    closed: bool = False
    summary_error: str | None = None
    drop_answers: bool = False
    current: int = 0
    answers: dict[int, dict[str, str]] = field(default_factory=dict)
    seq: dict[int, int] = field(default_factory=dict)
    flags: set[int] = field(default_factory=set)
    attached: dict[str, bytes] = field(default_factory=dict)
    posts: list[tuple[str, dict[str, str]]] = field(default_factory=list)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        name = req.url.path.rsplit("/", 1)[-1].removesuffix(".php")
        handler = {
            "attempt": self.attempt,
            "summary": self.summary,
            "startattempt": self.start,
            "processattempt": self.process,
            "toggleflag": self.toggle,
        }.get(name)
        if handler is None:
            return super().__call__(req)
        self.log.append((req.method, req.url.host, req.url.path))
        if req.method == "POST":
            form = {k: v[0] for k, v in parse_qs(req.content.decode(), keep_blank_values=True).items()}
            self.posts.append((name, form))
        return handler(req)

    @property
    def form(self) -> dict[str, str]:
        return self.posts[-1][1]

    def start(self, req: httpx.Request) -> httpx.Response:
        assert req.method == "POST", "GET startattempt.php would start an attempt"
        if self.preflight and "submitbutton" not in self.form:
            extra = '<input type="password" name="quizpassword">' if self.quiz_password else ""
            return html(PREFLIGHT % extra)
        if self.quiz_password and self.form.get("quizpassword") != self.quiz_password:
            return html('<div class="errormessage">The password was incorrect</div>')
        return redirect(f"{QUIZ}/attempt.php?attempt=900&cmid=107")

    def attempt(self, req: httpx.Request) -> httpx.Response:
        if req.url.params["attempt"] != "900":
            return html('<div class="errormessage">This quiz attempt no longer exists.</div>', 404)
        if self.closed:
            return redirect(f"{QUIZ}/review.php?attempt=900")
        page = int(req.url.params.get("page", "0"))
        if self.sequential:
            if page < self.current:
                return redirect(f"{QUIZ}/startattempt.php?cmid=107&sesskey=SK")
            self.current = page
        self.draft = dict(self.attached)  # every opening makes a fresh draft copy
        manager = {
            "itemid": 55,
            "list": [{"filename": n} for n in self.attached],
            "maxfiles": "1",
            "context": {"id": 7},
            "client_id": "c",
            "accepted_types": ["web_image"],
            "filepicker": {"accepted_types": [".png"], "repositories": {"4": {"type": "upload"}}},
        }
        other = {**manager, "itemid": 54, "list": [{"filename": "other.png"}]}
        scripts = "".join(f"M.form_filemanager.init(Y, {json.dumps(m)});" for m in (other, manager))
        mode = "sequential" if self.sequential else "free"
        nav = "".join(f'<a id="quiznavbutton{s}" data-quiz-page="{p}" class="{mode}">{s}</a>' for s, p in PAGES.items())
        questions = "".join(self.question(s) for s, p in PAGES.items() if p == page)
        return html(
            f'<script>M.mod_quiz.timer.init(Y, 1151, false);{scripts}</script>{nav}<form id="responseform">{questions}'
            f'<input type="hidden" name="thispage" value="{page}"></form>'
        )

    def state(self, slot: int) -> str:
        mine = self.answers.get(slot, {})
        return (
            "answersaved"
            if any(
                v not in ("", "0", "-1") or (k == "answer" and v == "0")
                for k, v in mine.items()
                if k not in ("answerformat", "attachments")
            )
            else "notyetanswered"
        )

    def question(self, slot: int) -> str:
        p, mine = f"q5:{slot}_", self.answers.get(slot, {})

        def on(key: str, value: str) -> str:
            return "checked" if mine.get(key) == value else ""

        def pick(key: str, value: str) -> str:
            return "selected" if mine.get(key) == value else ""

        order = mine.get("response_1", "ordering_item_a,ordering_item_b").split(",")
        body = {
            1: '<div class="qtext">One?</div>'
            + "".join(
                f'<input type="radio" name="{p}answer" value="{v}" id="{p}a{v}" {on("answer", v)}>'
                f'<label for="{p}a{v}">opt {v}</label>'
                for v in ("0", "1", "-1")
            ),
            2: '<div class="qtext">Many?</div>'
            + "".join(
                f'<input type="hidden" name="{p}choice{v}" value="0">'
                f'<input type="checkbox" name="{p}choice{v}" value="1" '
                f'aria-labelledby="{p}l{v}" {on(f"choice{v}", "1")}>'
                f'<div id="{p}l{v}">many {v}</div>'
                for v in "012"
            ),
            3: '<div class="qtext">Sound?</div>'
            + "".join(f'<input type="radio" name="{p}answer" value="{v}" {on("answer", v)}>' for v in "10"),
            4: '<div class="qtext">Match</div><table>'
            + "".join(
                f'<tr><td class="text">item {k}</td><td><select name="{p}sub{k}"><option value="0">Choose</option>'
                f'<option value="1" {pick(f"sub{k}", "1")}>place</option></select></td></tr>'
                for k in "01"
            )
            + "</table>",
            5: f'<p>2+2=<input type="text" name="{p}sub1_answer" value="{mine.get("sub1_answer", "")}">, sky is '
            f'<input type="radio" name="{p}sub2_answer" value="0" id="{p}r0" {on("sub2_answer", "0")}>'
            f'<label for="{p}r0">blue</label><input type="radio" name="{p}sub2_answer" value="-1"></p>',
            6: f'<div class="qtext">Explain</div><textarea name="{p}answer">'
            f"{mine.get('answer', '').replace('&', '&amp;').replace('<', '&lt;')}</textarea>"
            f'<input type="hidden" name="{p}answerformat" value="1">'
            f'<input type="hidden" name="{p}attachments" value="55">',
            7: '<div class="qtext">Order<div class="ablock"><ul>'
            + "".join(f'<li id="{i}"><div data-itemcontent>item {i[-1]}</div></li>' for i in order)
            + f'</ul></div></div><input type="hidden" name="{p}response_1" value="{",".join(order)}">',
            8: f'<div class="qtext">Drag</div><input type="hidden" name="{p}p1" value="0">',
        }[slot]
        flagged = "checked" if slot in self.flags else ""
        return (
            f'<div class="que {KINDS[slot]} deferredfeedback {self.state(slot)}" id="question-5-{slot}">'
            f'<div class="info"><span class="qno">{slot}</span><div class="grade">Marked out of 1.00</div>'
            f'<div class="questionflag"><input type="hidden" name="{p}:flagged" value="0">'
            f'<input type="checkbox" name="{p}:flagged" value="1" {flagged}>'
            f'<input type="hidden" class="questionflagpostdata" '
            f'value="qaid=1&amp;slot={slot}&amp;sesskey=SK&amp;newstate=">'
            f'</div></div><div class="formulation"><input type="hidden" name="{p}:sequencecheck" '
            f'value="{self.seq.get(slot, 1)}">{body}</div></div>'
        )

    def summary(self, req: httpx.Request) -> httpx.Response:
        if self.summary_error:
            return html(self.summary_error, 404)
        if self.closed:
            return redirect(f"{QUIZ}/review.php?attempt=900")
        rows = "".join(
            f'<tr class="quizsummary{s} {self.state(s)}"><td>{s}'
            f"{'<img class=questionflag>' if s in self.flags else ''}</td><td>{self.state(s)}</td></tr>"
            for s in PAGES
        )
        return html(
            f"<script>M.mod_quiz.timer.init(Y, 60, false)</script>"
            f'<table class="quizsummaryofattempt"><tr><th>Q</th></tr>'
            f'{rows}</table><form action="{QUIZ}/attempt.php">'
            f'<input type="hidden" name="page" value="{self.current}"></form>'
        )

    def process(self, req: httpx.Request) -> httpx.Response:
        form = self.form
        if self.closed:
            return html('<div class="errormessage">This attempt has already been finished.</div>', 404)
        if form.get("finishattempt") == "1":
            self.closed = True
            return redirect(f"{QUIZ}/review.php?attempt=900&cmid=107")
        for slot in (int(s) for s in form["slots"].split(",") if s):
            prefix = f"q5:{slot}_"
            if form.get(f"{prefix}:sequencecheck") != str(self.seq.get(slot, 1)):
                return html('<div class="errormessage">data outside the normal sequence</div>', 404)
            self.seq[slot] = self.seq.get(slot, 1) + 1
            if not self.drop_answers:
                mine = {k.removeprefix(prefix): v for k, v in form.items() if k.startswith(prefix)}
                if slot == 6:
                    self.attached = dict(self.draft)
                self.answers[slot] = {k: v for k, v in mine.items() if not k.startswith(":")}
        return redirect(f"{QUIZ}/attempt.php?attempt=900&cmid=107&page={form['nextpage']}")

    def toggle(self, req: httpx.Request) -> httpx.Response:
        slot = int(self.form["slot"])
        (self.flags.add if self.form["newstate"] == "1" else self.flags.discard)(slot)
        return httpx.Response(200, text="OK")
