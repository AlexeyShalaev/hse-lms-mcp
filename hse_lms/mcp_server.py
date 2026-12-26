"""MCP server over the client: one HSE account per server process.

Local (stdio):   ``hse-lms-mcp``
Remote (HTTP):   ``HSE_LMS_MCP_TOKEN=... hse-lms-mcp --transport http --host 0.0.0.0 --port 8000``

Configuration comes from the environment: ``HSE_LMS_COOKIE``, ``HSE_LMS_USERNAME``, ``HSE_LMS_PASSWORD``
(or ``HSE_LMS_PASSWORD_FILE``), ``HSE_LMS_HOME``, ``HSE_LMS_DOWNLOAD_DIR``, ``HSE_LMS_MCP_TOKEN``.
Every tool is on by default. ``HSE_LMS_DISABLED_TOOLS`` (comma-separated names or globs, e.g.
``submit_assignment,electives_apply,sop_*``) switches tools off, ``HSE_LMS_READ_ONLY=1`` switches off every tool
that changes something in HSE systems; ``HSE_LMS_ALLOW_SUBMIT=0`` / ``HSE_LMS_ALLOW_SOP_SUBMIT=0`` still work;
for course selection ``HSE_LMS_ELECTIVES_TOKEN``, ``HSE_LMS_ELECTIVES_HOST``,
``HSE_LMS_ELECTIVES_OP`` (or a token saved with ``hse-lms electives login`` / ``token``; with a stored password
the client logs in through ADFS by itself).
"""

from __future__ import annotations

import argparse
import base64
import binascii
import fnmatch
import functools
import hmac
import os
import re
import sys
import threading
from collections.abc import Awaitable, Callable, MutableMapping, Sequence
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal, ParamSpec, TypeVar

import uvicorn
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .__version__ import __version__
from .client import FileInput, Lms
from .electives import Electives
from .errors import LmsError
from .lk import Lk
from .models import (
    CampaignInfo,
    Course,
    CourseContents,
    CourseSchedule,
    Deadline,
    Discussion,
    ElectiveCatalog,
    ElectiveCourses,
    ElectivesUser,
    ElectivesWrite,
    GradeItem,
    LkAnnouncements,
    LkCatalog,
    LkClaim,
    LkClaimForm,
    LkFaq,
    LkFaqItem,
    LkGrant,
    LkLesson,
    LkNews,
    LkNewsItem,
    LkNotification,
    LkNotifications,
    LkPeople,
    LkPerson,
    LkProfile,
    LkSection,
    LkService,
    LkUnit,
    LkWrite,
    ModuleDetail,
    QuizAnswerResult,
    QuizAttempt,
    QuizAttemptPage,
    QuizAttemptStatus,
    QuizFinishResult,
    QuizInfo,
    QuizReview,
    QuizStartResult,
    RuzLesson,
    RuzProgram,
    RuzProgramTimetable,
    RuzTeacher,
    SdApproval,
    SdField,
    SdRequest,
    SdRequestDetail,
    SdRequestType,
    SdTransition,
    SdWrite,
    SelectionOp,
    ServiceDeskInfo,
    SessionInfo,
    SopEvents,
    SopForm,
    SopSubmitResult,
    StudyPlan,
    SubmitResult,
    VkrFilters,
    VkrPage,
    VkrWork,
)
from .quiz import Quiz
from .ruz import Ruz
from .servicedesk import ServiceDesk
from .sop import Sop
from .vkr import Vkr

INSTRUCTIONS = """\
Tools for the user's own account in HSE systems; most are SmartLMS (edu.hse.ru, Moodle).
Typical flow: list_courses, then get_course(course_id), then get_module(cmid, type) for one activity.
get_deadlines covers all courses at once; dates are in Europe/Moscow unless configured otherwise.
Taking a quiz: get_quiz_info(cmid), start_quiz_attempt(cmid), get_quiz_questions(cmid, attempt_id), set_quiz_answer for
each question, get_quiz_attempt_status, finish_quiz_attempt. An attempt counts for the grade and often there is only
one: the answers must be the user's own. Show the question, record what the user decided, never answer a graded quiz
for them. Start, next_quiz_page and finish cannot be undone: call them without confirm first, show the result and
repeat with confirm=true only after the user agrees.
For a finished quiz: list_quiz_attempts(cmid), then get_quiz_review(cmid) to go through questions and mistakes.
cmid (course module id) comes from get_course or get_deadlines; it is the id= in /mod/<type>/view.php?id=.
Tools that change something (submit_assignment, the quiz attempt tools, sop_submit, the electives_*,
servicedesk_* and lk_* writes) act on the user's real record: confirm with the user right before each call,
naming what will be sent. The server owner may have switched any tool off.
sop_* tools cover the student evaluation of teaching (СОП, lms.hse.ru/rt), same HSE login. It is anonymous but
mandatory and its results count in decisions about teachers: every rating and comment must come from the user.
Never invent or "suggest by default" answers. Before sop_submit show the user the full list of answers and send
only after they approve it.
servicedesk_* tools cover the user's requests (обращения) on pmo.hse.ru, the HSE service desk, same HSE login:
statuses, filled fields, staff replies, the forms of request types, customer transitions and approvals. They can
also file a request (servicedesk_create_request), comment, attach files, cancel a request or answer an approval.
Requests are official applications (scholarship, dormitory, documents): read the form with
servicedesk_get_request_type_fields, prepare every answer together with the user and never invent one, run the write
with dry_run, show the user the full list of fields and files, and send only after they approve it. The form lists
every field, also those the portal shows only after some choice: fill only the ones that apply. Apwide file fields
cannot be filled through the API; if a form needs one, the user files that request in the browser.
lk_* tools cover the personal cabinet lk.hse.ru, same HSE login: timetable (lk_get_schedule, lk_get_next_classes),
study programmes, scholarships, notifications, announcements, news, lk_list_claims (the one list of the user's
requests across pmo.hse.ru, bpm.hse.ru and Camunda), the service catalog (lk_list_services, lk_search_services),
the fields of a request form (lk_get_claim_form: help the user prepare answers; filing is done in the browser), the
staff and unit directory (lk_search_staff, lk_get_person, lk_list_units) and FAQ. Writes, each with dry_run:
lk_mark_notification_read, lk_mark_announcement_read, lk_add_contact / lk_remove_contact,
lk_add_favorite_service / lk_remove_favorite_service, lk_send_feedback (a message to the cabinet team signed with
the user's name: send only text the user approved).
electives_* tools cover course selection (courseselect.hse.ru / SmartWay): offered courses with request statuses,
the study plan, факультативы and МагоЛего catalogs, request history and class schedules by study group. The site has
its own ADFS login, which the client does by itself with the stored HSE password; if a call still says the token is
missing or expired, ask the user to run `hse-lms electives login`. op_id is needed only when
electives_list_operations returns several. Writing: electives_apply (a course from a catalog), then, once it is
'Принята', electives_choose_schedule (one group of every type; in wave 2 a course without a schedule is cancelled
the same day), electives_withdraw (the place is lost; first come, first served). Every write tool has dry_run:
show the user the result of a dry run first. Statuses change within an hour: re-read electives_list_courses.
vkr_* tools search the public catalog of HSE graduation theses (ВКР, www.hse.ru/edu/vkr/, no login, about 130 000
works): vkr_search by title words, student, supervisor, faculty, programme, year, level, grade; vkr_get_work for the
abstract and the full-text link; vkr_download_work saves the full text when the author published it. Names of
faculties and programmes are matched by vkr_search itself; vkr_list_filters shows them. Do not crawl all pages.
ruz_* tools read the public HSE class timetable (РУЗ, served by www.hse.ru, no login) of any study group or teacher.
For the user's own timetable prefer lk_get_schedule. A group: ruz_search_programs (programme name), then
ruz_get_program(url) for its groups with ids, then ruz_get_schedule(kind='group', id). A teacher: ruz_search_teachers,
then ruz_get_schedule(kind='person', id=person_id); lessons also carry lecturer ids for kind='lecturer'. Rooms and
individual student timetables are not public.
"""  # noqa: RUF001

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
SAVE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=True)
SUBMIT = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True)

