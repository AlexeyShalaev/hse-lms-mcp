"""Submitting an assignment: opt-in, checks before upload, verification after."""

from __future__ import annotations

from pathlib import Path

import pytest

from hse_lms import SubmissionError, WriteNotAllowedError
from tests.unit.fake_lms import PDF, FakeLms, make_lms

pytestmark = pytest.mark.unit


def test__submit__read_only_client__refused() -> None:
    with pytest.raises(WriteNotAllowedError):
        make_lms(FakeLms()).submit_assignment(102, [("a.pdf", PDF)])


def test__submit__pdf_from_disk__uploaded_saved_and_verified(tmp_path: Path) -> None:
    # Arrange
    report = tmp_path / "report.pdf"
    report.write_bytes(PDF)
    fake = FakeLms()

    # Act
    result = make_lms(fake, allow_write=True).submit_assignment(102, [report])

    # Assert
    assert result.verified == ["report.pdf"]
    assert result.status.submitted
    assert fake.submitted == {"report.pdf": PDF}


def test__submit__already_has_files__refused_without_upload() -> None:
    # Arrange
    fake = FakeLms(submitted={"old.pdf": PDF})

    # Act / Assert
    with pytest.raises(SubmissionError, match="already has files"):
        make_lms(fake, allow_write=True).submit_assignment(102, [("new.pdf", PDF)])
    assert fake.uploads == {}


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ([("a.pdf", PDF), ("b.pdf", PDF), ("c.pdf", PDF)], "at most 2 files"),
        ([("a.docx", PDF)], "accepted types"),
        ([("a.pdf", PDF * 100)], "limit 1000"),
        ([], "no files"),
    ],
)
def test__submit__violates_assignment_settings__refused_before_upload(
    files: list[tuple[str, bytes]], message: str
) -> None:
    # Arrange
    fake = FakeLms()

    # Act / Assert
    with pytest.raises((SubmissionError, ValueError), match=message):
        make_lms(fake, allow_write=True).submit_assignment(102, files)
    assert fake.uploads == {}


def test__submit__upload_refused__raises_with_reason() -> None:
    # Arrange
    fake = FakeLms(upload_reply={"error": "quota exceeded"})

    # Act / Assert
    with pytest.raises(SubmissionError, match="quota exceeded"):
        make_lms(fake, allow_write=True).submit_assignment(102, [("a.pdf", PDF)])


def test__submit__form_rejected__raises_with_form_errors() -> None:
    # Arrange
    fake = FakeLms(save_status=200)

    # Act / Assert
    with pytest.raises(SubmissionError, match="Required"):
        make_lms(fake, allow_write=True).submit_assignment(102, [("a.pdf", PDF)])


def test__submit__file_comes_back_different__raises() -> None:
    # Arrange
    fake = FakeLms(corrupt_on_download=True)

    # Act / Assert
    with pytest.raises(SubmissionError, match="did not come back intact"):
        make_lms(fake, allow_write=True).submit_assignment(102, [("a.pdf", PDF)])


def test__submit__replace__old_files_swapped_for_new_in_one_save() -> None:
    # Arrange
    fake = FakeLms(submitted={"old.pdf": PDF})
    new = PDF + b"%v2"

    # Act
    result = make_lms(fake, allow_write=True).submit_assignment(102, [("new.pdf", new)], replace=True)

    # Assert
    assert result.verified == ["new.pdf"]
    assert fake.submitted == {"new.pdf": new}


def test__submit__replace_same_name__old_draft_file_deleted_first() -> None:
    # Arrange
    fake = FakeLms(submitted={"report.pdf": PDF})
    new = PDF + b"%v2"

    # Act
    make_lms(fake, allow_write=True).submit_assignment(102, [("report.pdf", new)], replace=True)

    # Assert
    assert fake.submitted == {"report.pdf": new}


def test__submit__replace_draft_differs_from_submission__refused_untouched() -> None:
    # Arrange
    fake = FakeLms(submitted={"old.pdf": PDF}, draft_extra={"stray.pdf": PDF})

    # Act / Assert
    with pytest.raises(SubmissionError, match="not touching it"):
        make_lms(fake, allow_write=True).submit_assignment(102, [("new.pdf", PDF)], replace=True)
    assert fake.uploads == {}
    assert fake.submitted == {"old.pdf": PDF}


def test__submit__replace_delete_ignored__raises_before_upload() -> None:
    # Arrange
    fake = FakeLms(submitted={"old.pdf": PDF}, ignore_delete=True)

    # Act / Assert
    with pytest.raises(SubmissionError, match="still in the draft"):
        make_lms(fake, allow_write=True).submit_assignment(102, [("new.pdf", PDF)], replace=True)
    assert fake.uploads == {}


def test__submit__replace_bad_new_file__refused_before_touching_draft() -> None:
    # Arrange
    fake = FakeLms(submitted={"old.pdf": PDF})

    # Act / Assert
    with pytest.raises(SubmissionError, match="accepted types"):
        make_lms(fake, allow_write=True).submit_assignment(102, [("new.docx", PDF)], replace=True)
    assert not any(path.endswith("draftfiles_ajax.php") for _, _, path in fake.log)
