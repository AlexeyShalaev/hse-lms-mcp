"""Personal cabinet (lk.hse.ru): SSO token, profile, timetable, grants, notifications, claims; CLI and MCP."""

from __future__ import annotations

import asyncio
import json
import stat
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from hse_lms import Lk, Lms, LmsError, LoginError, SessionExpiredError, cli
from hse_lms.lk import _claims
from hse_lms.mcp_server import build_server
from tests.unit.fake_lk import D0, EMAIL, PERSON, FakeLk, jwt, make_lk

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------- session


def test__login__sso__token_from_landing_page() -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    lk = make_lk(fake)

    # Act
    grants = lk.grants()

    # Assert
    assert grants[0].name == "Академическая стипендия"
    assert fake.password_posts == 0
    assert fake.lk_logins == 1
    assert lk.email == EMAIL
    assert repr(lk) == f"Lk(email={EMAIL!r})"


def test__login__sso_dead__password_once() -> None:
    fake = FakeLk()
    assert make_lk(fake, username="s@edu.hse.ru", password="right").login() == "password"
    assert fake.password_posts == 1


def test__login__no_credentials__session_expired(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("HSE_LMS_USERNAME", "HSE_LMS_PASSWORD", "HSE_LMS_PASSWORD_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))
    with pytest.raises(SessionExpiredError):
        make_lk(FakeLk()).grants()


def test__token_file__saved_600_and_reused(tmp_path: Path) -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    session = tmp_path / "session.json"

    # Act
    make_lk(fake, session_file=session).grants()
    again = make_lk(fake, session_file=session)
    again.grants()

    # Assert
    token_file = tmp_path / "lk.json"
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert fake.lk_logins == 1
    assert again.email == EMAIL


def test__token_file__stale_token_ignored(tmp_path: Path) -> None:
    (tmp_path / "lk.json").write_text(json.dumps({"access_token": jwt(ttl=-10)}))
    fake = FakeLk(sso_alive=True)
    make_lk(fake, session_file=tmp_path / "session.json").grants()
    assert fake.lk_logins == 1


def test__token__rejected__new_one_via_sso_once() -> None:
    # Arrange: a token the server does not know (revoked)
    fake = FakeLk(sso_alive=True)
    lms = Lms(transport=fake.transport(), min_interval=0, session_file=None, use_keyring=False)
    lk = Lk(lms, token=f" {jwt()} ")

    # Act
    lk.grants()

    # Assert
    assert fake.lk_logins == 1


def test__default_lms_created(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HSE_LMS_HOME", str(tmp_path))
    lk = Lk(session_file=None, use_keyring=False)
    assert isinstance(lk.lms, Lms)
    assert lk.email is None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"land_path": "/"}, "unexpected landing page"),
        ({"land_html": "<html>no token</html>"}, "no access token"),
    ],
)
def test__login__bad_landing__login_error(change: dict[str, Any], message: str) -> None:
    fake = FakeLk(sso_alive=True, **change)
    with pytest.raises(LoginError, match=message):
        make_lk(fake).login()


def test__claims__garbage_token() -> None:
    assert _claims("not-a-jwt") == {}
    assert _claims("a.!!!.c") == {}
    assert _claims("a.WzFd.c") == {}  # payload is a list


# ---------------------------------------------------------------- reading


def test__profile__harmless_fields_and_programs() -> None:
    # Act
    p = make_lk(FakeLk(sso_alive=True)).profile()

    # Assert
    assert p.name == "Студентов Тест"
    assert p.email == EMAIL
    assert p.roles == ["dpo", "stud"]
    assert "+7" not in p.model_dump_json()
    current, past = p.programs
    assert (current.group, current.gpa, current.place, current.campus) == ("МТСТ261", "8.5", "3 / 40", "Москва")
    assert (past.course, past.place, past.status) == (None, "7", "Выпуск")