_ATTEMPT = "From start_quiz_attempt, or attempt= in the address of the attempt page"

_P = ParamSpec("_P")
_R = TypeVar("_R")

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class DownloadResult(BaseModel):
    path: str
    name: str
    size: int


class InlineFile(BaseModel):
    name: str = Field(description="File name with extension, e.g. report.pdf")
    content_base64: str


def _explain(fn: Callable[_P, _R]) -> Callable[_P, _R]:
    """Let the model see why a call failed (our errors carry no secrets); other crashes stay generic."""

    @functools.wraps(fn)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        try:
            return fn(*args, **kwargs)
        except (LmsError, ValueError, FileNotFoundError) as e:
            raise ToolError(f"{type(e).__name__}: {e}") from e

    return wrapper


def _file_inputs(file_paths: list[str] | None, files: list[InlineFile] | None) -> list[FileInput]:
    """Paths on the server's machine plus inline base64 files."""
    items: list[FileInput] = [Path(p) for p in file_paths or []]
    try:
        items += [(f.name, base64.b64decode(f.content_base64, validate=True)) for f in files or []]
    except binascii.Error as e:
        raise ValueError(f"content_base64 is not valid base64: {e}") from e
    return items


_PLACEHOLDER = re.compile(r"\$\{[^}]*\}")


def drop_unset_settings(environ: MutableMapping[str, str] | None = None) -> list[str]:
    """Forget ``HSE_LMS_*`` variables that a plugin host passed without a value.

    Claude Code, Claude Desktop and Codex fill a server's environment from the plugin's settings. A setting the
    user left empty may arrive as ``""`` or as the unexpanded ``${user_config.name}``; either would otherwise be
    taken as a login, a password or a tool pattern. Returns the names that were dropped.
    """
    env = os.environ if environ is None else environ
    gone = [
        k for k, v in env.items() if k.startswith("HSE_LMS_") and (not v.strip() or _PLACEHOLDER.fullmatch(v.strip()))
    ]
    for k in gone:
        del env[k]
    return gone


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _env_off(name: str) -> bool:
    """The variable is set to an explicit "no"; unset means on."""
    return os.environ.get(name, "").strip().lower() in ("0", "false", "no", "off")


def _patterns(value: str | Sequence[str] | None) -> list[str]:
    items = value.replace(",", " ").split() if isinstance(value, str) else list(value or [])
    return [i.strip() for i in items if i.strip()]


