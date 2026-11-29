"""HTML parsers on anonymized snippets of real LMS pages."""

from __future__ import annotations

import pytest

from hse_lms import parsing

pytestmark = pytest.mark.unit

BASE = "https://edu.hse.ru"

ASSIGN = """
<html><body><div role="main">
<h1>Homework 1</h1>
<div data-region="activity-dates"><div><strong>Opened:</strong> Monday, 1 December 2026, 10:00</div>
<div><strong>Due:</strong> Monday, 8 December 2026, 21:00</div></div>
<div class="activity-description"><p>Upload a <b>PDF</b>.</p>
<a href="https://edu.hse.ru/pluginfile.php/1/mod_assign/intro/task.pdf?forcedownload=1">task.pdf</a></div>
<table class="generaltable submissionstatustable">
<tr><th>Submission status</th><td class="submissionstatussubmitted cell c1">Submitted for grading</td></tr>
<tr><th>Grading status</th><td class="submissionnotgraded">Not graded</td></tr>
<tr><th>File submissions</th><td><a href="https://edu.hse.ru/pluginfile.php/2/assignsubmission_file/submission_files/3/report.pdf?forcedownload=1">report.pdf</a></td></tr>
<tr><th>Submission comments</th><td><div id="cmt-tmpl">___picture___ ___name___</div></td></tr>
</table>
<form action="https://edu.hse.ru/mod/assign/view.php" method="post">
<input type="hidden" name="action" value="editsubmission"></form>
</div></body></html>
"""

GRADES = """
<table class="generaltable user-grade">
<tr><th class="column-itemname">Grade item</th><th class="column-grade">Grade</th></tr>
<tr><th class="level1 column-itemname">Course</th></tr>
<tr><th class="level2 column-itemname"><span class="d-block text-uppercase small" title="Assignment">Assignment</span>
<div class="rowtitle"><a href="https://edu.hse.ru/mod/assign/view.php?id=42">HW 1</a></div></th>
<td class="level2 column-weight">50.00 %</td><td class="level2 column-grade">8,00</td>
<td class="level2 column-range">0-10</td><td class="level2 column-feedback"></td></tr>
</table>
"""


def test__submission_status__submitted_assignment__parsed_without_comment_template() -> None:
    st = parsing.submission_status(ASSIGN, BASE)
    assert st.submitted and not st.graded and st.can_edit and not st.needs_final_submit
    assert [f.name for f in st.files] == ["report.pdf"]
    assert "Submission comments" not in st.rows
    assert st.rows["Grading status"] == "Not graded"


def test__common__assignment_page__excludes_own_submission_files() -> None:
    info = parsing.common(ASSIGN, BASE)
    assert info.title == "Homework 1"
    assert [f.name for f in info.files] == ["task.pdf"]
    assert "forcedownload" not in info.files[0].url
    assert info.dates[1].startswith("Due:")
    assert "PDF" in info.description


def test__grades__report_row__name_type_and_cmid() -> None:
    (item,) = parsing.grades(GRADES)
    assert (item.name, item.type, item.cmid, item.grade, item.range, item.level) == (
        "HW 1",
        "Assignment",
        42,
        "8,00",
        "0-10",
        2,
    )
    assert item.feedback is None


def test__discussion_posts__nested_containers__not_duplicated() -> None:
    html = """<article class="forum-post-container"><header><a href="/user/view.php?id=1">Teacher</a>
    <time datetime="2026-11-25T12:30:54+03:00">25 Nov</time></header>
    <div class="forumpost"><div class="post-content-container">Hello</div></div></article>"""
    (post,) = parsing.discussion_posts(html, BASE)
    assert (post.author, post.text, post.time) == ("Teacher", "Hello", "2026-11-25T12:30:54+03:00")


def test__filemanager_options__init_call__decoded() -> None:
    html = 'x M.form_filemanager.init(Y, {"maxfiles":"3","client_id":"abc","context":{"id":7}}); y'
    opts = parsing.filemanager_options(html)
    assert opts["maxfiles"] == "3" and opts["context"]["id"] == 7


def test__html_to_text__lists_and_links__kept() -> None:
    out = parsing.html_to_text('<ul><li>one</li><li><a href="https://x.org/a">two</a></li></ul>')
    assert out == "- one\n- two (https://x.org/a)"


def test__filemanager_options__missing_or_broken__none() -> None:
    assert parsing.filemanager_options("<html></html>") is None
    assert parsing.filemanager_options("M.form_filemanager.init(Y, {broken") is None


def test__form_errors__alert__collected() -> None:
    assert parsing.form_errors('<div class="alert-danger">Too big</div>') == ["Too big"]


def test__submission_status__no_table__none() -> None:
    assert parsing.submission_status("<div></div>", BASE) is None


def test__grades__no_table__empty() -> None:
    assert parsing.grades("<p>nothing</p>") == []


def test__url_target__workaround_page__link_found() -> None:
    assert parsing.url_target('<div class="urlworkaround"><a href="https://x.org">x</a></div>') == "https://x.org"