def test__schedule__weeks_joined_filtered_sorted() -> None:
    # Act
    lessons = make_lk(FakeLk(sso_alive=True)).schedule(D0, days=14)

    # Assert
    assert [(x.day.day, x.begin, x.name) for x in lessons] == [
        (17, "19:40", "Seminar"),
        (19, "11:10", "Formal methods"),
        (19, "13:00", "Formal methods"),
        (26, "11:10", "Formal methods"),
    ]
    assert lessons[1].links == ["Zoom: https://z.example/1"]
    assert (lessons[0].room, lessons[0].lecturer, lessons[0].stream) == ("D510", "Иванов Иван Иванович", "СПИ 1 курс")


def test__schedule__defaults_and_clamp() -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    lk = make_lk(fake)

    # Act
    lk.schedule(days=0)
    lk.schedule(D0, days=1000)

    # Assert
    calls = [p for _, h, p in fake.log if h == "lk.hse.ru" and p == "/api/get-myschedule"]
    assert len(calls) == 1 + 9  # one week, then 62 days in 7-day steps


def test__grants() -> None:
    (g,) = make_lk(FakeLk(sso_alive=True)).grants()
    assert (g.order, g.expires) == ("Приказ 1 от 01.09.2026", date(2027, 1, 1))


def test__notifications__text_links_unread() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    all_ = lk.notifications()
    unread = lk.notifications(unread_only=True)
    two = lk.notifications(limit=2)

    # Assert
    first, plain, old = all_.items
    assert (all_.total, all_.unread) == (3, 1)
    assert first.text == "Изменился статус заявки №2514837."
    assert first.links == ["https://bpm.hse.ru/Runtime/Form/X/?RequestGUID=g"]
    assert (first.important, first.read, first.day) == (True, False, date(2026, 12, 1))
    assert (plain.text, plain.day) == ("just text & more", None)
    assert old.text == ""
    assert [n.id for n in unread.items] == [3]
    assert len(two.items) == 2


def test__news__entities_decoded_and_limited() -> None:
    news = make_lk(FakeLk(sso_alive=True)).news()
    assert news[0].title == "«Научная инициатива»"
    assert news[0].day == date(2026, 12, 16)
    assert news[1].url is None
    assert make_lk(FakeLk(sso_alive=True)).news(limit=1)[0].url == "https://www.hse.ru/news/1.html"


def test__claims__own_username_system_and_extra() -> None:
    # Act
    bpm, pmo = make_lk(FakeLk(sso_alive=True)).claims()

    # Assert
    assert (bpm.number, bpm.state, bpm.active, bpm.system) == ("2514837", "Удалено", False, "bpm.hse.ru")
    assert bpm.url == "https://bpm.hse.ru/Runtime/Runtime/Form/ARMY__f__RequestByStudentView/?RequestGUID=g"
    assert bpm.created is not None
    assert bpm.updated is None
    assert bpm.executor is None
    assert bpm.extra == {"priority": "high"}
    assert (pmo.title, pmo.active, pmo.system) == ("Выписка", True, "pmo.hse.ru")


def test__tasks__other_shape() -> None:
    (t,) = make_lk(FakeLk(sso_alive=True)).tasks(limit=1)
    assert (t.number, t.title, t.active, t.system, t.extra) == ("5", "Согласовать", True, None, {"step": "2"})


def test__claims__token_without_email__error() -> None:
    with pytest.raises(LmsError, match="no e-mail"):
        make_lk(FakeLk(sso_alive=True, token_email=None)).claims()


def test__sections__pages_only_dpo_hidden() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    pages = lk.sections()
    everything = lk.sections(include_dpo=True)

    # Assert
    assert [(s.id, s.name, s.in_menu) for s in pages] == [(1, "Главная", True), (29, "Расписание", True)]
    assert pages[0].widgets == ["Баннер", "elk.main.schedule"]
    assert [s.id for s in everything] == [1, 29, 529]