def build_server(
    *,
    allow_submit: bool | None = None,
    allow_sop_submit: bool | None = None,
    disabled_tools: str | Sequence[str] | None = None,
    read_only: bool | None = None,
    download_dir: Path | None = None,
    lms: Lms | None = None,
    electives: Electives | None = None,
    vkr: Vkr | None = None,
    ruz: Ruz | None = None,
) -> MCPServer:
    """Build the MCP server. The client is created lazily on the first tool call.

    Args:
        allow_submit: expose ``submit_assignment``; ``None`` = on unless ``HSE_LMS_ALLOW_SUBMIT=0``.
        allow_sop_submit: expose ``sop_submit``; ``None`` = on unless ``HSE_LMS_ALLOW_SOP_SUBMIT=0``.
        disabled_tools: tool names or globs to leave out; ``None`` reads ``HSE_LMS_DISABLED_TOOLS``.
        read_only: leave out every tool that changes something in HSE systems; ``None`` reads ``HSE_LMS_READ_ONLY``.
        download_dir: where ``download_file`` saves; ``None`` reads ``HSE_LMS_DOWNLOAD_DIR``.
        lms: a ready client (tests, embedding); by default one is built from the environment.
        electives: a ready course selection client; by default one is built from the environment.
        vkr: a ready client for the theses catalog (tests); by default a new one.
        ruz: a ready client for the public timetable (tests); by default a new one.
    """
    submit = not _env_off("HSE_LMS_ALLOW_SUBMIT") if allow_submit is None else allow_submit
    downloads = download_dir or Path(os.environ.get("HSE_LMS_DOWNLOAD_DIR", "~/Downloads/hse-lms")).expanduser()
    sop_write = not _env_off("HSE_LMS_ALLOW_SOP_SUBMIT") if allow_sop_submit is None else allow_sop_submit
    off = _patterns(os.environ.get("HSE_LMS_DISABLED_TOOLS") if disabled_tools is None else disabled_tools)
    reads_only = _env_flag("HSE_LMS_READ_ONLY") if read_only is None else read_only
    state: dict[str, Lms] = {}
    surveys: dict[str, Sop] = {}
    desks: dict[str, ServiceDesk] = {}
    cabinets: dict[str, Lk] = {}
    picks: dict[str, Electives] = {}
    theses: dict[str, Vkr] = {}
    timetables: dict[str, Ruz] = {}
    guard = threading.Lock()

    def client() -> Lms:
        with guard:
            if "lms" not in state:
                state["lms"] = lms or Lms(cookie=os.environ.get("HSE_LMS_COOKIE"), allow_write=submit)
            return state["lms"]

    def quiz() -> Quiz:
        return Quiz(client(), allow_attempts=True)

    def sop() -> Sop:
        lms_client = client()
        with guard:
            if "sop" not in surveys:
                surveys["sop"] = Sop(lms_client, allow_submit=sop_write)
            return surveys["sop"]

    def desk() -> ServiceDesk:
        lms_client = client()
        with guard:
            if "desk" not in desks:
                desks["desk"] = ServiceDesk(lms_client)
            return desks["desk"]

    def cabinet() -> Lk:
        lms_client = client()
        with guard:
            if "lk" not in cabinets:
                cabinets["lk"] = Lk(lms_client)
            return cabinets["lk"]

    def choice() -> Electives:
        with guard:
            if "electives" not in picks:
                picks["electives"] = electives or Electives()
            return picks["electives"]

    def catalog() -> Vkr:
        with guard:
            if "vkr" not in theses:
                theses["vkr"] = vkr or Vkr()
            return theses["vkr"]

    def timetable() -> Ruz:
        with guard:
            if "ruz" not in timetables:
                timetables["ruz"] = ruz or Ruz()
            return timetables["ruz"]

    server = MCPServer(
        "hse-lms",
        instructions=INSTRUCTIONS,
        version=__version__,
        website_url="https://github.com/AlexeyShalaev/hse-lms-mcp",
    )
    registered: dict[str, ToolAnnotations] = {}

    def tool(*, annotations: ToolAnnotations) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
        """``server.tool`` that remembers the tool, so the configuration can switch it off afterwards."""

        def deco(fn: Callable[_P, _R]) -> Callable[_P, _R]:
            registered[fn.__name__] = annotations
            server.tool(annotations=annotations)(fn)
            return fn

        return deco

    @tool(annotations=READ)
    @_explain
    def whoami() -> SessionInfo:
        """Check the LMS session (logging in again if needed) and return the user id."""
        return client().whoami()

    @tool(annotations=READ)
    @_explain
    def list_courses(
        classification: Annotated[
            str, Field(description="inprogress | all | future | past | favourites | hidden")
        ] = "inprogress",
    ) -> list[Course]:
        """Courses the user is enrolled in."""
        return client().courses(classification)

    @tool(annotations=READ)
    @_explain
    def get_course(
        course_id: int,
        include_text: Annotated[
            bool, Field(description="Also read label texts and section summaries (one extra page load)")
        ] = False,
    ) -> CourseContents:
        """Sections of a course with their visible modules (cmid, type, name, url)."""
        return client().course(course_id, include_text)

    @tool(annotations=READ)
    @_explain
    def get_deadlines(days_back: int = 0, days_ahead: int = 60) -> list[Deadline]:
        """Due dates and closing times across all courses from the LMS calendar."""
        return client().deadlines(days_back, days_ahead)

    @tool(annotations=READ)
    @_explain
    def get_module(
        cmid: int,
        type: Annotated[str | None, Field(description="assign | quiz | page | url | folder | resource | forum")] = None,
    ) -> ModuleDetail:
        """Details of one activity: description, dates, attached files; for assignments the submission status
        and feedback, for pages the text, for url modules the target. type may be omitted after get_course."""
        return client().module(cmid, type)

    @tool(annotations=READ)
    @_explain
    def get_grades(course_id: int) -> list[GradeItem]:
        """The user's grade report for a course."""
        return client().grades(course_id)

    @tool(annotations=READ)
    @_explain
    def get_quiz_info(cmid: int) -> QuizInfo:
        """Dates, limits and past attempts of a quiz, and whether it can be attempted now. Starts nothing."""
        return quiz().info(cmid)

    @tool(annotations=READ)
    @_explain
    def get_quiz_attempt_status(
        cmid: int,
        attempt_id: Annotated[int, Field(description=_ATTEMPT)],
    ) -> QuizAttemptStatus:
        """Time left and which questions are answered in an attempt in progress, without their texts."""
        return quiz().status(cmid, attempt_id)

    @tool(annotations=READ)
    @_explain
    def get_quiz_questions(
        cmid: int,
        attempt_id: Annotated[int, Field(description=_ATTEMPT)],
        page: Annotated[
            int | None, Field(description="From 0; by default the first or, if sequential, current")
        ] = None,
    ) -> QuizAttemptPage:
        """One page of an attempt in progress: question texts, options with the values to answer with, pictures (save
        them with download_file), answers saved so far, time left."""
        return quiz().questions(cmid, attempt_id, page)

    @tool(annotations=SUBMIT)
    @_explain
    def start_quiz_attempt(
        cmid: int,
        password: Annotated[str | None, Field(description="Quiz password from the teacher, if there is one")] = None,
        confirm: Annotated[bool, Field(description="False only shows the rules and starts nothing")] = False,
    ) -> QuizStartResult:
        """Start a quiz attempt, or open the one in progress. Uses up an attempt and starts the clock: show the user
        the attempts allowed and the time limit first and pass confirm only after they agree."""
        return quiz().start(cmid, password=password, confirm=confirm)

    @tool(annotations=SUBMIT)
    @_explain
    def set_quiz_answer(
        cmid: int,
        attempt_id: Annotated[int, Field(description=_ATTEMPT)],
        slot: int,
        answer: Annotated[
            str | list[str] | dict[str, str],
            Field(
                description="One option value; a list of values if the question is multiple; all values in the new "
                "order if it is ordered; {key: value} for its fields; text for an essay"
            ),
        ],
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
    ) -> QuizAnswerResult:
        """Save the user's answer to one question and read it back. It can be changed until the attempt is finished.
        The answer is the user's decision: do not choose it for them in a graded quiz."""
        return quiz().set_answer(cmid, attempt_id, slot, answer, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def clear_quiz_answer(
        cmid: int, attempt_id: Annotated[int, Field(description=_ATTEMPT)], slot: int
    ) -> QuizAnswerResult:
        """Remove the saved answer to one question."""
        return quiz().clear_answer(cmid, attempt_id, slot)

    @tool(annotations=SUBMIT)
    @_explain
    def attach_quiz_files(
        cmid: int,
        attempt_id: Annotated[int, Field(description=_ATTEMPT)],
        slot: int,
        file_paths: list[str] | None = None,
        files: list[InlineFile] | None = None,
        replace: Annotated[bool, Field(description="Remove the files attached before")] = False,
    ) -> QuizAnswerResult:
        """Attach the user's files to an essay question (accepts_files). file_paths are paths on the server's machine;
        use files (base64) when the server is remote."""
        return quiz().attach_files(cmid, attempt_id, slot, _file_inputs(file_paths, files), replace=replace)

    @tool(annotations=SUBMIT)
    @_explain
    def set_quiz_flag(
        cmid: int, attempt_id: Annotated[int, Field(description=_ATTEMPT)], slot: int, flagged: bool = True
    ) -> str:
        """Flag a question to come back to it, or remove the flag. Does not affect the grade."""
        quiz().set_flag(cmid, attempt_id, slot, flagged)
        return f"slot {slot}: {'flagged' if flagged else 'flag removed'}"

    @tool(annotations=SUBMIT)
    @_explain
    def next_quiz_page(
        cmid: int,
        attempt_id: Annotated[int, Field(description=_ATTEMPT)],
        confirm: Annotated[bool, Field(description="False returns the current page and moves nothing")] = False,
    ) -> QuizAttemptPage:
        """Only for a sequential quiz: go to the next page. The current one cannot be opened again."""
        return quiz().next_page(cmid, attempt_id, confirm=confirm)

    @tool(annotations=SUBMIT)
    @_explain
    def finish_quiz_attempt(
        cmid: int,
        attempt_id: Annotated[int, Field(description=_ATTEMPT)],
        confirm: Annotated[bool, Field(description="False only shows which questions are answered")] = False,
    ) -> QuizFinishResult:
        """Submit all answers and finish the attempt for good. Show the user the unanswered questions first and pass
        confirm only after they agree. Then get_quiz_review shows the result if the teacher opened it."""
        return quiz().finish(cmid, attempt_id, confirm=confirm)

    @tool(annotations=READ)
    @_explain
    def list_quiz_attempts(cmid: int) -> list[QuizAttempt]:
        """The user's attempts at a quiz: status, times, marks and whether the review is open. Starts nothing."""
        return client().quiz_attempts(cmid)

    @tool(annotations=READ)
    @_explain
    def get_quiz_review(
        cmid: int,
        attempt_id: Annotated[
            int | None, Field(description="From list_quiz_attempts; the latest reviewable attempt by default")
        ] = None,
    ) -> QuizReview:
        """A finished quiz attempt: questions, the user's answers, marks, feedback and, if the teacher shows them,
        right answers. Pictures are in images: save them with download_file. Attempts in progress are not opened."""
        return client().quiz_review(cmid, attempt_id)

    @tool(annotations=READ)
    @_explain
    def get_forum(cmid: int, limit: int = 5) -> list[Discussion]:
        """Latest discussions of a forum module (e.g. announcements) with posts."""
        return client().forum(cmid, limit=limit)

    @tool(annotations=SAVE)
    @_explain
    def download_file(
        target: Annotated[str, Field(description="pluginfile.php URL from another tool, or a resource cmid")],
    ) -> DownloadResult:
        """Download a course file into the server's download directory and return its path."""
        p = client().download(target, downloads)
        return DownloadResult(path=str(p), name=p.name, size=p.stat().st_size)

    @tool(annotations=READ)
    @_explain
    def sop_list_events() -> SopEvents:
        """Rounds of the student evaluation of teaching (СОП) with status; open ones have an event_id."""
        return sop().events()

    @tool(annotations=READ)
    @_explain
    def sop_get_form(event_id: int) -> SopForm:
        """Questions of an open СОП questionnaire: name, kind (choice | text), text, course/teacher context and
        options. Opening it starts the site's 2-hour window to answer."""
        return sop().form(event_id)

    @tool(annotations=READ)
    @_explain
    def servicedesk_list_requests(
        status: Annotated[str, Field(description="OPEN_REQUESTS | CLOSED_REQUESTS | ALL_REQUESTS")] = "ALL_REQUESTS",
        search: Annotated[str | None, Field(description="Text to find in the summary")] = None,
        limit: int = 50,
    ) -> list[SdRequest]:
        """The user's requests on the HSE service desk (pmo.hse.ru) with status, dates and filled fields."""
        return desk().requests(status=status, search=search, limit=limit)

    @tool(annotations=READ)
    @_explain
    def servicedesk_get_request(
        key: Annotated[str, Field(description="Issue key, e.g. ITSUPP-70734")],
    ) -> SdRequestDetail:
        """One request with its fields and the comments the user can see, including staff replies."""
        return desk().request(key)

    @tool(annotations=READ)
    @_explain
    def servicedesk_list_desks() -> list[ServiceDeskInfo]:
        """Service desks (portals) of pmo.hse.ru available to the user."""
        return desk().desks()

    @tool(annotations=READ)
    @_explain
    def servicedesk_list_request_types(service_desk_id: int, search: str | None = None) -> list[SdRequestType]:
        """Kinds of requests a service desk accepts, e.g. certificates, dormitory, scholarship."""
        return desk().request_types(service_desk_id, search)

    @tool(annotations=READ)
    @_explain
    def servicedesk_get_request_type_fields(service_desk_id: int, request_type_id: int) -> list[SdField]:
        """Fields of a request form with allowed values, to help the user prepare it. Nothing is submitted."""
        return desk().request_type_fields(service_desk_id, request_type_id)

    @tool(annotations=READ)
    @_explain
    def servicedesk_list_transitions(
        key: Annotated[str, Field(description="Issue key, e.g. ITSUPP-70734")],
    ) -> list[SdTransition]:
        """Status changes the user may make on their request, e.g. cancel it. Often empty."""
        return desk().transitions(key)

    @tool(annotations=READ)
    @_explain
    def servicedesk_list_approvals(
        key: Annotated[str, Field(description="Issue key, e.g. ITSUPP-70734")],
    ) -> list[SdApproval]:
        """Approval steps of a request; can_answer means the user is an approver who has not answered yet."""
        return desk().approvals(key)

    @tool(annotations=SUBMIT)
    @_explain
    def servicedesk_create_request(
        service_desk_id: int,
        request_type_id: int,
        values: Annotated[
            dict[str, Any],
            Field(
                description="{field id or name: value} from servicedesk_get_request_type_fields. Options by value "
                "or label, a list for multi-selects, 'parent / child' for cascading selects, dates YYYY-MM-DD, "
                "date-times ISO (Moscow time without an offset), numbers, text"
            ),
        ],
        file_paths: Annotated[list[str] | None, Field(description="Files on the server's machine to attach")] = None,
        files: Annotated[list[InlineFile] | None, Field(description="Files to attach, base64")] = None,
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
    ) -> SdWrite:
        """File a new request (an official application) on pmo.hse.ru. The values are checked against the form
        first: required fields, allowed options, types. Real action on the user's record: run with dry_run, show
        the user every field and file, and send only after they approve it."""
        items = _file_inputs(file_paths, files)
        return desk().create_request(service_desk_id, request_type_id, values, items or None, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def servicedesk_add_comment(
        key: Annotated[str, Field(description="Issue key, e.g. ITSUPP-70734")],
        body: Annotated[str, Field(min_length=1, description="Comment text, as the user wants it")],
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
    ) -> SdWrite:
        """Add a public comment to the user's request; staff see it. Confirm the text with the user first."""
        return desk().comment(key, body, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def servicedesk_add_attachments(
        key: Annotated[str, Field(description="Issue key, e.g. ITSUPP-70734")],
        file_paths: Annotated[list[str] | None, Field(description="Files on the server's machine")] = None,
        files: Annotated[list[InlineFile] | None, Field(description="Files, base64")] = None,
        comment: Annotated[str | None, Field(description="Optional comment sent with the files")] = None,
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
    ) -> SdWrite:
        """Attach files to the user's request (public). Confirm the files with the user first."""
        return desk().attach(key, _file_inputs(file_paths, files), comment=comment, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def servicedesk_transition_request(
        key: Annotated[str, Field(description="Issue key, e.g. ITSUPP-70734")],
        transition: Annotated[str, Field(description="Id or name from servicedesk_list_transitions")],
        comment: Annotated[str | None, Field(description="Optional comment sent with the change")] = None,
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
    ) -> SdWrite:
        """Change the status of the user's request, e.g. cancel it. Usually cannot be undone: confirm first."""
        return desk().transition(key, transition, comment=comment, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def servicedesk_answer_approval(
        key: Annotated[str, Field(description="Issue key, e.g. ITSUPP-70734")],
        approval_id: Annotated[str, Field(description="Approval id from servicedesk_list_approvals")],
        decision: Literal["approve", "decline"],
        comment: Annotated[str | None, Field(description="Optional comment")] = None,
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
    ) -> SdWrite:
        """Approve or decline an approval step where the user is an approver. The decision is final: confirm it
        with the user first."""
        return desk().answer_approval(key, approval_id, decision, comment=comment, dry_run=dry_run)

    @tool(annotations=READ)
    @_explain
    def lk_get_profile() -> LkProfile:
        """The user's name, e-mail, roles and study programmes (group, year, status) from lk.hse.ru."""
        return cabinet().profile()

    @tool(annotations=READ)
    @_explain
    def lk_get_schedule(
        start: Annotated[date | None, Field(description="First day, YYYY-MM-DD; today by default")] = None,
        days: Annotated[int, Field(description="How many days, 1-62")] = 7,
    ) -> list[LkLesson]:
        """The user's class timetable: day, time (Moscow), course, kind, room, building, lecturer, online links."""
        return cabinet().schedule(start, days)

    @tool(annotations=READ)
    @_explain
    def lk_list_grants() -> list[LkGrant]:
        """Scholarships and grants in force with the order that granted them (no amounts)."""
        return cabinet().grants()

    @tool(annotations=READ)
    @_explain
    def lk_list_notifications(unread_only: bool = False, limit: int = 20) -> LkNotifications:
        """Notifications of the personal cabinet, newest first, with the unread count."""
        return cabinet().notifications(unread_only=unread_only, limit=limit)

    @tool(annotations=READ)
    @_explain
    def lk_list_news(limit: int = 15) -> list[LkNews]:
        """HSE news the cabinet picks for the user."""
        return cabinet().news(limit=limit)

    @tool(annotations=READ)
    @_explain
    def lk_list_claims(limit: int = 50) -> list[LkClaim]:
        """All the user's requests (заявки: certificates, military registration, service desk tickets) from every
        HSE back office in one list, newest first, with state and a link to the request."""
        return cabinet().claims(limit)

    @tool(annotations=READ)
    @_explain
    def lk_list_tasks(limit: int = 50) -> list[LkClaim]:
        """BPM tasks assigned to the user (approvals and the like), newest first."""
        return cabinet().tasks(limit)

    @tool(annotations=READ)
    @_explain
    def lk_list_sections() -> list[LkSection]:
        """Pages of lk.hse.ru this account can open, to see what else the cabinet offers."""
        return cabinet().sections()

    @tool(annotations=READ)
    @_explain
    def lk_get_next_classes() -> list[LkLesson]:
        """Classes of the nearest day that has any (today while classes are left), as the cabinet's main page."""
        return cabinet().next_classes()

    @tool(annotations=READ)
    @_explain
    def lk_list_important_notifications() -> list[LkNotification]:
        """Unread important notifications, the block on top of the cabinet's main page."""
        return cabinet().important_notifications()

    @tool(annotations=READ)
    @_explain
    def lk_list_announcements(unread_only: bool = False, limit: int = 20) -> LkAnnouncements:
        """Announcements (объявления) for the user's audience: pinned and important first, with links."""
        return cabinet().announcements(unread_only=unread_only, limit=limit)

    @tool(annotations=READ)
    @_explain
    def lk_get_news_item(
        url: Annotated[str, Field(description="url of a news item from lk_list_news that has no ://")],
    ) -> LkNewsItem:
        """Full text of a news item published in the cabinet itself. News from www.hse.ru are plain links."""
        return cabinet().news_item(url)

    @tool(annotations=READ)
    @_explain
    def lk_list_contacts() -> list[LkPerson]:
        """People the user keeps in contacts, with positions and work contacts."""
        return cabinet().contacts()

    @tool(annotations=READ)
    @_explain
    def lk_search_staff(
        query: Annotated[str | None, Field(description="Name or part of it")] = None,
        unit_id: Annotated[int | None, Field(description="Only this unit (id from lk_list_units)")] = None,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> LkPeople:
        """Find university employees by name, or list a unit's staff: positions, units, work e-mail, room, work
        phones. No private data (birth date, mobile phone, personal e-mail)."""
        return cabinet().staff(query, unit_id=unit_id, limit=limit, offset=offset)

    @tool(annotations=READ)
    @_explain
    def lk_get_person(
        user_id: Annotated[int | None, Field(description="id from lk_search_staff")] = None,
        email: Annotated[str | None, Field(description="Work e-mail, instead of user_id")] = None,
    ) -> LkPerson:
        """One employee's card: all positions with the head of each unit, rooms, work phones."""
        return cabinet().person(user_id=user_id, email=email)

    @tool(annotations=READ)
    @_explain
    def lk_list_units(
        parent_id: Annotated[int | None, Field(description="Units inside this one; the top level when omitted")] = None,
        search: Annotated[str | None, Field(description="Find units by name instead (with the units above)")] = None,
    ) -> list[LkUnit]:
        """Units (подразделения) of the university with how many people work there. Pass an id to lk_search_staff
        (unit_id) for its staff or to lk_get_unit_tree for its place in the structure."""
        if search:
            return cabinet().search_units(search)
        return cabinet().units(parent_id)

    @tool(annotations=READ)
    @_explain
    def lk_get_unit_tree(unit_id: int) -> list[LkUnit]:
        """The way from the top of the university down to a unit: every level with the units inside it."""
        return cabinet().unit_tree(unit_id)

    @tool(annotations=READ)
    @_explain
    def lk_list_services(
        folder: Annotated[str | None, Field(description="A folder's `folder` value; the top when omitted")] = None,
        mine: Annotated[bool, Field(description="The user's favourite services instead")] = False,
        popular: Annotated[
            Literal["global", "personal"] | None, Field(description="Services opened most, instead")
        ] = None,
    ) -> LkCatalog:
        """The service catalog of the cabinet, one folder at a time: certificates, applications, IT and admin
        services. A service with form_slug is a request form of the cabinet: see lk_get_claim_form."""
        if mine:
            return LkCatalog(items=cabinet().my_services())
        if popular:
            return LkCatalog(items=cabinet().popular_services(popular))
        return cabinet().services(folder)

    @tool(annotations=READ)
    @_explain
    def lk_search_services(query: str, limit: Annotated[int, Field(ge=1, le=100)] = 20) -> list[LkService]:
        """Find services of the catalog by words (e.g. справка, общежитие, академический отпуск)."""
        return cabinet().search_services(query, limit=limit)

    @tool(annotations=READ)
    @_explain
    def lk_get_claim_form(
        service: Annotated[str, Field(description="form_slug of a service, or its url /student-service/<slug>?...")],
        form_type: Annotated[str | None, Field(description="form_type of the service (components)")] = None,
        all_fields: Annotated[bool, Field(description="Every field of the form, not only those of form_type")] = False,
    ) -> LkClaimForm:
        """Fields of a request form (заявка) with options and whether the site takes a new request now, to help the
        user prepare the answers. Nothing is sent: the user files it in the browser at the link in `note`. One
        form serves many request types; for_type marks the fields of this type, prefilled the ones the site fills
        from the user's data."""
        return cabinet().claim_form(service, form_type, all_fields=all_fields)

    @tool(annotations=READ)
    @_explain
    def lk_get_faq(
        category: Annotated[str | None, Field(description="Category url; the list of categories when omitted")] = None,
    ) -> LkFaq:
        """Help articles of the cabinet: categories, or the questions and answers of one category."""
        return cabinet().faq(category)

    @tool(annotations=READ)
    @_explain
    def lk_search_faq(query: str) -> list[LkFaqItem]:
        """Help articles of the cabinet whose question or tags match the words."""
        return cabinet().search_faq(query)

    @tool(annotations=SUBMIT)
    @_explain
    def lk_mark_notification_read(
        notification_id: Annotated[int, Field(description="id from lk_list_notifications")],
        dry_run: Annotated[bool, Field(description="Only show what would be sent")] = False,
    ) -> LkWrite:
        """Mark a notification of the cabinet as read."""
        return cabinet().mark_notification_read(notification_id, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def lk_mark_announcement_read(
        announcement_id: Annotated[int, Field(description="id from lk_list_announcements")],
        read: Annotated[bool, Field(description="false: mark it unread again")] = True,
        dry_run: Annotated[bool, Field(description="Only show what would be sent")] = False,
    ) -> LkWrite:
        """Mark an announcement as read (or unread). Pinned announcements cannot be changed."""
        return cabinet().mark_announcement_read(announcement_id, read=read, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def lk_add_contact(
        user_id: Annotated[int, Field(description="id from lk_search_staff")],
        dry_run: Annotated[bool, Field(description="Only show what would be sent")] = False,
    ) -> LkWrite:
        """Add an employee to the user's contacts in the cabinet."""
        return cabinet().add_contact(user_id, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def lk_remove_contact(
        user_id: Annotated[int, Field(description="id from lk_list_contacts")],
        dry_run: Annotated[bool, Field(description="Only show what would be sent")] = False,
    ) -> LkWrite:
        """Remove a person from the user's contacts in the cabinet."""
        return cabinet().remove_contact(user_id, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def lk_add_favorite_service(
        service_id: Annotated[int, Field(description="id of a service from lk_list_services")],
        dry_run: Annotated[bool, Field(description="Only show what would be sent")] = False,
    ) -> LkWrite:
        """Add a catalog service to the user's favourites (the services widget of the main page)."""
        return cabinet().add_favorite_service(service_id, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def lk_remove_favorite_service(
        service_id: Annotated[int, Field(description="id from lk_list_services(mine=true)")],
        dry_run: Annotated[bool, Field(description="Only show what would be sent")] = False,
    ) -> LkWrite:
        """Remove a service from the user's favourites."""
        return cabinet().remove_favorite_service(service_id, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def lk_send_feedback(
        text: Annotated[str, Field(min_length=1, description="The message, exactly as the user approved it")],
        topic: Annotated[Literal["elk", "postgraduate"], Field(description="elk: the cabinet; postgraduate")] = "elk",
        dry_run: Annotated[bool, Field(description="Only show what would be sent")] = False,
    ) -> LkWrite:
        """Send a question or a bug report about the cabinet to its support team, signed with the user's name and
        e-mail; the answer comes by e-mail. Show the user the text (dry_run) and send only after they approve."""
        return cabinet().send_feedback(text, topic=topic, dry_run=dry_run)

    if sop_write:

        @tool(annotations=SUBMIT)
        @_explain
        def sop_submit(
            event_id: int,
            answers: Annotated[
                dict[str, str], Field(description="{question name: option value or label | comment text}")
            ],
            confirm: Annotated[bool, Field(description="True only after the user approved these exact answers")],
            allow_partial: bool = False,
        ) -> SopSubmitResult:
            """Send the user's СОП questionnaire. It cannot be changed afterwards. Every answer must come from the
            user; show them the complete list (question, answer) and call with confirm=true only after approval."""
            if not confirm:
                raise ValueError("not sent: show the answers to the user and pass confirm=true after they approve")
            return sop().submit(event_id, answers, allow_partial=allow_partial)

    @tool(annotations=READ)
    @_explain
    def electives_whoami() -> ElectivesUser:
        """Check the course selection token and return whose it is."""
        return choice().user()

    @tool(annotations=READ)
    @_explain
    def electives_list_operations() -> list[SelectionOp]:
        """Selection operations: one per programme and year the student chooses courses for."""
        return choice().operations()

    @tool(annotations=READ)
    @_explain
    def electives_get_campaign(
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> CampaignInfo:
        """Current stage and wave of the course selection campaign."""
        return choice().campaign(op_id)

    @tool(annotations=READ)
    @_explain
    def electives_list_courses(
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> ElectiveCourses:
        """Courses on offer with the student's request status (e.g. 'Включена в ИУП'), credits, modules, groups."""
        return choice().courses(op_id)

    @tool(annotations=READ)
    @_explain
    def electives_get_study_plan(
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> StudyPlan:
        """The student's curriculum as a tree: sections, and inside them courses (kind=course) with credits,
        modules and the course id for electives_get_schedule."""
        return choice().study_plan(op_id)

    @tool(annotations=READ)
    @_explain
    def electives_list_catalog(
        tab_id: Annotated[
            int,
            Field(
                description="Catalog tab: 1 по выбору (own plan), 3 факультативы, 5 английский язык, "
                "6 дополнительные дисциплины; 2 and 4 are unnamed"
            ),
        ] = 3,
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> ElectiveCatalog:
        """Courses on offer in one catalog tab, by default the факультативы from the whole university: credits,
        modules, campus, faculty, whether it is paid, the minimum grade, free places. Pass a course id to
        electives_get_schedule to see when it meets."""
        return choice().catalog(tab_id, op_id)

    @tool(annotations=READ)
    @_explain
    def electives_list_magolego(
        search: Annotated[str | None, Field(description="Substring of the course or faculty name")] = None,
        module: Annotated[int | None, Field(ge=1, le=4, description="Only courses that run in this module")] = None,
        only_free: Annotated[bool, Field(description="Only courses with free places")] = False,
        limit: Annotated[int, Field(ge=1, le=300, description="At most this many courses")] = 50,
        slot_id: Annotated[
            str | None, Field(description="Plan slot (pool=true node of the study plan); only when there are several")
        ] = None,
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> ElectiveCatalog:
        """МагоЛего: courses of other HSE master's programmes on offer for the plan's pool slot (about a thousand),
        with credits, modules, campus, audience and free places. Filter with search/module/only_free; `total` is
        the number of matches before the limit. Opens in wave 2. Apply with electives_apply."""
        res = choice().magolego(slot_id, op_id)
        rows = [
            c
            for c in res.courses
            if (module is None or module in c.modules)
            and (not only_free or (c.places or 0) > 0)
            and (not search or search.lower() in f"{c.name} {c.faculty}".lower())
        ]
        return res.model_copy(update={"courses": rows[:limit], "total": len(rows)})

    @tool(annotations=READ)
    @_explain
    def electives_get_minor(
        slot_id: Annotated[
            str | None, Field(description="Minor slot id; omit to get the minor plan with its slots")
        ] = None,
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> ElectiveCatalog | dict[str, Any]:
        """The student's minor: without slot_id the minor plan as the site returns it (chosen minor, its slots
        with id and id_sp, free places); with slot_id the courses on offer for that slot with free places.
        Empty for students without a minor. Apply with electives_apply(minor_slot=id, minor_parent=id_sp)."""
        return choice().minor(slot_id, op_id) if slot_id else choice().minor_plan(op_id)

    @tool(annotations=READ)
    @_explain
    def electives_get_request_history(
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> list[dict[str, Any]]:
        """Status changes of the student's course and study group requests in the current campaign."""
        return choice().request_history(op_id)

    @tool(annotations=READ)
    @_explain
    def electives_get_schedule(
        proposal_id: Annotated[
            str | None, Field(description="Course id from electives_list_courses; omit for all requested courses")
        ] = None,
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> list[CourseSchedule]:
        """Class schedule of one course, or of every course with a request status, split by study group.
        mine=true marks the student's groups; the other groups of the course are the alternatives."""
        return choice().schedule(proposal_id, op_id)

    @tool(annotations=READ)
    @_explain
    def vkr_search(
        title: Annotated[str | None, Field(description="Words of the thesis title")] = None,
        student: Annotated[str | None, Field(description="Author's name, any part (surname is enough)")] = None,
        supervisor: Annotated[str | None, Field(description="Supervisor's name, any part")] = None,
        faculty: Annotated[
            str | None, Field(description="Campus or faculty: id from vkr_list_filters, or its name or part of it")
        ] = None,
        program: Annotated[
            str | None, Field(description="Programme: value like p123 from vkr_list_filters, or its name")
        ] = None,
        year: Annotated[int | None, Field(ge=2000, le=2100, description="Year of the defence")] = None,
        level: Annotated[Literal["bachelor", "master"] | None, Field(description="Degree level")] = None,
        min_rating: Annotated[int | None, Field(ge=7, le=10, description="Grade this high or higher")] = None,
        full_text: Annotated[
            bool | None, Field(description="true: only works with a published full text; false: only without")
        ] = None,
        language: Annotated[Literal["ru", "en"] | None, Field(description="Language the work is written in")] = None,
        page: Annotated[int, Field(ge=1, description="Page, 10 works each")] = 1,
    ) -> VkrPage:
        """Search the public catalog of HSE graduation theses (VKR). Filters combine with AND; total is the number
        of matches, 10 per page. Results have no abstract: call vkr_get_work for it."""
        return catalog().search(
            title=title,
            student=student,
            supervisor=supervisor,
            faculty=faculty,
            program=program,
            year=year,
            level=level,
            min_rating=min_rating,
            full_text=full_text,
            language=language,
            page=page,
        )

    @tool(annotations=READ)
    @_explain
    def vkr_get_work(
        work_id: Annotated[int, Field(description="Thesis id from vkr_search (the number in /edu/vkr/<id>)")],
        lang: Annotated[
            Literal["ru", "en"] | None, Field(description="en: English title and abstract, if has_en_version")
        ] = None,
    ) -> VkrWork:
        """One graduation thesis: title, author, supervisors, programme, year, grade, the full abstract and
        file_url when the author published the full text."""
        return catalog().work(work_id, lang=lang)

    @tool(annotations=READ)
    @_explain
    def vkr_list_filters(
        search: Annotated[
            str | None, Field(description="Keep only campuses, faculties and programmes whose name contains this")
        ] = None,
    ) -> VkrFilters:
        """Values for vkr_search: campuses with faculties (ids), programmes (p-values), years, grades."""
        f = catalog().filters()
        if not search:
            return f
        key = search.casefold()
        campuses = [
            c.model_copy(
                update={
                    "faculties": c.faculties
                    if key in c.title.casefold()
                    else [o for o in c.faculties if key in o.title.casefold()]
                }
            )
            for c in f.campuses
        ]
        return f.model_copy(
            update={
                "campuses": [c for c in campuses if c.faculties or key in c.title.casefold()],
                "programs": [o for o in f.programs if key in o.title.casefold()],
            }
        )

    @tool(annotations=READ)
    @_explain
    def vkr_suggest(
        kind: Annotated[Literal["title", "student", "supervisor"], Field(description="Which field to complete")],
        query: Annotated[str, Field(min_length=1, description="Beginning of a name or title words")],
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> list[str]:
        """Exact names or titles the catalog knows, as the site suggests them while typing."""
        return catalog().suggest(kind, query)[:limit]

    @tool(annotations=SAVE)
    @_explain
    def vkr_download_work(
        work_id: Annotated[int, Field(description="Thesis id; its vkr_get_work must have a file_url")],
    ) -> DownloadResult:
        """Download the published full text of a thesis into the server's download directory."""
        p = catalog().download(work_id, downloads / "vkr")
        return DownloadResult(path=str(p), name=p.name, size=p.stat().st_size)

    @tool(annotations=READ)
    @_explain
    def ruz_search_programs(
        query: Annotated[str, Field(min_length=1, description="Words of the programme name")],
        level: Annotated[Literal["bachelor", "master"] | None, Field(description="Degree level")] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> list[RuzProgram]:
        """Find HSE degree programmes on every campus by name; url goes to ruz_get_program."""
        return timetable().programs(query, level=level, limit=limit)

    @tool(annotations=READ)
    @_explain
    def ruz_get_program(
        url: Annotated[
            str, Field(description="Programme site from ruz_search_programs, e.g. https://www.hse.ru/ba/ami/")
        ],
    ) -> RuzProgramTimetable:
        """Study groups of a programme by year of study with their timetable ids, the campus class times (pairs) and
        the study modules with dates."""
        return timetable().program(url)

    @tool(annotations=READ)
    @_explain
    def ruz_search_teachers(
        query: Annotated[str, Field(min_length=3, description="At least 3 letters of the name, surname is enough")],
        limit: Annotated[int, Field(ge=1, le=100)] = 10,
    ) -> list[RuzTeacher]:
        """Find HSE staff by name with their positions; person_id goes to ruz_get_schedule(kind='person')."""
        return timetable().teachers(query, limit=limit)

    @tool(annotations=READ)
    @_explain
    def ruz_get_schedule(
        kind: Annotated[
            Literal["group", "lecturer", "person"],
            Field(description="group: id from ruz_get_program; lecturer: lecturer id from a lesson; person: person_id"),
        ],
        id: Annotated[int, Field(description="Id of that kind")],
        start: Annotated[date | None, Field(description="First day, YYYY-MM-DD; today by default")] = None,
        days: Annotated[int, Field(ge=1, le=366, description="How many days")] = 7,
    ) -> list[RuzLesson]:
        """Public timetable of any study group or teacher: day, time, discipline, kind, room, building, teachers,
        groups, online links. An empty list means no classes in the period or an unknown id."""
        return timetable().schedule(kind, id, start, days)

    if submit:

        @tool(annotations=SUBMIT)
        @_explain
        def submit_assignment(
            cmid: int,
            file_paths: list[str] | None = None,
            files: list[InlineFile] | None = None,
            replace: Annotated[
                bool, Field(description="Replace files already submitted; only when the user asked to replace")
            ] = False,
        ) -> SubmitResult:
            """Upload files as the user's submission to an assignment and save it, then verify the upload.
            Only call after the user explicitly confirmed which files go to which assignment.
            file_paths are paths on the server's machine; use files (base64) when the server is remote.
            If the submission already has files it is refused unless replace is true; replacing removes the
            old files, so confirm that with the user too."""
            return client().submit_assignment(cmid, _file_inputs(file_paths, files), replace=replace)

    @tool(annotations=SUBMIT)
    @_explain
    def electives_apply(
        course_ids: Annotated[
            list[str],
            Field(
                min_length=1,
                description="Course ids from electives_list_catalog, electives_list_magolego or electives_get_minor",
            ),
        ],
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
        tab_id: Annotated[
            int | None, Field(description="Look only in this catalog tab; by default every tab and МагоЛего")
        ] = None,
        minor_slot: Annotated[str | None, Field(description="Minor slot id from electives_get_minor")] = None,
        minor_parent: Annotated[str | None, Field(description="That minor slot's id_sp")] = None,
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> ElectivesWrite:
        """Apply for courses (any catalog tab, МагоЛего or a minor slot) on courseselect.hse.ru. Real action on
        the user's record: confirm first. Places go first come, first served; at most 10 requests in
        processing; one application every 30 s. Once a request is 'Принята', pick its groups with
        electives_choose_schedule."""
        return choice().apply(
            course_ids,
            tab_id=tab_id,
            minor_slot=minor_slot,
            minor_parent=minor_parent,
            op_id=op_id,
            dry_run=dry_run,
        )

    @tool(annotations=SUBMIT)
    @_explain
    def electives_choose_schedule(
        course_id: Annotated[str, Field(description="Course id with a request, from electives_list_courses")],
        group_ids: Annotated[
            list[str] | None,
            Field(description="One group of every type (from electives_get_schedule); omit when each type has one"),
        ] = None,
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> ElectivesWrite:
        """Pick the study groups (timetable) of a course the user has a request for. Groups picked before and not
        picked now are released. Real action on the user's record: confirm first."""
        return choice().choose_schedule(course_id, group_ids, op_id=op_id, dry_run=dry_run)

    @tool(annotations=SUBMIT)
    @_explain
    def electives_withdraw(
        course_ids: Annotated[list[str], Field(min_length=1, description="Course ids from electives_list_courses")],
        dry_run: Annotated[bool, Field(description="Only check and show what would be sent")] = False,
        op_id: Annotated[
            str | None, Field(description="Selection operation id; only when the student has several")
        ] = None,
    ) -> ElectivesWrite:
        """Withdraw course requests with their groups. The place is lost: applying again is possible only while
        there are free places. Real action on the user's record: confirm first."""
        return choice().withdraw(course_ids, op_id=op_id, dry_run=dry_run)

    for name, hints in registered.items():
        writes = hints.destructive_hint is True
        if (reads_only and writes) or any(fnmatch.fnmatchcase(name, pat) for pat in off):
            server.remove_tool(name)
    return server


class BearerAuth:
    """Pure ASGI middleware: every HTTP request must carry ``Authorization: Bearer <token>``."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app, self.token = app, token.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            got = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not (got.startswith(b"Bearer ") and hmac.compare_digest(got[7:].strip(), self.token)):
                headers = [(b"content-type", b"text/plain"), (b"www-authenticate", b"Bearer")]
                await send({"type": "http.response.start", "status": 401, "headers": headers})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self.app(scope, receive, send)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="hse-lms-mcp", description="MCP server for HSE study systems (SmartLMS and more)")
    ap.add_argument("--transport", choices=["stdio", "http"], default=os.environ.get("HSE_LMS_MCP_TRANSPORT", "stdio"))
    ap.add_argument("--host", default=os.environ.get("HSE_LMS_MCP_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("HSE_LMS_MCP_PORT", "8000")))
    ap.add_argument(
        "--disable-tools",
        default=None,
        help="comma-separated tool names or globs to switch off (or HSE_LMS_DISABLED_TOOLS)",
    )
    ap.add_argument(
        "--read-only",
        action="store_true",
        default=None,
        help="switch off every tool that changes something in HSE systems",
    )
    ap.add_argument("--allow-submit", action="store_true", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--download-dir", type=Path, default=None)
    ap.add_argument(
        "--no-auth", action="store_true", help="serve HTTP without a bearer token (only behind your own auth proxy)"
    )
    return ap


def http_app(server: MCPServer, host: str, token: str, *, no_auth: bool = False) -> ASGIApp:
    """The streamable HTTP app, behind a bearer token. Refuses a non-local address without one."""
    if not token and host not in ("127.0.0.1", "localhost", "::1") and not no_auth:
        raise SystemExit("refusing to serve HTTP on a non-local address without HSE_LMS_MCP_TOKEN (or pass --no-auth)")
    app: ASGIApp = server.streamable_http_app(host=host)
    return BearerAuth(app, token) if token else app


def run(argv: Sequence[str] | None = None) -> None:
    drop_unset_settings()
    a = build_parser().parse_args(argv)
    server = build_server(
        allow_submit=a.allow_submit,
        disabled_tools=a.disable_tools,
        read_only=a.read_only,
        download_dir=a.download_dir,
    )
    if a.transport == "stdio":
        server.run("stdio")
        return
    app = http_app(server, a.host, os.environ.get("HSE_LMS_MCP_TOKEN", ""), no_auth=a.no_auth)
    uvicorn.run(app, host=a.host, port=a.port, log_level="info")


def main() -> None:
    run(sys.argv[1:])


if __name__ == "__main__":
    main()
