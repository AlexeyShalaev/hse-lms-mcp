"""Read-only API of the client against the fake LMS."""

from __future__ import annotations

from pathlib import Path

import pytest

from hse_lms import LmsError, MethodNotAvailableError, UnsafeRedirectError
from tests.unit.fake_lms import PDF, QUIZ_VIEW, FakeLms, make_lms

pytestmark = pytest.mark.unit


def test__courses__several_pages__returns_all_of_them() -> None:
    # Act
    courses = make_lms(FakeLms()).courses("all")

    # Assert
    assert [(c.id, c.fullname, c.progress) for c in courses] == [(10, "Systems Analysis", 50), (11, "Architecture", 50)]
    assert courses[0].start is not None
    assert courses[0].end is None


def test__course__state__sorted_sections_and_only_visible_modules() -> None:
    # Act
    contents = make_lms(FakeLms()).course(10)

    # Assert
    assert [s.number for s in contents.sections] == [0, 1]
    general = contents.sections[0]
    assert [(m.cmid, m.type) for m in general.modules] == [(101, "forum"), (102, "assign"), (106, "page")]
    assert general.modules[2].restricted
    label = contents.sections[1].modules[1]
    assert (label.type, label.url, label.text) == ("label", None, None)


def test__course__include_text__adds_label_texts_and_summaries() -> None:
    # Act
    contents = make_lms(FakeLms()).course(10, include_text=True)

    # Assert
    week = contents.sections[1]
    assert week.summary == "Read chapter 1"
    assert week.modules[1].text == "Welcome to the course"


def test__deadlines__calendar_events__parsed_with_cmid_and_action() -> None:
    # Act
    first, second = make_lms(FakeLms(), timezone="Europe/Moscow").deadlines()

    # Assert
    assert (first.cmid, first.type, first.actionable, first.action) == (102, "assign", True, "Add submission")
    assert first.due.utcoffset() is not None
    assert first.due.hour == 18
    assert (second.cmid, second.actionable, second.url) == (None, False, None)


def test__module__assign__has_submission_status() -> None:
    # Act
    detail = make_lms(FakeLms()).module(102, "assign")

    # Assert
    assert detail.title == "Homework 1"
    assert detail.dates == ["Due: Monday, 8 December 2026, 21:00"]
    assert detail.description == "Upload a PDF."
    assert detail.submission is not None
    assert not detail.submission.submitted
    assert detail.submission.can_edit


def test__module__type_seen_in_course__can_be_omitted() -> None:
    # Arrange
    lms = make_lms(FakeLms())
    lms.course(10)

    # Act
    detail = lms.module(106)

    # Assert
    assert (detail.type, detail.text) == ("page", "Ten weeks.")


def test__module__unknown_type__raises_value_error() -> None:
    with pytest.raises(ValueError, match="type unknown"):
        make_lms(FakeLms()).module(999)


@pytest.mark.parametrize(
    ("cmid", "kind", "field", "expected"),
    [
        (104, "resource", "title", "slides.pdf"),
        (7, "url", "target_url", "https://example.org/sheet"),
        (8, "quiz", "quiz_info", "Attempts allowed: 3"),
    ],
)
def test__module__by_type__returns_what_matters_for_it(cmid: int, kind: str, field: str, expected: str) -> None:
    # Act
    detail = make_lms(FakeLms()).module(cmid, kind)

    # Assert
    assert getattr(detail, field) == expected


def test__module__folder__lists_its_files() -> None:
    # Act
    detail = make_lms(FakeLms()).module(9, "folder")

    # Assert
    assert [f.name for f in detail.files] == ["a.pdf", "b.pdf"]


def test__assignment__shortcut__same_as_module_assign() -> None:
    assert make_lms(FakeLms()).assignment(102).type == "assign"


def test__grades__report__parsed() -> None:
    # Act
    (item,) = make_lms(FakeLms()).grades(10)

    # Assert
    assert (item.name, item.type, item.cmid, item.grade) == ("Homework 1", "Assignment", 102, "9,00")


def test__quiz_attempts__cards__latest_first_with_review_state() -> None:
    # Act
    attempts = make_lms(FakeLms()).quiz_attempts(107)

    # Assert
    assert [(a.number, a.attempt_id, a.can_review, a.note) for a in attempts] == [
        (3, None, False, "Not permitted"),
        (2, 902, True, None),
        (1, 901, True, None),
    ]
    assert attempts[1].summary == {"Status": "Finished", "Grade": "7.50 out of 10.00 (75%)"}