@pytest.mark.parametrize(
    ("path", "message"),
    [("nope", "not found"), ("boom", "HTTP 500"), ("broken", "did not return JSON")],
)
def test__get__errors(path: str, message: str) -> None:
    with pytest.raises(LmsError, match=message):
        make_lk(FakeLk(sso_alive=True)).get(path)


# ---------------------------------------------------------------- CLI


@pytest.fixture
def cli_fake(monkeypatch: pytest.MonkeyPatch) -> FakeLk:
    fake = FakeLk(sso_alive=True)

    def factory(**kwargs: Any) -> Lms:
        kwargs["session_file"] = None
        return Lms(transport=fake.transport(), min_interval=0, use_keyring=False, **kwargs)

    monkeypatch.setattr(cli, "Lms", factory)
    return fake


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["lk", "profile"], '"group": "МТСТ261"'),
        (["lk", "schedule", "--from", "2026-12-17", "--days", "3"], "Sat 19.12 11:10-12:30 | D510   | Лекция"),
        (["--json", "lk", "schedule", "--from", "2026-12-17"], '"name": "Seminar"'),
        (["lk", "grants"], "Академическая стипендия"),
        (["lk", "notifications", "--unread"], '"total": 1'),
        (["lk", "news", "--limit", "1"], "2026-12-16 «Научная инициатива»"),
        (["--json", "lk", "news"], '"title": "Second"'),
        (["lk", "claims"], "2514837    26.08.2026 Удалено      bpm.hse.ru"),
        (["--json", "lk", "tasks"], '"number": "5"'),
        (["lk", "sections"], "   29  Расписание  (schedule)"),
        (["--json", "lk", "sections", "--all"], '"Корзина"'),
        (["lk", "next"], "Sat 19.12 09:30-12:30 | D510   | Лекция       | A"),
        (["--json", "lk", "next"], '"name": "B"'),
        (["lk", "unread"], "1"),
        (["lk", "important"], '"id": 3'),
        (["lk", "announcements", "--unread"], "    13 * Pinned"),
        (["--json", "lk", "announcements"], '"source": "Учебный офис"'),
        (["lk", "news-item", "elk-news-1"], '"title": "Новость ЕЛК"'),
        (["lk", "contacts"], "     101  Петров Пётр Петрович  <ppetrov@hse.example>  Доцент, Департамент"),
        (["--json", "lk", "contacts"], '"in_contacts": true'),
        (["lk", "staff", "Петров"], "1 people"),
        (["--json", "lk", "staff", "--unit", "7"], '"room": "S101"'),
        (["lk", "person", "101"], '"chief": "Главный Иван"'),
        (["lk", "person", "ppetrov@hse.example"], '"phone_internal": "12345"'),
        (["lk", "units"], "     1  Факультет  (100 people)"),
        (["lk", "units", "--search", "фак"], "in НИУ ВШЭ"),
        (["lk", "units", "--path", "2"], "              2  Институт"),
        (["--json", "lk", "units", "--parent", "1"], '"name": "Институт"'),
        (["lk", "services"], "  2986  Центр сервиса «Студент»  [folder: ELK  - ELK_CSS_DOOR]"),
        (["--json", "lk", "services", "ELK  - ELK_CSS_DOOR"], '"folder": "ELK  - ELK_CSS_DOOR/certificates"'),
        (["lk", "services", "ELK  - ELK_CSS_DOOR"], "[form: student-service-first type 14605]"),
        (["lk", "services", "--search", "справка"], "(Центр сервиса «Студент» / Получение документов)"),
        (["lk", "services", "--mine"], "Моя ссылка"),
        (["--json", "lk", "services", "--popular", "personal"], '"form_type": "14605"'),
        (["lk", "form", "/student-service/student-service-first?components=14624"], "- Основание [reason] (required"),
        (["--json", "lk", "form", "student-service-first", "--type", "14624", "--all"], '"name": "passport"'),
        (["lk", "faq"], "elk              Работа в ЕЛК"),
        (["lk", "faq", "elk"], "Q: Как подать заявку?"),
        (["--json", "lk", "faq", "--search", "справка"], '"question": "Справка"'),
        (["lk", "faq", "--search", "справка"], "A: Закажите"),
    ],
)
def test__cli__lk(cli_fake: FakeLk, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str) -> None:
    cli.main(argv)
    assert expected in capsys.readouterr().out


