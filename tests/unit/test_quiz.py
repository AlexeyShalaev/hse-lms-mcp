"""Quiz attempts against a stateful fake."""

from __future__ import annotations

from typing import Any

import pytest

from hse_lms import LmsError, Quiz, SubmissionError, WriteNotAllowedError
from tests.unit.fake_lms import make_lms
from tests.unit.fake_quiz import FakeQuiz

pytestmark = pytest.mark.unit


def make(fake: FakeQuiz, *, allow: bool = True) -> Quiz:
    return Quiz(make_lms(fake), allow_attempts=allow)


def test__info__open_quiz__rules_and_can_attempt() -> None:
    # Act
    info = make(FakeQuiz(), allow=False).info(107)

    # Assert
    assert (info.title, info.rules, info.can_attempt) == ("Quiz", "Time limit: 20 mins", True)


def test__status__attempt_in_progress__counts_and_time_left() -> None:
    # Arrange
    fake = FakeQuiz(answers={1: {"answer": "1"}}, flags={2})

    # Act
    status = make(fake, allow=False).status(107, 900)

    # Assert
    assert (status.answered, status.total, status.seconds_left) == (1, 8, 60)
    assert [s.slot for s in status.slots if s.flagged] == [2]
    assert status.slots[0].state == "answersaved"


def test__questions__both_pages__every_type_described() -> None:
    # Arrange
    quiz = make(FakeQuiz(), allow=False)

    # Act
    first, second = quiz.questions(107, 900), quiz.questions(107, 900, page=1)

    # Assert
    assert (first.page, first.pages, first.sequential, first.seconds_left) == (0, 2, False, 1151)
    one, many, sound = first.questions
    assert [(o.value, o.text) for o in one.options] == [("0", "opt 0"), ("1", "opt 1")]
    assert many.multiple
    assert [(o.value, o.text) for o in many.options] == [("0", "many 0"), ("1", "many 1"), ("2", "many 2")]
    assert [o.value for o in sound.options] == ["1", "0"]
    match, gaps, essay, ordering, drag = second.questions
    assert [(f.key, f.label, len(f.choices)) for f in match.fields] == [("sub0", "item 0", 2), ("sub1", "item 1", 2)]
    assert [(f.key, [c.text for c in f.choices]) for f in gaps.fields] == [
        ("sub1_answer", []),
        ("sub2_answer", ["blue"]),
    ]
    assert "2+2=[sub1_answer]" in gaps.text
    assert (essay.type, essay.accepts_files, essay.files) == ("essay", True, [])
    assert (ordering.ordered, ordering.text) == (True, "Order")
    assert [(o.value, o.text) for o in ordering.options] == [("a", "item a"), ("b", "item b")]
    assert (ordering.supported, drag.supported) == (True, False)


@pytest.mark.parametrize(
    ("slot", "answer", "saved"),
    [
        (1, "0", {"answer": "0"}),
        (1, 1, {"answer": "1"}),
        (2, ["0", "2"], {"choice0": "1", "choice1": "0", "choice2": "1"}),
        (3, "1", {"answer": "1"}),
        (4, {"sub1": "1"}, {"sub0": "0", "sub1": "1"}),
        (5, {"sub1_answer": "4", "sub2_answer": "0"}, {"sub1_answer": "4", "sub2_answer": "0"}),
        (6, "a < b\nso", {"answer": "<p>a &lt; b</p><p>so</p>", "answerformat": "1", "attachments": "55"}),
    ],
)
def test__set_answer__each_type__saved_alone_then_cleared(slot: int, answer: Any, saved: dict[str, str]) -> None:
    # Arrange
    fake = FakeQuiz()
    quiz = make(fake)

    # Act
    result = quiz.set_answer(107, 900, slot, answer)

    # Assert
    assert result.sent
    assert result.question.state == "answersaved"
    assert fake.answers == {slot: saved}
    assert fake.form["slots"] == str(slot)
    assert not [k for k in fake.form if k.startswith("q5:") and not k.startswith(f"q5:{slot}_")]
    assert not [k for k in fake.form if k.endswith(":flagged")]
    if slot != 5:
        assert quiz.clear_answer(107, 900, slot).question.state == "notyetanswered"