def test__quiz_review__default__latest_reviewable_attempt_with_answers() -> None:
    # Act
    review = make_lms(FakeLms()).quiz_review(107)

    # Assert
    assert (review.attempt_id, review.title, review.feedback) == (902, "Quiz", "Good work")
    assert review.summary == {"Marks": "3.00/4.00"}
    assert [(q.number, q.type, q.state) for q in review.questions] == [
        ("1", "multichoice", "partiallycorrect"),
        ("2", "truefalse", "correct"),
        ("3", "essay", "complete"),
        ("4", "essay", "notanswered"),
        ("5", "match", "correct"),
        ("6", "multianswer", "incorrect"),
    ]
    choice, truefalse, essay, empty, match, gaps = review.questions
    assert choice.text == "Pick the enabled transitions."
    assert choice.mark == "Mark 0.50 out of 1.00"
    assert [(o.text, o.selected, o.correct) for o in choice.options] == [
        ("t1", True, True),
        ("t2", True, False),
        ("[t3.png]", False, None),
    ]
    assert [i.name for i in choice.images] == ["net.png", "t3.png"]
    assert choice.feedback == "Partially correct."
    assert choice.right_answer == "The correct answers are: t1, t3"
    assert [(o.text, o.selected) for o in truefalse.options] == [("True", True), ("False", False)]
    assert (essay.response, [f.name for f in essay.files]) == ("Because of the invariant.", ["proof.pdf"])
    assert essay.comment is not None
    assert "Well done" in essay.comment
    assert (empty.response, empty.comment) == (None, None)
    assert [(b.label, b.value, b.correct) for b in match.blanks] == [("P", "place", True)]
    assert gaps.text == "2 + 2 = [1], 3 + 3 = [2]"
    assert [(b.label, b.value, b.correct) for b in gaps.blanks] == [("[1]", "5", False), ("[2]", "", None)]


def test__quiz_review__attempt_id__that_attempt() -> None:
    assert make_lms(FakeLms()).quiz_review(107, 901).attempt_id == 901


@pytest.mark.parametrize(
    ("page", "attempt_id", "message"),
    [
        (QUIZ_VIEW, 555, "attempt 555 is not open for review"),
        (QUIZ_VIEW.replace("review.php", "x.php"), None, r"review is closed \(Not permitted\)"),
        ("<h1>Quiz</h1>", None, "no finished attempts"),
    ],
)
def test__quiz_review__not_reviewable__refused_without_opening(page: str, attempt_id: int | None, message: str) -> None:
    # Arrange
    fake = FakeLms(quiz_page=page)

    # Act / Assert
    with pytest.raises(LmsError, match=message):
        make_lms(fake).quiz_review(107, attempt_id)
    assert not [p for _, _, p in fake.log if p == "/mod/quiz/review.php"]


def test__quiz_review__redirect_to_attempt__not_followed() -> None:
    # Arrange
    fake = FakeLms(review_redirect="https://edu.hse.ru/mod/quiz/attempt.php?attempt=902")

    # Act / Assert
    with pytest.raises(LmsError, match="did not show the review"):
        make_lms(fake).quiz_review(107)
    assert not [p for _, _, p in fake.log if p == "/mod/quiz/attempt.php"]


def test__quiz_review__redirect_to_login__session_expired() -> None:
    # Arrange
    fake = FakeLms(review_redirect="https://edu.hse.ru/login/index.php")

    # Act / Assert
    with pytest.raises(LmsError):
        make_lms(fake).quiz_review(107)


def test__forum__discussions__deduplicated_with_posts() -> None:
    # Act
    discussions = make_lms(FakeLms()).forum(101, limit=5)

    # Assert
    assert [(d.id, d.title) for d in discussions] == [(1, "First news"), (2, "Second")]
    post = discussions[0].posts[0]
    assert (post.author, post.time) == ("Teacher", "2026-11-25T12:30:54+03:00")
    assert [f.name for f in post.files] == ["plan.pdf"]


def test__download__resource_cmid__saves_file_without_path_tricks(tmp_path: Path) -> None:
    # Act
    saved = make_lms(FakeLms()).download(104, tmp_path)

    # Assert
    assert saved == tmp_path / "slides.pdf"
    assert saved.read_bytes() == PDF


def test__download__truncated_body__retried_until_complete(tmp_path: Path) -> None:
    # Arrange
    fake = FakeLms(truncate_first=2)

    # Act
    saved = make_lms(fake).download("https://edu.hse.ru/pluginfile.php/1/x/report.pdf", tmp_path)

    # Assert
    assert saved.read_bytes() == PDF
    assert fake.truncate_first == 0


def test__read_file__page_with_several_files__asks_for_one() -> None:
    with pytest.raises(ValueError, match="2 files"):
        make_lms(FakeLms()).read_file("https://edu.hse.ru/mod/folder/view.php?id=9")


def test__read_file__foreign_url__is_refused() -> None:
    with pytest.raises(UnsafeRedirectError):
        make_lms(FakeLms()).read_file("https://example.com/x.pdf")


def test__ajax__method_not_exposed__raises_method_not_available() -> None:
    # Arrange
    lms = make_lms(FakeLms())
    lms.login()

    # Act / Assert
    with pytest.raises(MethodNotAvailableError):
        lms.ajax("core_course_get_course_module", {"cmid": 1})


def test__ajax__other_error__raises_lms_error_with_message() -> None:
    # Arrange
    lms = make_lms(FakeLms())
    lms.login()

    # Act / Assert
    with pytest.raises(LmsError, match="boom"):
        lms.ajax("unknown_method", {})


def test__whoami__live_session__returns_user() -> None:
    assert make_lms(FakeLms()).whoami().userid == 7


def test__client__context_manager__closes_http() -> None:
    # Act
    with make_lms(FakeLms()) as lms:
        pass

    # Assert
    assert lms.http.is_closed