# ---------------------------------------------------------------- more reading


def test__next_classes__sorted_and_empty_day() -> None:
    # Act
    lessons = make_lk(FakeLk(sso_alive=True)).next_classes()
    none = make_lk(FakeLk(sso_alive=True, soon=False)).next_classes()

    # Assert
    assert [(x.day.day, x.begin, x.name) for x in lessons] == [(19, "09:30", "A"), (19, "13:00", "B")]
    assert none == []


def test__notifications__count_and_important() -> None:
    lk = make_lk(FakeLk(sso_alive=True))
    assert lk.unread_count() == 1
    (top,) = lk.important_notifications()
    assert (top.id, top.important, top.links) == (3, True, ["https://bpm.hse.ru/Runtime/Form/X/?RequestGUID=g"])


def test__announcements__pinned_first_text_links_unread() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    everything = lk.announcements()
    unread = lk.announcements(unread_only=True, limit=1)

    # Assert
    assert everything.total == 4
    assert [a.id for a in everything.items] == [13, 12, 11]
    pinned, news, _ = everything.items
    assert (pinned.pinned, pinned.source, pinned.published) == (True, "Ректорат", None)
    assert (news.important, news.category, news.source, news.summary) == (True, "Учёба", "Учебный офис", "Кратко")
    assert news.text == "Подробнее здесь"
    assert news.links == ["https://www.hse.ru/x", "Открыть: https://lk.hse.ru/y"]
    assert news.published is not None
    assert [a.id for a in unread.items] == [13]


def test__news_item__internal_only() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    item = lk.news_item("/news/elk-news-1")

    # Assert
    assert (item.title, item.day, item.tags) == ("Новость ЕЛК", date(2026, 12, 1), ["#елк", "#сервисы"])
    assert (item.text, item.links) == ("Текст ссылка", ["https://lk.hse.ru/z"])
    assert lk.news_item("missing").title == ""
    with pytest.raises(ValueError, match="another site"):
        lk.news_item("https://www.hse.ru/news/1.html")


def test__people__work_contacts_only() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    (contact,) = lk.contacts()
    found = lk.staff("  Петров ")
    card = lk.person(user_id=101)
    by_mail = lk.person(email=PERSON["email"])

    # Assert
    assert (contact.name, contact.in_contacts, contact.room, contact.phone_internal) == (
        "Петров Пётр Петрович",
        True,
        "S101",
        "12345",
    )
    assert (found.total, found.items[0].id, found.items[0].in_contacts) == (1, 101, True)
    assert (card.room, card.positions[0].chief, card.positions[0].acting, card.positions[0].main) == (
        "S2",
        "Главный Иван",
        True,
        True,
    )
    assert by_mail.email == PERSON["email"]
    dumped = card.model_dump_json()
    assert "1980" not in dumped
    assert "private@" not in dumped
    assert "+70000000001" not in dumped


def test__people__errors() -> None:
    lk = make_lk(FakeLk(sso_alive=True))
    with pytest.raises(ValueError, match="name to search"):
        lk.staff(" ")
    with pytest.raises(ValueError, match="user_id or email"):
        lk.person()
    with pytest.raises(LmsError, match="no such person"):
        lk.person(user_id=5)


def test__units() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    top = lk.units()
    inside = lk.units(1)
    (found,) = lk.search_units(" фак ")
    (path,) = lk.unit_tree(2)

    # Assert
    assert [(u.id, u.code, u.sub_units, u.staff) for u in top] == [(1, "F", 2, 100), (2, None, 0, None)]
    assert [u.id for u in inside] == [2]
    assert found.parents == [
        "НИУ ВШЭ",
    ]
    assert [c.name for c in path.children] == ["Институт"]
    with pytest.raises(LmsError, match="too short"):
        lk.search_units("x")
    with pytest.raises(ValueError, match="empty"):
        lk.search_units("")


