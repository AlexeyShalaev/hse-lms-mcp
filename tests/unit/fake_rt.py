"""lms.hse.ru/rt (СОП) and lk.hse.ru on top of the fake edu.hse.ru + Keycloak. Names and ids are made up."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs

import httpx

from hse_lms import Lms, Sop
from tests.unit.fake_lms import KC_LOGIN, FakeLms

EVENT = 647
EVENT_LIST = """<html><body><div class="container"><h1>Студенческая оценка преподавания</h1>
<h5>Учетная запись, с которой Вы зашли в систему, относится к Вашему статусу обучения по ОП:
<b>М 09.04.04 Test Programme</b></h5>
<table class="table event-table"><thead><tr><th>#</th><th>Период</th><th>Дата начала</th><th>Дата окончания</th>
<th>Статус</th></tr></thead><tbody>
<tr data-key="0"><td>1</td><td>1 модуль 2026/2027 учебного года</td><td>23:00 05.10.2026 по московскому времени</td>
<td>23:59 25.10.2026 по московскому времени</td><td><label>СОП завершен, анкета заполнена</label></td></tr>
<tr data-key="1"><td>2</td><td>2 модуль 2026/2027 учебного года</td><td>21:15 07.12.2026 по московскому времени</td>
<td>23:59 20.12.2026 по московскому времени</td><td>{status}</td></tr>
</tbody></table></div></body></html>"""
OPEN = '<a href="/rt/hse-rt-student-vote-item/lt2t-list?event_id=647">Анкета доступна</a>'
FORM = """<html><body><div class="container"><h1>Оценка преподавания</h1>
<div class="alert alert-info">Заполните анкету за 2 часа, держите открытой одну вкладку.</div>
<form method="post" action="/rt/hse-rt-student-voted/voted">
<input type="hidden" name="_csrf" value="CSRF">
<input type="hidden" name="event_id" value="647">
<h3>Software Architecture</h3>
<table class="likert"><thead><tr><th></th><th>1</th><th>2</th><th>3</th><th>4</th><th>5</th>
<th>Затрудняюсь ответить</th></tr></thead><tbody>
<tr><td>Мне интересно изучать данный учебный курс</td>
<td><input type="radio" name="q[11]" value="8"></td><td><input type="radio" name="q[11]" value="9"></td>
<td><input type="radio" name="q[11]" value="10"></td><td><input type="radio" name="q[11]" value="11"></td>
<td><input type="radio" name="q[11]" value="12"></td><td><input type="radio" name="q[11]" value="13"></td></tr>
</tbody></table>
<div class="question"><p>Как часто вы посещали лекции?</p>
<label><input type="radio" name="q[12]" value="15"> 1–20%</label>
<label><input type="radio" name="q[12]" value="19"> 81–100%</label>
<label><input type="radio" name="q[12]" value="20"> не посещал</label></div>
<h4>Преподаватель: Test Teacher</h4>
<label for="c1">Что вам нравится в работе преподавателя?</label>
<textarea id="c1" name="c[21]"></textarea>
<textarea name="c[22]" placeholder="Что вы предложили бы изменить?"></textarea>
<select name="s[1]" required><option value="">--</option>
<option value="a">Да</option><option value="b">Нет</option></select>
<input type="text" name="disabled_field" disabled>
<button type="submit" name="finish" value="1">Завершить</button>
</form></div></body></html>"""
VOTED = "<html><body><h1>Вы уже проголосовали</h1></body></html>"
THANKS = """<html><body><div class="container"><h1>Спасибо за Ваше участие в оценке преподавания!</h1>
<a href="/rt/hse-rt-student-event-list">Вернуться на главную страницу</a>
<script>fetch('/rt/hse-rt-student-voted/send-email-notification?ev_id=647')</script></div></body></html>"""


def redirect(location: str, status: int = 302) -> httpx.Response:
    return httpx.Response(status, headers={"location": location})


@dataclass
class FakeRt(FakeLms):
    rt_alive: bool = False
    legacy_alive: bool | None = None  # /rt session; None = same as rt_alive
    voted: bool = False
    form_html: str = FORM
    accept_vote: bool = True
    posted: list[tuple[str, str]] = field(default_factory=list)
    kc_client: str = ""
    emails: int = 0

    def __call__(self, req: httpx.Request) -> httpx.Response:
        host, path = req.url.host, req.url.path
        if host == "saml.hse.ru" and path.endswith("/openid-connect/auth"):
            self.kc_client = req.url.params.get("client_id", "")
        if self.kc_client == "elk" and host == "saml.hse.ru":
            self.log.append((req.method, host, path))
            return self.elk_keycloak(req)
        if host == "lk.hse.ru":
            self.log.append((req.method, host, path))
            if path == "/signin":
                return redirect("https://saml.hse.ru/realms/hse/protocol/openid-connect/auth?client_id=elk", 303)
            if path == "/api/sso/adfs-side-auth":
                return redirect("https://lms.hse.ru/elk_auth.php", 303)
            return httpx.Response(404)
        if host == "lms.hse.ru":
            self.log.append((req.method, host, path))
            return self.rt(req)
        return super().__call__(req)

    def elk_keycloak(self, req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            self.password_posts += 1
            if parse_qs(req.content.decode()).get("password") != [self.password]:
                return httpx.Response(200, text=KC_LOGIN)
            self.sso_alive = True
        if not self.sso_alive:
            return httpx.Response(200, text=KC_LOGIN)
        self.kc_client = ""
        return redirect("https://lk.hse.ru/api/sso/adfs-side-auth?code=c")

    def rt(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path == "/auth/elk-login":
            return redirect("https://lk.hse.ru/signin?redirecturl=https://lms.hse.ru/elk_auth.php&systemid=19")
        if path == "/elk_auth.php":
            self.rt_alive = True
            self.legacy_alive = True
            return httpx.Response(302, headers={"location": "https://lms.hse.ru/", "set-cookie": "PHPSESSID=p; path=/"})
        if path == "/api/me":
            return httpx.Response(200, json={"isLogged": self.rt_alive, "user": {"id": 1} if self.rt_alive else None})
        legacy = self.rt_alive if self.legacy_alive is None else self.legacy_alive
        if not legacy:
            return httpx.Response(500, text="<h1>Ошибка (#2)</h1> tech info: Not logged in")
        if path == "/rt/hse-rt-student-event-list":
            status = "<label>Анкета заполнена</label>" if self.voted else OPEN
            return httpx.Response(200, text=EVENT_LIST.replace("{status}", status))
        if path == "/rt/hse-rt-student-vote-item/lt2t-list":
            return httpx.Response(200, text=VOTED if self.voted else self.form_html)
        if path == "/rt/hse-rt-student-voted/voted" and req.method == "POST":
            self.posted = [(k, v) for k, vs in parse_qs(req.content.decode()).items() for v in vs]
            if not self.accept_vote:
                return httpx.Response(200, text="<h1>Ошибка</h1>")
            self.voted = True
            return httpx.Response(200, text=THANKS)
        if path == "/rt/hse-rt-student-voted/send-email-notification":
            self.emails += 1
            return httpx.Response(200, text="ok")
        return httpx.Response(404)


def make_sop(fake: FakeRt, *, allow_submit: bool = False, **lms_kwargs: Any) -> Sop:
    lms = Lms(transport=fake.transport(), min_interval=0, session_file=None, use_keyring=False, **lms_kwargs)
    return Sop(lms, allow_submit=allow_submit)
