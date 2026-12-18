"""Course selection client (courseselect.hse.ru), its CLI and MCP tools over the fake site."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver.exceptions import ToolError

import tests.unit.fake_electives as fe
from hse_lms import (
    CourseSchedule,
    ElectiveCourse,
    ElectiveCourses,
    Electives,
    LmsError,
    LoginError,
    ServiceUnavailableError,
    SessionExpiredError,
    UnsafeRedirectError,
    cli,
)
from hse_lms import electives as electives_module
from hse_lms.electives import _modules, parse_token
from hse_lms.mcp_server import build_server
from tests.unit.fake_electives import (
    COURSE_A,
    COURSE_B,
    GROUP_A,
    GROUP_B,
    GROUP_C,
    LOGIN,
    NEW_TOKEN,
    OP,
    OP2,
    PASSWORD,
    SLOT,
    STUDENT,
    TOKEN,
    FakeCourseSelect,
    make_electives,
)

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in (
        "HSE_LMS_ELECTIVES_TOKEN",
        "HSE_LMS_ELECTIVES_HOST",
        "HSE_LMS_ELECTIVES_OP",
        "HSE_LMS_USERNAME",
        "HSE_LMS_PASSWORD",
        "HSE_LMS_PASSWORD_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))


# ---------------------------------------------------------------- token


@pytest.mark.parametrize("raw", [TOKEN, f"token={TOKEN}", f"ret_page=https%3A%2F%2Fx; token={TOKEN}", f" {TOKEN}\n"])
def test__parse_token__browser_forms__bare_token(raw: str) -> None:
    assert parse_token(raw) == TOKEN


@pytest.mark.parametrize("raw", ["", "short", "has space inside token value", "a;b=c"])
def test__parse_token__garbage__value_error(raw: str) -> None:
    with pytest.raises(ValueError, match="token"):
        parse_token(raw)


def test__token__none_anywhere__session_expired_without_request() -> None:
    # Arrange
    fake = FakeCourseSelect()
    el = Electives(transport=fake.transport(), token_file=None, min_interval=0)

    # Act / Assert
    with pytest.raises(SessionExpiredError, match="hse-lms electives token"):
        el.user()
    assert fake.calls == []


def test__save_token__file_600__next_client_uses_it(tmp_path: Path) -> None:
    # Arrange
    fake = FakeCourseSelect()
    first = Electives(transport=fake.transport(), min_interval=0)

    # Act
    first.save_token(f"token={TOKEN}")
    second = Electives(transport=fake.transport(), min_interval=0)

    # Assert
    path = tmp_path / "electives.json"
    assert json.loads(path.read_text()) == {"token": TOKEN, "host": "courseselect.hse.ru"}
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    assert second.user().student_id == STUDENT


def test__save_token__no_token_file__value_error() -> None:
    with pytest.raises(ValueError, match="token_file"):
        make_electives(FakeCourseSelect()).save_token(TOKEN)


def test__token__from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("HSE_LMS_ELECTIVES_TOKEN", TOKEN)
    fake = FakeCourseSelect()

    # Act
    el = Electives(transport=fake.transport(), token_file=None, min_interval=0)

    # Assert
    assert el.user().fio == "Test Student"


def test__token__corrupt_file__session_expired(tmp_path: Path) -> None:
    # Arrange
    (tmp_path / "electives.json").write_text("not json")
    el = Electives(transport=FakeCourseSelect().transport(), min_interval=0)

    # Act / Assert
    with pytest.raises(SessionExpiredError):
        el.user()


# ---------------------------------------------------------------- ADFS login


def with_password(fake: FakeCourseSelect, **kwargs: Any) -> Electives:
    kwargs.setdefault("token", None)
    return make_electives(fake, username=LOGIN, password=PASSWORD, **kwargs)


def test__login__adfs_form__token_saved_600(tmp_path: Path) -> None:
    # Arrange
    fake = FakeCourseSelect(token=NEW_TOKEN)
    el = with_password(fake, token_file=True)

    # Act
    user = el.login()

    # Assert
    assert user.student_id == STUDENT
    assert fake.logins == 1
    path = tmp_path / "electives.json"
    assert json.loads(path.read_text())["token"] == NEW_TOKEN
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
    hosts = [(r.method, r.url.host, r.url.path) for r in fake.calls]
    assert ("POST", "auth.hse.ru", "/adfs/oauth2/authorize") in hosts
    assert all(h in {"auth.hse.ru", "courseselect.hse.ru"} for _, h, _ in hosts)


def test__login__live_adfs_session__no_password_post() -> None:
    # Arrange
    fake = FakeCourseSelect(adfs="sso")

    # Act
    with_password(fake).login()

    # Assert
    assert fake.logins == 0


def test__dead_token__renewed_once_via_adfs__call_retried() -> None:
    # Arrange: the client holds an old token, the site has issued a new one
    fake = FakeCourseSelect(token=NEW_TOKEN)
    el = with_password(fake, token=TOKEN)

    # Act
    ops = el.operations()

    # Assert
    assert [o.id for o in ops] == [OP]
    assert fake.logins == 1
    assert fake.calls[-1].url.params["p_key"] == NEW_TOKEN


def test__no_token_but_password__logs_in() -> None:
    fake = FakeCourseSelect()
    assert with_password(fake).user().fio == "Test Student"
    assert fake.logins == 1


def test__login__wrong_password__login_error__never_retried() -> None:
    # Arrange
    fake = FakeCourseSelect(password="other")
    el = with_password(fake)

    # Act / Assert
    with pytest.raises(LoginError, match="Неверный идентификатор"):
        el.login()
    with pytest.raises(LoginError, match="already rejected"):
        el.login()
    with pytest.raises(SessionExpiredError):
        el.user()
    assert fake.logins == 1
    assert not el.can_login()


def test__login__second_factor__login_error_without_post() -> None:
    # Arrange
    fake = FakeCourseSelect(adfs="mfa")

    # Act / Assert
    with pytest.raises(LoginError, match="second factor"):
        with_password(fake).login()
    assert fake.logins == 0


def test__login__redirect_off_site__refused() -> None:
    with pytest.raises(UnsafeRedirectError, match=r"evil\.example"):
        with_password(FakeCourseSelect(adfs="evil")).login()


def test__login__no_cookie_after_exchange__login_error() -> None:
    with pytest.raises(LoginError, match="session cookie"):
        with_password(FakeCourseSelect(exchange_cookie=False)).login()


@pytest.mark.parametrize(
    "body", [{"nope": 1}, {"url": "https://evil.example/adfs/oauth2/authorize"}, {"url": "http://auth.hse.ru/x"}]
)
def test__login__bad_redirect_address__refused(body: dict[str, Any]) -> None:
    # Arrange
    el = Electives(
        token_file=None,
        username=LOGIN,
        password=PASSWORD,
        use_keyring=False,
        min_interval=0,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)),
    )

    # Act / Assert
    with pytest.raises((LoginError, UnsafeRedirectError)):
        el.login()


def test__login__no_password__session_expired_with_hint() -> None:
    # Arrange
    fake = FakeCourseSelect()
    el = make_electives(fake, token=None, username=LOGIN)

    # Act / Assert
    with pytest.raises(SessionExpiredError, match="hse-lms login --setup"):
        el.login()
    assert fake.calls == []


def test__login__prompt_used_when_nothing_stored() -> None:
    # Arrange
    fake = FakeCourseSelect()
    el = make_electives(fake, token=None, username=LOGIN)

    # Act
    el.login(password_prompt=lambda user: PASSWORD if user == LOGIN else None)

    # Assert
    assert fake.logins == 1


def test__login__allow_password_false__never_logs_in() -> None:
    # Arrange
    fake = FakeCourseSelect(token=NEW_TOKEN)
    el = with_password(fake, token=TOKEN, allow_password=False)

    # Act / Assert
    with pytest.raises(SessionExpiredError):
        el.user()
    assert fake.logins == 0


def test__httpx_log__adfs_tokens_masked(caplog: pytest.LogCaptureFixture) -> None:
    # Act
    with caplog.at_level(logging.INFO, logger="httpx"):
        with_password(FakeCourseSelect()).login()

    # Assert
    assert "access_token=***" in caplog.text
    assert "access_token=at" not in caplog.text
    assert TOKEN not in caplog.text


# ---------------------------------------------------------------- hosts


@pytest.mark.parametrize("host", ["courseselect.hse.ru", "smartway.hse.ru", "SmartWay.hse.ru"])
def test__host__allowed__requests_go_there(host: str) -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    make_electives(fake, host=host).user()

    # Assert
    assert fake.calls[0].url.host == host.lower()
    assert fake.calls[0].url.scheme == "https"


def test__host__other__refused() -> None:
    with pytest.raises(UnsafeRedirectError, match=r"evil\.example"):
        Electives(host="evil.example", token=TOKEN, token_file=None)


def test__host__from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HSE_LMS_ELECTIVES_HOST", "smartway.hse.ru")
    assert make_electives(FakeCourseSelect()).host == "smartway.hse.ru"


# ---------------------------------------------------------------- reading


def test__user__no_secrets_in_model() -> None:
    # Act
    user = make_electives(FakeCourseSelect()).user()

    # Assert
    assert user.id == 42
    assert user.student_id == STUDENT
    assert user.email == "student@edu.hse.ru"
    assert TOKEN not in user.model_dump_json()


def test__user__cached__one_request() -> None:
    # Arrange
    fake = FakeCourseSelect()
    el = make_electives(fake)

    # Act
    el.user()
    el.user()

    # Assert
    assert len(fake.calls) == 1


def test__requests__carry_token_cookie_and_ids() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    make_electives(fake).campaign()

    # Assert
    req = fake.calls[-1]
    assert req.headers["cookie"] == f"token={TOKEN}"
    assert dict(req.url.params) == {"v_id": STUDENT, "p_key": TOKEN, "v_student_id": STUDENT, "v_op": OP}


def test__operations__mapped() -> None:
    ops = make_electives(FakeCourseSelect()).operations()
    assert [(o.id, o.campaign, o.vschb) for o in ops] == [(OP, 3, False)]


def test__resolve_op__several_without_choice__lists_them() -> None:
    # Arrange
    fake = FakeCourseSelect(ops=[{"id": OP, "name": "First"}, {"id": OP2, "name": "Second"}])

    # Act / Assert
    with pytest.raises(ValueError, match=f"{OP2} = Second"):
        make_electives(fake).courses()


def test__resolve_op__several__explicit_or_default_used() -> None:
    # Arrange
    fake = FakeCourseSelect(ops=[{"id": OP, "name": "First"}, {"id": OP2, "name": "Second"}])

    # Act / Assert
    assert make_electives(fake).courses(OP2).op_id == OP2
    assert make_electives(fake, op_id=OP).courses().op_id == OP


def test__resolve_op__none__error() -> None:
    with pytest.raises(Exception, match="no selection operations"):
        make_electives(FakeCourseSelect(ops=[])).campaign()


def test__campaign__system_and_student_info() -> None:
    c = make_electives(FakeCourseSelect()).campaign()
    assert (c.op_id, c.stage, c.wave, c.campaign, c.ed_year, c.tr_level, c.wave2_alt) == (OP, 1, 2, 3, 1, 2, False)


def test__courses__l_and_o_merged() -> None:
    # Act
    res = make_electives(FakeCourseSelect()).courses()

    # Assert
    by_id = {c.id: c for c in res.courses}
    a, b = by_id[COURSE_A], by_id[COURSE_B]
    assert (res.stage, res.wave, res.credits_required) == (1, 2, 12)
    assert (a.name, a.credits, a.status, a.status_id, a.wave, a.modules, a.mandatory) == (
        "Data Engineering",
        6.0,
        "Включена в ИУП",
        1,
        1,
        "3-4",
        False,
    )
    assert [(g.id, g.name, g.type, g.status) for g in a.groups] == [(GROUP_A, "DE_G_1", "Группа", "Включена в ИУП")]
    assert a.extra == {"pud": "https://example.invalid/pud", "special_id": 1120738}
    assert b.status is None
    assert b.groups == []


def test__study_plan__tree_of_sections_and_courses() -> None:
    # Act
    plan = make_electives(FakeCourseSelect()).study_plan()

    # Assert
    assert [(s.id, s.parent_id, s.kind, s.name, s.level, s.credits, s.pool) for s in plan.sections] == [
        (1, None, "section", "Variable part", 1, 30.0, False),
        (2, 1, "section", "Electives", 2, 12.0, False),
        (3, 2, "course", "Data Engineering", 3, 6.0, False),
        (4, 1, "course", "Pool courses", 2, 6.0, True),
    ]
    course = plan.sections[2]
    assert (course.course_id, course.type, course.modules, course.url) == (
        COURSE_A,
        "Предмет по выбору",
        [3, 4],
        "https://example.invalid/pud",
    )


def test__catalog__free_electives_mapped() -> None:
    # Act
    cat = make_electives(FakeCourseSelect()).catalog()

    # Assert
    assert (cat.tab_id, cat.wave, cat.student_grade) == (3, 2, -1)
    vc, paid = cat.courses
    assert (vc.id, vc.name, vc.credits, vc.modules, vc.paid, vc.format, vc.lang, vc.max_count, vc.url) == (
        "cat-1",
        "Venture Capital",
        3.0,
        [3, 4],
        False,
        "онлайн",
        "Русский",
        105,
        "https://example.invalid/vc",
    )
    assert vc.extra == {"ruz_exists": 1}
    assert (paid.paid, paid.modules, paid.min_grade, paid.campus) == (True, [4], 7.0, "Пермь")


def test__catalog__other_tab__param_sent() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    cat = make_electives(fake).catalog(tab_id=1)

    # Assert
    assert cat.courses == []
    assert fake.calls[-1].url.params["v_tab_id"] == "1"


def test__magolego__slot_from_plan__places_from_quotas() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    cat = make_electives(fake).magolego()

    # Assert
    assert (cat.slot_id, cat.tab_id, cat.total) == (SLOT, None, 2)
    mvp, law = cat.courses
    assert (mvp.name, mvp.modules, mvp.places, mvp.paid, mvp.audience, mvp.extra) == (
        "Fast MVP",
        [3],
        78,
        False,
        "для всех кампусов НИУ ВШЭ",
        {"q_own": 200},
    )
    assert (law.places, law.paid, law.modules) == (0, True, [4])
    sent = {r.url.path: dict(r.url.params) for r in fake.calls}
    assert sent["/hse/getcourses_other_plans"]["v_course_id"] == SLOT
    assert sent["/hse/get_courses_other_plans_quotas"]["v_parent_id"] == SLOT


def test__magolego__wrong_slot__readable_error() -> None:
    with pytest.raises(Exception, match="Обратитесь к разработчику"):
        make_electives(FakeCourseSelect()).magolego("other")


def test__magolego__no_or_several_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    plan = fe.MYPLAN["data"]["variable"]
    monkeypatch.setitem(fe.MYPLAN["data"], "variable", [n for n in plan if n.get("id") != SLOT])

    # Act / Assert
    with pytest.raises(Exception, match="no МагоЛего slot"):
        make_electives(FakeCourseSelect()).magolego()
    monkeypatch.setitem(fe.MYPLAN["data"], "variable", [*plan, {**plan[-1], "id": "slot-2", "id_sp": 5}])
    with pytest.raises(ValueError, match="several МагоЛего slots"):
        make_electives(FakeCourseSelect()).magolego()


@pytest.mark.parametrize(("raw", "expected"), [("{3,4}", [3, 4]), ("1-3", [1, 2, 3]), ([4, "2"], [2, 4]), (None, [])])
def test__modules__formats(raw: Any, expected: list[int]) -> None:
    assert _modules(raw) == expected


def test__request_history__both_kinds__secrets_dropped() -> None:
    hist = make_electives(FakeCourseSelect()).request_history()
    assert hist == [{"kind": "course", "status": "Принята", "discipline_name": "Data Engineering"}]


def test__schedule__one_course__groups_mine_first_classes_sorted() -> None:
    # Act
    (res,) = make_electives(FakeCourseSelect()).schedule(COURSE_A)

    # Assert
    assert (res.course_id, res.name, res.status) == (COURSE_A, "Data Engineering", "Включена в ИУП")
    assert [(g.id, g.name, g.mine, g.status, g.quota) for g in res.groups] == [
        (GROUP_A, "DE_G_1", True, "Включена в ИУП", 1),
        (GROUP_B, "DE_G_2", False, None, 0),
        (GROUP_C, "DE_G_3", False, None, 5),
    ]
    first = res.groups[0].classes[0]
    assert (str(first.day), first.begin, first.end, first.kind, first.room, first.format) == (
        "2027-01-12",
        "18:10",
        "19:30",
        "Лекция",
        "R101",
        "Аудиторное",
    )


def test__schedule__unknown_course__still_fetched() -> None:
    (res,) = make_electives(FakeCourseSelect()).schedule(COURSE_B)
    assert (res.course_id, res.groups) == (COURSE_B, [])


def test__schedule__all__only_courses_with_status() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    res = make_electives(fake).schedule()

    # Assert
    assert [(s.course_id, s.name, s.status) for s in res] == [(COURSE_A, "Data Engineering", "Включена в ИУП")]
    assert [r.url.params["p_id"] for r in fake.calls if r.url.path == "/hse/schedule"] == [COURSE_A]


# ---------------------------------------------------------------- writing


def test__apply__catalog__dry_run_sends_nothing() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    w = make_electives(fake).apply("cat-1", dry_run=True)

    # Assert
    assert (w.action, w.sent, w.courses) == ("apply", False, ["Venture Capital"])
    assert w.requests == [{"result": [{"id": "cat-1", "deselected": False}], "tab_id": 3}]
    assert fake.posted == []


def test__apply__catalog__posted_with_ids() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    w = make_electives(fake).apply(["cat-1"])

    # Assert
    assert w.sent is True
    assert fake.posted == [{"result": [{"id": "cat-1", "deselected": False}], "tab_id": 3}]
    post = next(r for r in fake.calls if r.method == "POST")
    assert post.url.path == "/hse/disciplines"
    assert dict(post.url.params) == {"v_id": STUDENT, "p_key": TOKEN, "v_student_id": STUDENT, "v_op": OP}


def test__apply__magolego__tab_7_with_slot_parent() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    make_electives(fake).apply("pool-1")

    # Assert
    assert fake.posted == [{"result": [{"id": "pool-1", "deselected": False}], "tab_id": 7, "parent_id": 4}]


def test__apply__both_catalogs__two_requests_30s_apart(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    fake = FakeCourseSelect()
    slept: list[float] = []
    monkeypatch.setattr(electives_module.time, "sleep", slept.append)

    # Act
    make_electives(fake).apply(["cat-1", "pool-1"])

    # Assert
    assert [b["tab_id"] for b in fake.posted] == [3, 7]
    assert slept and slept[-1] > 25


def test__apply__second_call_within_30s__refused() -> None:
    # Arrange
    el = make_electives(FakeCourseSelect())
    el.apply("cat-1")

    # Act / Assert
    with pytest.raises(ValueError, match="one application every 30 s"):
        el.apply("cat-2")


@pytest.mark.parametrize(
    ("course", "message"),
    [
        (COURSE_A, "already a request"),
        ("pool-2", "no free places"),
        ("nowhere", "not on offer in any catalog tab, МагоЛего or the minor: nowhere"),
    ],
)
def test__apply__refused_before_sending(course: str, message: str) -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act / Assert
    with pytest.raises(ValueError, match=message):
        make_electives(fake).apply(course)
    assert fake.posted == []


def test__apply__empty__refused() -> None:
    with pytest.raises(ValueError, match="no courses"):
        make_electives(FakeCourseSelect()).apply([])


def test__apply__ten_pending__refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    busy = [ElectiveCourse(id=f"p{i}", status="Заявка в обработке") for i in range(10)]
    monkeypatch.setattr(Electives, "courses", lambda *_: ElectiveCourses(op_id=OP, courses=busy))

    # Act / Assert
    with pytest.raises(ValueError, match="at most 10"):
        make_electives(FakeCourseSelect()).apply("cat-1")


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        ({"result": False, "error": "Обратитесь к разработчику"}, "did not accept"),
        ({"result": True, "data": {"courses": ["Venture Capital"]}}, "did not save"),
    ],
)
def test__apply__site_refuses__lms_error(reply: dict[str, Any], message: str) -> None:
    with pytest.raises(LmsError, match=message):
        make_electives(FakeCourseSelect(post_reply=reply)).apply("cat-1")


def test__choose_schedule__new_group__old_released() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    w = make_electives(fake).choose_schedule(COURSE_A, [GROUP_C])

    # Assert
    (item,) = fake.posted[0]["result"]
    assert (item["id"], item["group_id"], item["max_groups"], item["deselected"]) == (COURSE_A, [GROUP_C], 1, False)
    assert item["groups"] == [{"group_id": GROUP_C, "deselected": False}, {"group_id": GROUP_A, "deselected": True}]
    assert w.courses == ["Data Engineering"]


@pytest.mark.parametrize(
    ("course", "groups", "message"),
    [
        (COURSE_A, None, "pick one group of each type"),
        (COURSE_A, [GROUP_A, GROUP_C], "several of: Группа"),
        (COURSE_A, ["nope"], "not groups of"),
        (COURSE_A, [GROUP_B], "no free places"),
        (COURSE_B, [GROUP_A], "apply for the course first"),
        ("unknown", None, "apply for the course first"),
    ],
)
def test__choose_schedule__refused(course: str, groups: list[str] | None, message: str) -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act / Assert
    with pytest.raises(ValueError, match=message):
        make_electives(fake).choose_schedule(course, groups)
    assert fake.posted == []


def test__choose_schedule__own_group_kept_even_if_full() -> None:
    fake = FakeCourseSelect()
    make_electives(fake).choose_schedule(COURSE_A, [GROUP_A])
    assert fake.posted[0]["result"][0]["groups"] == [{"group_id": GROUP_A, "deselected": False}]


def test__choose_schedule__single_group_per_type__picked(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange: the course has one group only
    monkeypatch.setitem(fe.SCHEDULE, "data", fe.SCHEDULE["data"][:2])

    # Act
    w = make_electives(FakeCourseSelect()).choose_schedule(COURSE_A, dry_run=True)

    # Assert
    assert w.requests[0]["result"][0]["group_id"] == [GROUP_A]


def test__choose_schedule__no_groups_published(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setattr(Electives, "schedule", lambda *_: [CourseSchedule(course_id=COURSE_A)])

    # Act / Assert
    with pytest.raises(ValueError, match="no study groups"):
        make_electives(FakeCourseSelect()).choose_schedule(COURSE_A)


def test__withdraw__course_with_groups() -> None:
    # Arrange
    fake = FakeCourseSelect()

    # Act
    w = make_electives(fake).withdraw(COURSE_A)

    # Assert
    assert w.sent is True
    assert fake.posted == [
        {"result": [{"id": COURSE_A, "deselected": True, "groups": [{"group_id": GROUP_A, "deselected": True}]}]}
    ]


@pytest.mark.parametrize("course", [COURSE_B, "unknown"])
def test__withdraw__nothing_to_withdraw(course: str) -> None:
    with pytest.raises(ValueError, match="no request to withdraw"):
        make_electives(FakeCourseSelect()).withdraw([course])


def test__withdraw__empty__refused() -> None:
    with pytest.raises(ValueError, match="no courses"):
        make_electives(FakeCourseSelect()).withdraw([])


# ---------------------------------------------------------------- failures


def test__expired_token__session_expired() -> None:
    with pytest.raises(SessionExpiredError, match="expired"):
        make_electives(FakeCourseSelect(token="f" * 32)).user()


def test__code_401_in_body__session_expired() -> None:
    # Arrange: /hse/user works, the API rejects p_key
    el = make_electives(FakeCourseSelect(api_rejects=True))
    el.user()

    # Act / Assert
    with pytest.raises(SessionExpiredError):
        el.operations()


def test__closed_between_waves__service_unavailable() -> None:
    with pytest.raises(ServiceUnavailableError, match="closed between waves"):
        make_electives(FakeCourseSelect(closed=True)).user()


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(302, headers={"location": "https://courseselect.hse.ru/login"}), SessionExpiredError),
        (httpx.Response(500, text="boom"), Exception),
        (httpx.Response(200, text="{not json"), Exception),
        (httpx.Response(200, json=["unexpected"]), Exception),
    ],
)
def test__odd_responses__lms_errors_without_token(response: httpx.Response, error: type[Exception]) -> None:
    # Arrange
    el = Electives(token=TOKEN, token_file=None, min_interval=0, transport=httpx.MockTransport(lambda _: response))

    # Act / Assert
    with pytest.raises(error) as info:
        el.user()
    assert TOKEN not in str(info.value)


def test__bad_method_name__refused() -> None:
    with pytest.raises(ValueError, match="bad method"):
        make_electives(FakeCourseSelect()).call("../user")


def test__httpx_log__p_key_masked(caplog: pytest.LogCaptureFixture) -> None:
    # Act
    with caplog.at_level(logging.INFO, logger="httpx"):
        make_electives(FakeCourseSelect()).campaign()

    # Assert
    assert "p_key=***" in caplog.text
    assert TOKEN not in caplog.text


def test__context_manager__closes() -> None:
    with make_electives(FakeCourseSelect()) as el:
        assert "courseselect.hse.ru" in repr(el)
    assert el.http.is_closed


# ---------------------------------------------------------------- CLI


@pytest.fixture
def cli_fake(monkeypatch: pytest.MonkeyPatch) -> FakeCourseSelect:
    fake = FakeCourseSelect()

    def factory(**kwargs: Any) -> Electives:
        kwargs.setdefault("token", None)
        return Electives(transport=fake.transport(), min_interval=0, **kwargs)

    monkeypatch.setattr(cli, "Electives", factory)
    monkeypatch.setenv("HSE_LMS_ELECTIVES_TOKEN", TOKEN)
    return fake


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    cli.main(list(argv))
    return capsys.readouterr().out


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["whoami"], "Test Student <student@edu.hse.ru>"),
        (["ops"], "Software Engineering, year 1"),
        (["campaign"], "campaign 3, stage 1, wave 2"),
        (["courses"], "Включена в ИУП"),
        (["courses", "--all"], "Not Requested"),
        (["plan"], "  Electives (12 cr.)"),
        (["plan"], "- Data Engineering (6 cr., modules 3,4; Предмет по выбору; free 5)"),
        (["history"], "Data Engineering"),
        (["schedule", COURSE_A], " * DE_G_1 (Группа; places 1; in group 2; waiting 4; Включена в ИУП)"),
        (["schedule", COURSE_A], "2 classes, 12.01-19.01.2027: Tue 18:10"),
        (["schedule", COURSE_A, "--classes"], "Tue 12.01.2027 18:10-19:30  Лекция  R101"),
        (["schedule", COURSE_B], "no classes published"),
        (["catalog"], "tab 3 (Факультативы), stage 1, wave 2; 2 of 2 courses"),
        (["catalog"], "free  12  Venture Capital"),
        (["catalog", "--tab", "6"], "tab 6 (Дополнительные дисциплины)"),
        (["minor"], '"tree_minor": []'),
        (["minor", "--slot", fe.MINOR_SLOT], "free   4  Minor Course  [minor-1]"),
        (["--json", "minor", "--slot", fe.MINOR_SLOT], '"tab_id": 8'),
        (["catalog"], "Paid Course  (Пермь; PAID; min grade 7)"),
        (["catalog", "--module", "3"], "1 of 2 courses"),
        (["magolego"], "3 cr  m3     free  78  Fast MVP"),
        (["magolego", "--free"], "1 of 2 courses"),
        (["magolego", "--search", "law"], "Law Seminar  (PAID)"),
        (["magolego", "--limit", "1"], "... 1 more"),
        (["--json", "magolego", "--module", "4"], '"name": "Law Seminar"'),
        (["--json", "courses"], '"credits_required": 12'),
        (["--json", "whoami"], STUDENT),
    ],
)
def test__cli__electives_commands(
    cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str
) -> None:
    out = run(capsys, "electives", *argv)
    assert expected in out
    assert TOKEN not in out


def test__cli__courses__hides_unrequested(cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str]) -> None:
    out = run(capsys, "electives", "courses")
    assert "Not Requested" not in out
    assert "1 of 2 courses" in out


def test__cli__history__empty_message(
    cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Electives, "request_history", lambda *_: [])
    assert "no request status changes" in run(capsys, "electives", "history")


def test__cli__token__saved_from_stdin(
    cli_fake: FakeCourseSelect,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Arrange
    monkeypatch.delenv("HSE_LMS_ELECTIVES_TOKEN")
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(f"token={TOKEN}\n"))

    # Act
    out = run(capsys, "electives", "token", "--stdin")

    # Assert
    assert "token belongs to Test Student" in out
    assert TOKEN not in out
    assert json.loads((tmp_path / "electives.json").read_text())["token"] == TOKEN


def test__cli__login__via_adfs(
    cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange
    monkeypatch.delenv("HSE_LMS_ELECTIVES_TOKEN")
    monkeypatch.setenv("HSE_LMS_USERNAME", LOGIN)
    monkeypatch.setenv("HSE_LMS_PASSWORD", PASSWORD)

    # Act
    out = run(capsys, "electives", "login")

    # Assert
    assert "logged in via ADFS as Test Student" in out
    assert TOKEN not in out
    assert json.loads((tmp_path / "electives.json").read_text())["token"] == TOKEN


def test__cli__apply__dry_run(cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str]) -> None:
    out = run(capsys, "electives", "apply", "cat-1", "--dry-run")
    assert "dry run, nothing sent. apply: Venture Capital" in out
    assert cli_fake.posted == []


def test__cli__apply__yes__sent(cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str]) -> None:
    out = run(capsys, "electives", "apply", "cat-1", "--yes")
    assert out.startswith("sent. apply: Venture Capital")
    assert len(cli_fake.posted) == 1


def test__cli__write__no_terminal_without_yes__refused(
    cli_fake: FakeCourseSelect, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(""))
    with pytest.raises(SystemExit, match="pass --yes"):
        cli.main(["electives", "withdraw", COURSE_A])
    assert cli_fake.posted == []


@pytest.mark.parametrize(("answer", "sent"), [("n", 0), ("да", 1)])
def test__cli__write__asks_in_terminal(
    cli_fake: FakeCourseSelect,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    answer: str,
    sent: int,
) -> None:
    # Arrange
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _prompt: answer)

    # Act
    out = run(capsys, "electives", "choose-schedule", COURSE_A, "--group", GROUP_C)

    # Assert
    assert len(cli_fake.posted) == sent
    assert ("not sent" in out) == (sent == 0)


def test__cli__write__json(cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str]) -> None:
    assert '"action": "withdraw"' in run(capsys, "electives", "--json", "withdraw", COURSE_A, "--dry-run")
    assert '"sent": true' in run(capsys, "electives", "--json", "withdraw", COURSE_A, "--yes")


def test__cli__expired__exits_with_hint(
    cli_fake: FakeCourseSelect, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    cli_fake.token = "f" * 32

    # Act / Assert
    with pytest.raises(SystemExit, match="SessionExpiredError"):
        cli.main(["electives", "whoami"])


def test__cli__bad_host__exits(cli_fake: FakeCourseSelect) -> None:
    with pytest.raises(SystemExit, match="UnsafeRedirectError"):
        cli.main(["electives", "--host", "evil.example", "whoami"])


def test__cli__top_level_help__lists_electives(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "electives" in capsys.readouterr().out


# ---------------------------------------------------------------- MCP


def mcp_tools(server: Any) -> dict[str, Any]:
    return {t.name: t for t in asyncio.run(server.list_tools())}


ELECTIVES_WRITES = {"electives_apply", "electives_choose_schedule", "electives_withdraw"}


def test__mcp__electives_tools__reads_and_writes() -> None:
    # Act
    found = {n: t for n, t in mcp_tools(build_server()).items() if n.startswith("electives_")}

    # Assert
    assert set(found) == {
        "electives_whoami",
        "electives_list_operations",
        "electives_get_campaign",
        "electives_list_courses",
        "electives_get_study_plan",
        "electives_get_minor",
        "electives_list_catalog",
        "electives_list_magolego",
        "electives_get_request_history",
        "electives_get_schedule",
        *ELECTIVES_WRITES,
    }
    assert all(t.annotations.read_only_hint is True for n, t in found.items() if n not in ELECTIVES_WRITES)
    assert all(found[n].annotations.destructive_hint is True for n in ELECTIVES_WRITES)


@pytest.mark.parametrize(
    ("name", "args", "needle"),
    [
        ("electives_apply", {"course_ids": ["cat-1"], "dry_run": True}, '"sent": false'),
        ("electives_choose_schedule", {"course_id": COURSE_A, "group_ids": [GROUP_C]}, '"sent": true'),
        ("electives_withdraw", {"course_ids": [COURSE_A], "dry_run": True}, '"deselected": true'),
    ],
)
def test__mcp__electives_writes(name: str, args: dict[str, Any], needle: str) -> None:
    # Arrange
    server = build_server(electives=make_electives(FakeCourseSelect()))

    # Act
    res = asyncio.run(server.call_tool(name, args))

    # Assert
    assert needle in res.content[0].text


def test__mcp__electives_write__refusal_is_readable() -> None:
    server = build_server(electives=make_electives(FakeCourseSelect()))
    with pytest.raises(ToolError, match="already a request"):
        asyncio.run(server.call_tool("electives_apply", {"course_ids": [COURSE_A]}))


@pytest.mark.parametrize(
    ("name", "args", "needle"),
    [
        ("electives_whoami", {}, "Test Student"),
        ("electives_list_operations", {}, OP),
        ("electives_get_campaign", {}, '"wave": 2'),
        ("electives_list_courses", {}, "Data Engineering"),
        ("electives_get_study_plan", {"op_id": OP}, "Variable part"),
        ("electives_get_request_history", {}, "Принята"),
        ("electives_list_catalog", {}, "Venture Capital"),
        ("electives_list_magolego", {"only_free": True, "module": 3, "search": "mvp", "limit": 5}, '"total": 1'),
        ("electives_get_schedule", {"proposal_id": COURSE_A}, "Лекция"),
    ],
)
def test__mcp__electives_calls__return_data(name: str, args: dict[str, Any], needle: str) -> None:
    # Arrange
    server = build_server(electives=make_electives(FakeCourseSelect()))

    # Act
    res = asyncio.run(server.call_tool(name, args))

    # Assert
    assert not res.is_error
    assert needle in res.content[0].text


def test__mcp__expired__readable_tool_error() -> None:
    # Arrange
    server = build_server(electives=make_electives(FakeCourseSelect(token="f" * 32)))

    # Act / Assert
    with pytest.raises(ToolError, match="hse-lms electives token"):
        asyncio.run(server.call_tool("electives_whoami", {}))


def test__mcp__default_client_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange: no token anywhere, the lazily built client explains what to do
    server = build_server()

    # Act / Assert
    with pytest.raises(ToolError, match="HSE_LMS_ELECTIVES_TOKEN"):
        asyncio.run(server.call_tool("electives_whoami", {}))


# ---------------------------------------------------------------- all tabs, minor, group load


def test__catalog__places_from_quota_call() -> None:
    res = make_electives(FakeCourseSelect()).catalog(3)
    assert {c.id: c.places for c in res.courses} == {"cat-1": 12, "cat-2": 0}
    assert res.total == 2


def test__catalog__empty_tab__no_quota_call() -> None:
    fake = FakeCourseSelect()
    assert make_electives(fake).catalog(2).courses == []
    assert not any(r.url.path.endswith("disciplines2_q") for r in fake.calls)


def test__study_plan__places_on_courses() -> None:
    plan = make_electives(FakeCourseSelect()).study_plan()
    assert {s.course_id: s.places for s in plan.sections if s.kind == "course"} == {COURSE_A: 5, fe.SLOT: None}


def test__schedule__group_load_from_peo() -> None:
    fake = FakeCourseSelect()
    (sched,) = make_electives(fake).schedule(COURSE_A)
    a = next(g for g in sched.groups if g.id == GROUP_A)
    c = next(g for g in sched.groups if g.id == fe.GROUP_C)
    assert (a.quota, a.filled, a.waiting) == (1, 2, 4)
    assert (c.quota, c.filled) == (5, None)
    peo = [r for r in fake.calls if r.url.path.endswith("/schedule/peo")]
    assert json.loads(peo[0].content) == [COURSE_A]


def test__apply__other_tab__found_and_sent_with_its_tab() -> None:
    fake = FakeCourseSelect()
    res = make_electives(fake).apply(["add-1", "cat-1"], dry_run=True)
    assert res.requests == [
        {"result": [{"id": "cat-1", "deselected": False}], "tab_id": 3},
        {"result": [{"id": "add-1", "deselected": False}], "tab_id": 6},
    ]
    assert res.courses == ["Extra Course", "Venture Capital"]


def test__apply__only_given_tab__other_tabs_not_searched() -> None:
    el = make_electives(FakeCourseSelect())
    with pytest.raises(ValueError, match="not on offer in catalog tab 3: add-1"):
        el.apply(["add-1"], tab_id=3, dry_run=True)


def test__apply__minor__tab_8_with_parent() -> None:
    res = make_electives(FakeCourseSelect()).apply(
        ["minor-1"], minor_slot=fe.MINOR_SLOT, minor_parent="9", dry_run=True
    )
    assert res.requests == [{"result": [{"id": "minor-1", "deselected": False}], "tab_id": 8, "parent_id": "9"}]


def test__apply__minor_slot_without_parent__value_error() -> None:
    with pytest.raises(ValueError, match="minor_parent"):
        make_electives(FakeCourseSelect()).apply(["minor-1"], minor_slot=fe.MINOR_SLOT, dry_run=True)


def test__minor_plan__chosen_minor_and_slots() -> None:
    fake = FakeCourseSelect(minor_chosen=[{"id": "m-1", "name": "Minor"}])
    plan = make_electives(fake).minor_plan()
    assert plan["tree_minor"] == [{"id": fe.MINOR_SLOT, "id_sp": 9}]
    assert plan["selectedminor_o"][0]["id"] == "m-1"


def test__minor__unknown_slot__lms_error() -> None:
    with pytest.raises(LmsError, match="no such minor"):
        make_electives(FakeCourseSelect()).minor("nope")


def test__courses__minor_rows_merged() -> None:
    fake = FakeCourseSelect(minor_rows=[{"id": "minor-1", "name": "Minor Course", "enroll_status_name": "Принята"}])
    courses = {c.id: c for c in make_electives(fake).courses().courses}
    assert courses["minor-1"].status == "Принята"


def test__mcp__electives_get_minor_and_apply_options() -> None:
    server = build_server(electives=make_electives(FakeCourseSelect()), disabled_tools="", read_only=False)

    def text(name: str, args: dict[str, Any]) -> str:
        return "\n".join(c.text for c in asyncio.run(server.call_tool(name, args)).content)

    assert '"tree_minor"' in text("electives_get_minor", {})
    assert "Minor Course" in text("electives_get_minor", {"slot_id": fe.MINOR_SLOT})
    out = text(
        "electives_apply",
        {"course_ids": ["minor-1"], "minor_slot": fe.MINOR_SLOT, "minor_parent": "9", "dry_run": True},
    )
    assert '"tab_id": 8' in out or '"tab_id":8' in out