def test__services__catalog_levels_forms_links() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    root = lk.services()
    sub = lk.services("/ELK  - ELK_CSS_DOOR/")

    # Assert
    folder, pmo, mail = root.items
    assert (root.folder, folder.folder, folder.kind, folder.description) == (
        None,
        "ELK  - ELK_CSS_DOOR",
        "folder",
        None,
    )
    assert (pmo.external, pmo.favorite, pmo.folder) == (True, True, None)
    assert mail.external is True
    assert (sub.folder, sub.breadcrumbs) == ("ELK  - ELK_CSS_DOOR", ["Центр сервиса «Студент»"])
    form, child, absolute, process = sub.items
    assert (form.form_slug, form.form_type, form.external) == ("student-service-first", "14605", False)
    assert child.folder == "ELK  - ELK_CSS_DOOR/certificates"
    assert absolute.folder == "abs-folder"
    assert (process.form_slug, process.form_type) == ("other-form", "77")


def test__services__search_mine_popular() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    (hit,) = lk.search_services("справка")
    fav, own = lk.my_services()
    popular = lk.popular_services(limit=1)
    fallback = make_lk(FakeLk(sso_alive=True, ranking=False)).popular_services()
    personal = make_lk(FakeLk(sso_alive=True, ranking=False)).popular_services("personal")

    # Assert
    assert (hit.name, hit.description, hit.form_type, hit.path) == (
        "Справка-вызов",
        "Для работодателя",
        "14624",
        "Центр сервиса «Студент» / Получение документов",
    )
    assert (fav.favorite, fav.custom, own.custom, own.favorite) == (True, False, True, None)
    assert [p.id for p in popular] == [3288]
    assert [p.id for p in fallback] == [3288]
    assert personal == []
    with pytest.raises(ValueError, match="empty"):
        lk.search_services(" ")


def test__claim_form__fields_of_type() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    form = lk.claim_form("https://lk.hse.ru/student-service/student-service-first?x=1&components=14624")
    every = lk.claim_form("student-service-first", "99", all_fields=True)
    plain = lk.claim_form("student-service-first")

    # Assert
    assert (form.slug, form.form_type, form.total_fields, form.allowed, form.limit) == (
        "student-service-first",
        "14624",
        6,
        True,
        None,
    )
    assert [f.name for f in form.fields] == ["reason", "scan", "comment"]
    reason, scan, _ = form.fields
    assert (reason.title, reason.title_en, reason.description, reason.required) == (
        "Основание",
        "Ground",
        "Выберите",
        True,
    )
    assert [(o.value, o.label) for o in reason.options] == [("Аттестация", "Аттестация"), ("2", "2")]
    assert (scan.file, scan.for_type) == (True, True)
    assert (
        form.note
        == "Filing a request is done in the browser: https://lk.hse.ru/student-service/student-service-first?components=14624"
    )
    by_name = {f.name: f for f in every.fields}
    assert by_name["components"].hidden is True
    assert (by_name["passport"].for_type, by_name["reason"].for_type) == (True, False)
    assert (by_name["program"].prefilled, by_name["program"].depends_on, by_name["program"].for_type) == (
        True,
        ["components"],
        False,
    )
    assert [f.for_type for f in plain.fields] == [None] * len(plain.fields)