def test__set_answer__dry_run__nothing_posted() -> None:
    # Arrange
    fake = FakeQuiz()

    # Act
    result = make(fake).set_answer(107, 900, 1, "1", dry_run=True)

    # Assert
    assert not result.sent
    assert result.fields["q5:1_answer"] == "1"
    assert fake.posts == []


@pytest.mark.parametrize(
    ("slot", "answer", "message"),
    [
        (1, "9", "unknown"),
        (1, ["1"], "one option value"),
        (2, "1", "a list"),
        (2, [], "clear_answer"),
        (4, "1", "takes {key: value}"),
        (4, {"sub9": "1"}, "unknown"),
        (4, {"sub0": "7"}, "unknown"),
        (6, " ", "essay"),
        (7, ["b"], "all its items"),
        (7, "b", "all its items"),
        (99, "1", "no question in slot 99"),
    ],
)
def test__set_answer__does_not_fit__refused_before_sending(slot: int, answer: Any, message: str) -> None:
    # Arrange
    fake = FakeQuiz()

    # Act / Assert
    with pytest.raises(ValueError, match=message):
        make(fake).set_answer(107, 900, slot, answer)
    assert fake.posts == []


def test__set_answer__unsupported_type__refused() -> None:
    with pytest.raises(LmsError, match="ddwtos are not supported"):
        make(FakeQuiz()).set_answer(107, 900, 8, "x")


def test__set_answer__ordering__new_order_kept_and_not_clearable() -> None:
    # Arrange
    fake = FakeQuiz()
    quiz = make(fake)

    # Act
    result = quiz.set_answer(107, 900, 7, ["b", "a"])

    # Assert
    assert [o.value for o in result.question.options] == ["b", "a"]
    assert fake.answers[7] == {"response_1": "ordering_item_b,ordering_item_a"}
    with pytest.raises(ValueError, match="cannot be cleared"):
        quiz.clear_answer(107, 900, 7)


def test__attach_files__essay__text_kept_and_files_replaced_only_on_request() -> None:
    # Arrange
    fake = FakeQuiz()
    quiz = make(fake)
    quiz.set_answer(107, 900, 6, "text")

    # Act
    result = quiz.attach_files(107, 900, 6, [("a.png", b"1")])

    # Assert
    assert (result.question.files, result.question.response) == (["a.png"], "text")
    assert fake.attached == {"a.png": b"1"}
    with pytest.raises(SubmissionError, match=r"already has files: a\.png"):
        quiz.attach_files(107, 900, 6, [("b.png", b"2")])
    assert quiz.attach_files(107, 900, 6, [("b.png", b"2")], replace=True).question.files == ["b.png"]
    assert quiz.set_answer(107, 900, 6, "new text").question.files == ["b.png"]
    assert fake.attached == {"b.png": b"2"}


def test__attach_files__does_not_fit__refused_before_uploading() -> None:
    # Arrange
    fake = FakeQuiz()
    quiz = make(fake)

    # Act / Assert
    with pytest.raises(ValueError, match="does not take files"):
        quiz.attach_files(107, 900, 1, [("a.png", b"1")])
    with pytest.raises(SubmissionError, match="accepted types"):
        quiz.attach_files(107, 900, 6, [("a.pdf", b"1")])
    with pytest.raises(SubmissionError, match="at most 1"):
        quiz.attach_files(107, 900, 6, [("a.png", b"1"), ("b.png", b"2")])
    assert fake.uploads == {}


def test__set_answer__lms_drops_it__reported() -> None:
    with pytest.raises(SubmissionError, match="did not keep"):
        make(FakeQuiz(drop_answers=True)).set_answer(107, 900, 1, "1")


def test__set_flag__on_and_off() -> None:
    # Arrange
    fake = FakeQuiz()
    quiz = make(fake)

    # Act / Assert
    quiz.set_flag(107, 900, 4)
    assert fake.flags == {4}
    assert quiz.questions(107, 900, 1).questions[0].flagged
    quiz.set_flag(107, 900, 4, False)
    assert fake.flags == set()


