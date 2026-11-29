"""HTML parsing for pages that have no AJAX equivalent. Parse by CSS classes: page language varies by course."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

from .models import Discussion, FileRef, GradeItem, Post, SubmissionStatus

_BLOCK = frozenset(
    {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "table", "section", "article"}
    | {"blockquote", "pre"}
)
_HIDDEN = "script, style, .sr-only, .accesshide, .visually-hidden"


@dataclass
class PageInfo:
    """What every activity page has: title, dates, description and attached files."""

    title: str = ""
    dates: list[str] = field(default_factory=list)
    description: str = ""
    files: list[FileRef] = field(default_factory=list)


def soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def attr(el: Tag, name: str) -> str:
    """An attribute as one string (bs4 returns lists for multi-valued ones such as class)."""
    value = el.get(name)
    if value is None:
        return ""
    return value if isinstance(value, str) else " ".join(value)


def classes(el: Tag) -> list[str]:
    return attr(el, "class").split()


def text(el: Tag | None) -> str:
    if el is None:
        return ""
    return re.sub(r"[ \t]+", " ", el.get_text("\n", strip=True))


def html_to_text(html: str | Tag | None) -> str:
    """HTML to readable plain text, keeping list markers and link targets."""
    if html is None or html == "":
        return ""
    root = soup(html if isinstance(html, str) else str(html))
    for t in root.select(_HIDDEN):
        t.decompose()
    out: list[str] = []

    def walk(el: Tag) -> None:
        for ch in el.children:
            if isinstance(ch, NavigableString):
                out.append(re.sub(r"\s+", " ", str(ch)))
            elif isinstance(ch, Tag):
                if ch.name == "br":
                    out.append("\n")
                    continue
                if ch.name == "li":
                    out.append("\n- ")
                elif ch.name in _BLOCK:
                    out.append("\n\n")
                href = attr(ch, "href") if ch.name == "a" else ""
                if href.startswith("http") and "pluginfile.php" not in href:
                    label = ch.get_text(" ", strip=True)
                    out.append(f"{label} ({href})" if label and label != href else href)
                    continue
                walk(ch)
                if ch.name in _BLOCK and ch.name != "li":
                    out.append("\n")

    walk(root)
    s = "".join(out)
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n[ \t]+", "\n", s)
    s = re.sub(r"\n- \n", "\n- ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return re.sub(r" {2,}", " ", s).strip()


def file_name(url: str) -> str:
    return unquote(urlparse(url).path.rsplit("/", 1)[-1]) or "file"


def file_refs(root: Tag | None, base: str, *, own_submission: bool | None = None) -> list[FileRef]:
    """``pluginfile.php`` links under root.

    Args:
        own_submission: ``True`` keeps only your submitted files, ``False`` drops them, ``None`` keeps all.
    """
    if root is None:
        return []
    seen: set[str] = set()
    out = []
    for a in root.select('a[href*="pluginfile.php"]'):
        url = re.sub(r"[?&]forcedownload=\d", "", urljoin(base, attr(a, "href")))
        if own_submission is not None and ("/assignsubmission_" in url) != own_submission:
            continue
        if url not in seen:
            seen.add(url)
            out.append(FileRef(name=file_name(url), url=url))
    return out


def sesskey(html: str) -> str | None:
    m = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html)
    return m.group(1) if m else None


def userid(html: str) -> int | None:
    m = re.search(r'"userId"\s*:\s*(\d+)', html)
    return int(m.group(1)) if m else None


def common(html: str, base: str) -> PageInfo:
    s = soup(html)
    main = s.select_one('[role="main"]') or s
    dates = s.select_one('[data-region="activity-dates"], .activity-dates')
    intro = s.select_one(".activity-description, #intro")
    date_lines: list[str] = []
    if dates is not None:
        divs = dates.find_all("div", recursive=False)
        date_lines = [text(d) for d in divs if isinstance(d, Tag)] if divs else [text(dates)]
    return PageInfo(
        title=text(s.select_one("#page-header h1, .page-header-headings h1, h1")),
        dates=date_lines,
        description=html_to_text(intro),
        files=file_refs(main, base, own_submission=False),
    )


def submission_status(html: str, base: str) -> SubmissionStatus | None:
    s = soup(html)
    table = s.select_one(".submissionstatustable")
    if table is None:
        return None
    rows: dict[str, str] = {}
    cell_classes: set[str] = set()
    for tr in table.select("tr"):
        th, td = tr.find("th"), tr.find("td")
        if not isinstance(th, Tag) or not isinstance(td, Tag):
            continue
        for junk in td.select(".comment-area, .comment-ctrl, [id^=cmt-tmpl], .commentscontainer"):
            junk.decompose()
        value = re.sub(r"\s+", " ", text(td))
        if value and "___" not in value:
            rows[text(th)] = value
        cell_classes.update(classes(td))
    forms = s.select('[role="main"] form')
    actions = {(parse_qs(urlparse(attr(f, "action")).query).get("action") or [""])[0] for f in forms}
    actions |= {attr(i, "value") for f in forms for i in f.select('input[name="action"]')}
    return SubmissionStatus(
        submitted=any(c.startswith("submissionstatussubmitted") for c in cell_classes),
        graded="submissiongraded" in cell_classes,
        rows=rows,
        files=file_refs(table, base, own_submission=True),
        feedback=html_to_text(s.select_one(".feedback")) or None,
        can_edit="editsubmission" in actions,
        needs_final_submit="submit" in actions,
    )


def quiz_info(html: str) -> str | None:
    s = soup(html)
    parts = [text(s.select_one(sel)) for sel in (".quizinfo", ".quizattemptsummary", "#feedback")]
    return "\n".join(p for p in parts if p) or None


def page_body(html: str) -> str:
    s = soup(html)
    return html_to_text(s.select_one(".box.generalbox") or s.select_one('[role="main"]'))


def url_target(html: str) -> str | None:
    a = soup(html).select_one(".urlworkaround a, [role=main] a[href^=http]")
    return attr(a, "href") or None if a is not None else None


def grades(html: str) -> list[GradeItem]:
    table = soup(html).select_one("table.user-grade")
    if table is None:
        return []
    out = []
    for tr in table.select("tr"):
        name_cell = tr.select_one(".column-itemname")
        if name_cell is None or name_cell.name != "th" or tr.select_one("td[class*=column-]") is None:
            continue
        for t in name_cell.select(_HIDDEN):
            t.decompose()
        kind_el = name_cell.select_one("span.text-uppercase, span.dimmed_text[title]")
        kind = text(kind_el) or None
        if kind_el is not None:
            kind_el.decompose()
        level = next((int(c[5:]) for c in classes(name_cell) if re.fullmatch(r"level\d+", c)), None)
        link = name_cell.select_one('a[href*="/mod/"]')
        cmid = (parse_qs(urlparse(attr(link, "href")).query).get("id") or [""])[0] if link is not None else ""
        title_el = name_cell.select_one(".rowtitle")
        out.append(
            GradeItem(
                name=re.sub(r"\s+", " ", text(title_el if title_el is not None else name_cell)),
                type=kind,
                level=level,
                cmid=int(cmid) if cmid.isdigit() else None,
                weight=_col(tr, "weight"),
                grade=_col(tr, "grade"),
                range=_col(tr, "range"),
                percentage=_col(tr, "percentage"),
                feedback=_col(tr, "feedback"),
                contribution=_col(tr, "contributiontocoursetotal"),
            )
        )
    return out


def _col(tr: Tag, name: str) -> str | None:
    cell = tr.select_one(f"td.column-{name}")
    return (re.sub(r"\s+", " ", text(cell)) or None) if cell is not None else None


def forum_discussions(html: str) -> list[tuple[int, str]]:
    out: dict[int, str] = {}
    for a in soup(html).select('a[href*="discuss.php?d="]'):
        d = (parse_qs(urlparse(attr(a, "href")).query).get("d") or [""])[0]
        if d.isdigit() and not out.get(int(d)):
            out[int(d)] = text(a)
    return list(out.items())


def discussion_posts(html: str, base: str) -> list[Post]:
    s = soup(html)
    posts = []
    for art in s.select("article.forum-post-container") or s.select("div.forumpost"):
        header = art.select_one("header, .header, .author")
        author = header.select_one('a[href*="/user/view.php"]') if header is not None else None
        when = art.select_one("time[datetime]")
        body = art.select_one(".post-content-container, .posting, .content")
        posts.append(
            Post(
                author=text(author) or None,
                time=attr(when, "datetime") or None if when is not None else None,
                text=html_to_text(body) if body is not None else text(art)[:3000],
                files=file_refs(art, base),
            )
        )
    return posts


def discussion(did: int, title: str, html: str, base: str) -> Discussion:
    return Discussion(id=did, title=title, posts=discussion_posts(html, base))


def labels_and_summaries(html: str) -> tuple[dict[int, str], dict[int, str]]:
    """Course page to ``({cmid: label text}, {section number: summary text})``."""
    s = soup(html)
    labels = {}
    for li in s.select("li.activity.label, li.activity.modtype_label"):
        m = re.match(r"module-(\d+)", attr(li, "id"))
        if m:
            content = li.select_one(".contentwithoutlink, .no-overflow, .activity-altcontent")
            labels[int(m.group(1))] = html_to_text(content if content is not None else li)
    summaries = {}
    for sec in s.select("li.section[data-number], li[id^=section-]"):
        num = attr(sec, "data-number") or attr(sec, "id").removeprefix("section-")
        summary = sec.select_one(".summarytext, .summary")
        if num.isdigit() and summary is not None:
            t = html_to_text(summary)
            if t:
                summaries[int(num)] = t
    return labels, summaries


def filemanager_options(html: str) -> dict[str, Any] | None:
    """The options object passed to ``M.form_filemanager.init(Y, {...})`` on an edit-submission page."""
    marker = "M.form_filemanager.init(Y, "
    i = html.find(marker)
    if i < 0:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(html, i + len(marker))
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def hidden_inputs(form: Tag) -> dict[str, str]:
    return {attr(i, "name"): attr(i, "value") for i in form.select("input[type=hidden]") if attr(i, "name")}


def form_errors(html: str) -> list[str]:
    found = soup(html).select(".form-control-feedback.invalid-feedback, .error, .alert-danger")
    return [text(e) for e in found if text(e)]