@pytest.mark.parametrize(
    ("limit", "allowed", "text"),
    [
        ({"allowed": False, "limited": True, "messageRu": "Не больше одной в месяц"}, False, "Не больше одной в месяц"),
        (
            {"limited": True, "left": 1, "max": 2, "nextDate": "2027-01-01"},
            True,
            "1 of 2 requests left; the count resets on 2027-01-01",
        ),
        ({"limited": True, "left": 0, "max": 1}, True, "0 of 1 requests left"),
        ({"allowed": False, "activeClaim": {"number": "C-1"}}, False, "a request of this type is already open: C-1"),
        (None, None, None),
    ],
)
def test__claim_form__limit(limit: dict[str, Any] | None, allowed: bool | None, text: str | None) -> None:
    form = make_lk(FakeLk(sso_alive=True, limit=limit)).claim_form("student-service-first", "14624")
    assert (form.allowed, form.limit) == (allowed, text)


def test__claim_form__limit_not_an_object() -> None:
    lk = make_lk(FakeLk(sso_alive=True))
    lk.get = lambda path, params=None: [] if "limit-status" in path else Lk.get(lk, path, params)  # type: ignore[method-assign]
    assert lk.claim_form("dict-source").allowed is None


@pytest.mark.parametrize(
    ("ref", "error", "message"),
    [
        ("https://lk.hse.ru/services", ValueError, "not a request form"),
        ("broken", LmsError, "not valid JSON"),
        ("empty", LmsError, "no fields"),
        ("unknown", LmsError, "no fields"),
    ],
)
def test__claim_form__errors(ref: str, error: type[Exception], message: str) -> None:
    with pytest.raises(error, match=message):
        make_lk(FakeLk(sso_alive=True)).claim_form(ref)


def test__faq() -> None:
    # Arrange
    lk = make_lk(FakeLk(sso_alive=True))

    # Act
    root = lk.faq()
    elk = lk.faq("/elk/")
    (found,) = lk.search_faq(" справка ")

    # Assert
    assert [(c.url, c.description) for c in root.categories] == [("elk", "Как зайти"), ("https://faq.example", None)]
    assert (elk.category, elk.breadcrumbs) == ("elk", ["Работа в ЕЛК"])
    (item,) = elk.items
    assert (item.question, item.answer, item.links, item.tags) == (
        "Как подать заявку?",
        "Откройте сервисы",
        ["https://lk.hse.ru/services"],
        ["#заявки"],
    )
    assert (found.category, found.tags) == ("Работа в ЕЛК", [])
    with pytest.raises(ValueError, match="empty"):
        lk.search_faq("")


def test__get__root_path_and_forbidden() -> None:
    lk = make_lk(FakeLk(sso_alive=True, limit=None))
    with pytest.raises(LmsError, match="HTTP 403 for /rest-api/camunda-gateway/claims/limit-status: this account"):
        lk.get("/rest-api/camunda-gateway/claims/limit-status", {"processDefinitionKey": "studservice-mainProcess"})


# ---------------------------------------------------------------- writing


def test__writes__dry_run_sends_nothing() -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    lk = make_lk(fake)

    # Act
    plans = [
        lk.mark_notification_read(3, dry_run=True),
        lk.mark_announcement_read(12, read=False, dry_run=True),
        lk.add_contact(101, dry_run=True),
        lk.remove_contact(101, dry_run=True),
        lk.add_favorite_service(3288, dry_run=True),
        lk.remove_favorite_service(3288, dry_run=True),
        lk.send_feedback("  Не открывается расписание  ", dry_run=True),
    ]

    # Assert
    assert fake.writes == []
    assert not any(p.sent for p in plans)
    assert [(p.method, p.path, p.params, p.body) for p in plans[:6]] == [
        ("POST", "set-notification-read", {}, {"id": 3}),
        ("POST", "set-announcement-read", {}, {"id": 12, "is_read": False}),
        ("POST", "set-mycontact", {}, {"user_id": 101}),
        ("DELETE", "delete-mycontact", {"user_id": 101}, {}),
        ("POST", "set-myservice", {}, {"service_id": 3288}),
        ("DELETE", "delete-myservice", {"service_id": 3288}, {}),
    ]
    assert plans[1].action == "announcement-unread"
    assert plans[2].target == "Петров Пётр Петрович <ppetrov@hse.example>"
    feedback = plans[6]
    assert feedback.body == {
        "email": EMAIL,
        "fio": "Студентов Тест",
        "text": "Не открывается расписание",
        "topic": "elk",
    }
    assert feedback.target == "Вопрос по ЕЛК"