def test__start__without_confirm__nothing_sent() -> None:
    # Arrange
    fake = FakeQuiz()

    # Act
    result = make(fake).start(107)

    # Assert
    assert (result.sent, result.attempt_id, fake.posts) == (False, None, [])


@pytest.mark.parametrize("fake", [FakeQuiz(), FakeQuiz(preflight=True), FakeQuiz(preflight=True, quiz_password="x")])
def test__start__confirmed__attempt_id(fake: FakeQuiz) -> None:
    assert make(fake).start(107, password="x", confirm=True).attempt_id == 900


def test__start__password_problems__reported() -> None:
    quiz = make(FakeQuiz(preflight=True, quiz_password="x"))
    with pytest.raises(ValueError, match="needs a password"):
        quiz.start(107, confirm=True)
    with pytest.raises(SubmissionError, match="password was incorrect"):
        quiz.start(107, password="y", confirm=True)


def test__start__not_offered__refused() -> None:
    with pytest.raises(LmsError, match="cannot be attempted"):
        make(FakeQuiz(quiz_page="<h1>Quiz</h1>")).start(107, confirm=True)


def test__sequential__only_next_page_with_confirm() -> None:
    # Arrange
    fake = FakeQuiz(sequential=True)
    quiz = make(fake)

    # Act / Assert
    with pytest.raises(LmsError, match="use next_page"):
        quiz.questions(107, 900, page=1)
    with pytest.raises(LmsError, match="use next_page"):
        quiz.set_answer(107, 900, 4, {"sub0": "1"})
    assert quiz.next_page(107, 900).page == 0
    assert fake.current == 0
    assert quiz.next_page(107, 900, confirm=True).page == 1
    assert quiz.questions(107, 900).page == 1  # found through the summary, startattempt.php is never opened
    with pytest.raises(LmsError, match="last page"):
        quiz.next_page(107, 900, confirm=True)


def test__pages__wrong_use__refused() -> None:
    quiz = make(FakeQuiz())
    with pytest.raises(LmsError, match="free to open"):
        quiz.next_page(107, 900)
    with pytest.raises(ValueError, match="no page 8"):
        quiz.questions(107, 900, page=8)
    with pytest.raises(LmsError, match="no longer exists"):
        quiz.questions(107, 901)


def test__status__refused_by_lms__plain_reason() -> None:
    # Arrange
    page = (
        '<div class="errorbox"><p class="errormessage">Not allowed: &lt;p class="x"&gt;The quiz is closed&lt;/p&gt;</p>'
        '<p class="errorcode"><a href="#">More information about this error</a></p></div>'
    )

    # Act / Assert
    with pytest.raises(LmsError, match=r"attempt 900: Not allowed: The quiz is closed$"):
        make(FakeQuiz(summary_error=page)).status(107, 900)


def test__finish__preview_then_confirm__attempt_closed() -> None:
    # Arrange
    fake = FakeQuiz(answers={1: {"answer": "1"}})
    quiz = make(fake)

    # Act
    preview = quiz.finish(107, 900)

    # Assert
    assert (preview.sent, preview.status.answered, fake.closed) == (False, 1, False)
    assert quiz.finish(107, 900, confirm=True).sent
    assert fake.closed
    for call in (lambda: quiz.status(107, 900), lambda: quiz.set_answer(107, 900, 1, "1")):
        with pytest.raises(LmsError, match="not in progress"):
            call()


def test__writes__not_allowed__refused_without_requests() -> None:
    # Arrange
    fake = FakeQuiz()
    quiz = make(fake, allow=False)

    # Act / Assert
    for call in (
        lambda: quiz.start(107, confirm=True),
        lambda: quiz.set_answer(107, 900, 1, "1"),
        lambda: quiz.clear_answer(107, 900, 1),
        lambda: quiz.set_flag(107, 900, 1),
        lambda: quiz.attach_files(107, 900, 6, [("a.png", b"1")]),
        lambda: quiz.next_page(107, 900, confirm=True),
        lambda: quiz.finish(107, 900, confirm=True),
    ):
        with pytest.raises(WriteNotAllowedError):
            call()
    assert fake.posts == []
    assert "allow_attempts=False" in repr(quiz)