def test__writes__sent() -> None:
    # Arrange
    fake = FakeLk(sso_alive=True)
    lk = make_lk(fake)

    # Act
    done = [
        lk.mark_notification_read(3),
        lk.mark_announcement_read(12),
        lk.add_contact(101),
        lk.remove_contact(101),
        lk.add_favorite_service(3288),
        lk.remove_favorite_service(3288),
        lk.send_feedback("Вопрос", topic="postgraduate"),
    ]

    # Assert
    assert all(d.sent for d in done)
    assert [(m, p) for m, p, _, _ in fake.writes] == [
        ("POST", "set-notification-read"),
        ("POST", "set-announcement-read"),
        ("POST", "set-mycontact"),
        ("DELETE", "delete-mycontact"),
        ("POST", "set-myservice"),
        ("DELETE", "delete-myservice"),
        ("POST", "send-feedback"),
    ]
    assert fake.writes[3][2] == {"user_id": "101"}
    assert fake.writes[3][3] is None
    assert fake.writes[6][3]["topic"] == "postgraduate"
    assert done[6].target == "Вопрос по ЛК аспиранта"


def test__writes__refused() -> None:
    lk = make_lk(FakeLk(sso_alive=True))
    with pytest.raises(LmsError, match="HTTP 500 for POST /api/set-notification-read; nothing changed"):
        lk.mark_notification_read(999)
    with pytest.raises(LmsError, match="HTTP 500 for DELETE /api/delete-mycontact"):
        lk.remove_contact(999)
    with pytest.raises(LmsError, match="did not accept feedback: jira is down"):
        lk.send_feedback("fail")
    with pytest.raises(ValueError, match="empty text"):
        lk.send_feedback("   ")
    with pytest.raises(ValueError, match="longer than"):
        lk.send_feedback("x" * 5001)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["lk", "mark-read", "3", "--dry-run"], "dry run, nothing sent. notification-read: notification 3"),
        (["--json", "lk", "mark-announcement", "12", "--unread", "--dry-run"], '"is_read": false'),
        (["lk", "add-contact", "101", "--yes"], "sent. contact-add: Петров Пётр Петрович <ppetrov@hse.example>"),
        (["lk", "remove-contact", "101", "--yes"], "sent. contact-remove"),
        (["lk", "add-service", "3288", "--yes"], "sent. service-add: service 3288"),
        (["--json", "lk", "remove-service", "3288", "--yes"], '"sent": true'),
        (["lk", "feedback", "Привет", "--dry-run"], "---\nПривет\n---\nsigned: Студентов Тест <student@edu.hse.ru>"),
        (["lk", "feedback", "Привет", "--yes"], "the cabinet team answers by e-mail"),
    ],
)
def test__cli__lk_writes(cli_fake: FakeLk, capsys: pytest.CaptureFixture[str], argv: list[str], expected: str) -> None:
    cli.main(argv)
    assert expected in capsys.readouterr().out


def test__cli__lk_feedback_file_and_confirm(
    cli_fake: FakeLk, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Arrange
    text = tmp_path / "msg.txt"
    text.write_text("Из файла")
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    answers = iter(["n", "да"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))

    # Act
    cli.main(["lk", "feedback", "--file", str(text)])
    first = capsys.readouterr().out
    cli.main(["lk", "mark-read", "3"])
    second = capsys.readouterr().out

    # Assert
    assert "not sent" in first
    assert "sent. notification-read" in second
    assert [p for _, p, _, _ in cli_fake.writes] == ["set-notification-read"]


def test__cli__lk_write_without_terminal_or_text(cli_fake: FakeLk, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="without a terminal"):
        cli.main(["lk", "mark-read", "3"])
    with pytest.raises(SystemExit, match="give the text"):
        cli.main(["lk", "feedback", "--yes"])
    assert cli_fake.writes == []


# ---------------------------------------------------------------- MCP


def _text(result: Any) -> str:
    return "\n".join(c.text for c in result.content)


def test__mcp__lk_tools_work() -> None:
    # Arrange
    server = build_server(lms=make_lk(FakeLk(sso_alive=True)).lms)

    # Act
    tools = {t.name: t for t in asyncio.run(server.list_tools()) if t.name.startswith("lk_")}
    reads: dict[str, dict[str, Any]] = {
        "lk_get_profile": {},
        "lk_get_schedule": {"start": "2026-12-17", "days": 3},
        "lk_list_grants": {},
        "lk_list_notifications": {"unread_only": True},
        "lk_list_news": {"limit": 1},
        "lk_list_claims": {},
        "lk_list_tasks": {},
        "lk_list_sections": {},
        "lk_get_next_classes": {},
        "lk_list_important_notifications": {},
        "lk_list_announcements": {"unread_only": True},
        "lk_get_news_item": {"url": "elk-news-1"},
        "lk_list_contacts": {},
        "lk_search_staff": {"query": "Петров"},
        "lk_get_person": {"user_id": 101},
        "lk_list_units": {},
        "lk_get_unit_tree": {"unit_id": 2},
        "lk_list_services": {},
        "lk_search_services": {"query": "справка"},
        "lk_get_claim_form": {"service": "student-service-first", "form_type": "14624"},
        "lk_get_faq": {"category": "elk"},
        "lk_search_faq": {"query": "справка"},
    }
    writes: dict[str, dict[str, Any]] = {
        "lk_mark_notification_read": {"notification_id": 3, "dry_run": True},
        "lk_mark_announcement_read": {"announcement_id": 12, "dry_run": True},
        "lk_add_contact": {"user_id": 101, "dry_run": True},
        "lk_remove_contact": {"user_id": 101, "dry_run": True},
        "lk_add_favorite_service": {"service_id": 3288, "dry_run": True},
        "lk_remove_favorite_service": {"service_id": 3288, "dry_run": True},
        "lk_send_feedback": {"text": "Вопрос", "dry_run": True},
    }
    out = {name: _text(asyncio.run(server.call_tool(name, args))) for name, args in {**reads, **writes}.items()}
    extra = {
        "units_search": _text(asyncio.run(server.call_tool("lk_list_units", {"search": "фак"}))),
        "mine": _text(asyncio.run(server.call_tool("lk_list_services", {"mine": True}))),
        "popular": _text(asyncio.run(server.call_tool("lk_list_services", {"popular": "global"}))),
    }

    # Assert
    assert set(tools) == set(reads) | set(writes)
    assert all(tools[n].annotations.read_only_hint is True for n in reads)
    assert all(tools[n].annotations.destructive_hint is True for n in writes)
    assert "МТСТ261" in out["lk_get_profile"]
    assert "Formal methods" in out["lk_get_schedule"]
    assert "bpm.hse.ru" in out["lk_list_claims"]
    assert "Pinned" in out["lk_list_announcements"]
    assert "Главный Иван" in out["lk_get_person"]
    assert "Факультет" in out["lk_list_units"]
    assert "НИУ ВШЭ" in extra["units_search"]
    assert "Моя ссылка" in extra["mine"]
    assert "3288" in extra["popular"]
    assert "student-service-first" in out["lk_search_services"]
    assert "Основание" in out["lk_get_claim_form"]
    assert "Как подать заявку?" in out["lk_get_faq"]
    assert all('"sent": false' in out[n] for n in writes)


def test__mcp__lk_writes_gone_when_read_only() -> None:
    server = build_server(lms=make_lk(FakeLk(sso_alive=True)).lms, read_only=True)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert "lk_get_claim_form" in names
    assert not names & {"lk_send_feedback", "lk_add_contact", "lk_mark_notification_read"}
