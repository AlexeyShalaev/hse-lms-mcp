# hse-lms-mcp for AI agents

> One page holding everything a coding assistant needs to use hse-lms-mcp
> correctly, plus a map of where the rest of the documentation keeps the details it
> leaves out. Give an agent this page rather than the whole site.

| | |
|---|---|
| Package | `hse-lms-mcp` on PyPI, import root `hse_lms` |
| Requires | Python 3.10+ |
| Install | `pip install hse-lms-mcp` (or `uv tool install hse-lms-mcp` for the CLI) |
| Console scripts | `hse-lms` (CLI), `hse-lms-mcp` (MCP server) |
| Source | <https://github.com/AlexeyShalaev/hse-lms-mcp> |

## How to read this page

Every page of this site is also served as raw Markdown at its own URL with `.md` in
place of the trailing slash — this page is `/agents.md`, the quick start is
`/guide/quickstart.md`. The API reference is the exception: read it as HTML or read the
docstrings in the source.

[Rules that hold or break the code](#rules-that-hold-or-break-the-code) is where
correctness lives. Every name below is in the public API; do not guess methods that
sound plausible.

## Scope

**It does** read one user's own account in HSE SmartLMS (`https://edu.hse.ru`, a Moodle
4 instance behind HSE's Keycloak SSO): enrolled courses, course sections and modules,
calendar deadlines across all courses, activity details (assignment status and
feedback, page text, url targets, quiz info, folder files), the user's grade report,
forum posts, file downloads. It can submit files to an assignment when writes are
explicitly enabled. `Sop` covers the student evaluation of teaching (СОП) at
`https://lms.hse.ru/rt` with the same SSO session, and `ServiceDesk` covers the user's requests on the HSE
service desk `https://pmo.hse.ru` (Jira Service Management): reading, and filing a request, commenting, attaching
files, customer transitions and approvals, each with `dry_run`; and `Lk` covers the personal cabinet
`https://lk.hse.ru` (timetable, programmes, scholarships, notifications, announcements, the unified list of
requests, the service catalog and the fields of its request forms, the staff and unit directory, FAQ) with a few
small writes (mark read, contacts, favourite services, feedback to the cabinet team).
Separately, `Electives` reads the same user's course selection system (`https://courseselect.hse.ru`, alias
`smartway.hse.ru`), including applying, choosing the schedule and withdrawing, and `Vkr` searches the public
catalog of graduation theses (`https://www.hse.ru/edu/vkr/`, no login), and `Ruz` reads the public class timetable of
any study group or teacher (the data of ruz.hse.ru, served by www.hse.ru, no login). It ships as a Python SDK, a CLI and
an MCP server (stdio or
streamable HTTP with a bearer token).

**It does not** work with other Moodle sites, other universities or other people's
accounts; it has no teacher or admin features (grading, editing courses, enrolment);
it does not start quiz attempts, post to forums, send messages, delete a submission
without replacing it, or press a separate "Submit for grading" button; it does not use
the Moodle REST/mobile web-service token (HSE does not issue one). There is no async
API. It is unofficial and not affiliated with HSE.

## Mental model

- `Lms` is a client bound to one account. It holds an `httpx.Client`, a cookie jar and
  the Moodle `sesskey`. Calls are serialized by a lock and rate-limited
  (`min_interval`, 0.7 s by default).
- Login is lazy: the first call makes sure there is a live session. Order: saved or
  given cookie, then silent SSO renewal through Keycloak, then the password, once.
  `login()` does the same explicitly.
- Ids: `course_id` (from `courses()`), `cmid` = course module id, the `id=` of
  `/mod/<type>/view.php`. `module()` needs the module `type`, which `course()` and
  `deadlines()` return.
- Everything returns pydantic models from `hse_lms.models` (re-exported at the root).

## Wiring

```python
from hse_lms import Lms

with Lms() as lms:  # credentials from env, keyring or ~/.config/hse-lms
    for d in lms.deadlines(days_ahead=14):
        print(d.due.isoformat(), d.course, d.name, d.cmid, d.type)

    contents = lms.course(12345)
    for section in contents.sections:
        for m in section.modules:
            if m.type == "assign":
                detail = lms.module(m.cmid, m.type)
                if detail.submission:
                    print(detail.title, detail.submission.submitted, detail.submission.rows)
```

## API

`Lms(*, cookie=None, username=None, password=None, session_file=True, allow_password=True,
allow_write=False, use_keyring=True, min_interval=0.7, timeout=30.0,
timezone="Europe/Moscow", transport=None)`

| Argument | Meaning |
|---|---|
| `cookie` | `MoodleSession` value or a `name=value; ...` header from the browser |
| `username`, `password` | override env, keyring and `credentials.json` |
| `session_file` | `True` = `<config dir>/session.json`, a path, or `None`/`False` = memory only |
| `allow_password` | `False` = only a live session or SSO renewal, never the password |
| `allow_write` | must be `True` for `submit_assignment` |
| `timezone` | IANA zone of every returned `datetime` |
| `transport` | an `httpx.BaseTransport`, e.g. `httpx.MockTransport` in tests |

| Method | Arguments | Returns |
|---|---|---|
| `login` | `password_prompt: Callable[[str], str \| None] \| None = None` | `SessionInfo(userid, login_path)`; `login_path` is `session`, `sso` or `password` |
| `whoami` | | `SessionInfo` |
| `courses` | `classification="inprogress"` (`all`, `future`, `past`, `favourites`, `hidden`) | `list[Course]` |
| `course` | `course_id: int, include_text=False` | `CourseContents(course_id, sections: list[Section])`; `Section.modules: list[Module]` |
| `deadlines` | `days_back=0, days_ahead=60, limit=50` | `list[Deadline]` (`due`, `course`, `cmid`, `type`, `actionable`, `overdue`) |
| `module` | `cmid: int, type: str \| None = None` | `ModuleDetail` (`title`, `dates`, `description`, `files`, `submission`, `text`, `target_url`, `quiz_info`) |
| `assignment` | `cmid: int` | `ModuleDetail` with `submission: SubmissionStatus` |
| `grades` | `course_id: int` | `list[GradeItem]` (`name`, `type`, `cmid`, `grade`, `range`, `percentage`, `feedback`) |
| `quiz_attempts` | `cmid: int` | `list[QuizAttempt]` (`number`, `attempt_id`, `can_review`, `summary`, `note`), latest first |
| `quiz_review` | `cmid: int, attempt_id: int \| None = None` | `QuizReview` of a finished attempt: `questions: list[QuizQuestion]` (`text`, `options`, `blanks`, `response`, `mark`, `right_answer`, ...) |
| `forum` | `cmid: int, limit=10, posts_per_discussion=20` | `list[Discussion]` with `posts: list[Post]` |
| `read_file` | `target: str \| int` (pluginfile URL or resource cmid) | `tuple[str, bytes]` (name, content) |
| `download` | `target: str \| int, dest_dir: Path \| str = "."` | `Path` of the saved file |
| `submit_assignment` | `cmid: int, files: Iterable[Path \| str \| tuple[str, bytes]], *, replace=False` | `SubmitResult(cmid, uploaded, verified, status)` |
| `course_state` | `course_id: int` | raw `core_courseformat_get_state` dict |
| `ajax` | `method: str, args: dict` | raw `data` of a Moodle AJAX call |
| `get` | `path: str` | `httpx.Response` of an edu.hse.ru page |
| `close` | | closes the HTTP pool; `Lms` is also a context manager |

`SubmissionStatus` fields: `submitted`, `graded`, `rows: dict[str, str]` (the status
table as shown, language varies), `files: list[FileRef]`, `feedback`, `can_edit`,
`needs_final_submit`.

MCP tools (server `hse-lms-mcp`): `whoami`, `list_courses`, `get_course`,
`get_deadlines`, `get_module`, `get_grades`, `get_quiz_info`, `get_quiz_attempt_status`, `list_quiz_attempts`, `get_quiz_review`, `get_forum`, `download_file` and, only with
`submit_assignment(cmid, file_paths?, files?, replace?)` where `files` items are `{name, content_base64}`.

Every MCP tool is on by default. `HSE_LMS_DISABLED_TOOLS` / `--disable-tools` (comma-separated names or
`fnmatch` globs) removes tools, `HSE_LMS_READ_ONLY=1` / `--read-only` removes every destructive one
(`submit_assignment`, the quiz writes, `sop_submit`, `electives_apply`, `electives_choose_schedule`, `electives_withdraw`,
`servicedesk_create_request`, `servicedesk_add_comment`, `servicedesk_add_attachments`,
`servicedesk_transition_request`, `servicedesk_answer_approval` and the `lk_*` writes:
`lk_mark_notification_read`, `lk_mark_announcement_read`, `lk_add_contact`, `lk_remove_contact`,
`lk_add_favorite_service`, `lk_remove_favorite_service`, `lk_send_feedback`);
`HSE_LMS_ALLOW_SUBMIT=0` and `HSE_LMS_ALLOW_SOP_SUBMIT=0` still work. `build_server(disabled_tools=...,
read_only=...)` does the same in code.

### Quiz attempts (`Quiz`)

`Quiz(lms=None, *, allow_attempts=False, **lms_kwargs)`. Reading: `info(cmid)`, `status(cmid, attempt_id)`,
`questions(cmid, attempt_id, page=None)`. With `allow_attempts=True`: `start(cmid, password=None, confirm=False)`,
`set_answer(cmid, attempt_id, slot, answer, dry_run=False)`, `clear_answer(...)`, `set_flag(..., flagged=True)`,
`next_page(..., confirm=False)` for sequential quizzes and `finish(..., confirm=False)`.

- `answer`: an option value; a list of values when `QuizTask.multiple`; every value in the new order when
  `ordered`; `{key: value}` for `QuizTask.fields`; plain text for an essay. `attach_files(cmid, attempt_id, slot,
  files, replace=False)` adds files when `accepts_files`. Types with `supported=False` (drag and drop) are for the
  browser.
- One call sends the fields of one question and reads them back; other answers are not touched.
- `start`, `next_page` and `finish` cannot be undone: without `confirm=True` they send nothing.
- MCP tools: `get_quiz_info`, `get_quiz_attempt_status`, `get_quiz_questions` and the writes `start_quiz_attempt`,
  `set_quiz_answer`, `clear_quiz_answer`, `attach_quiz_files`, `set_quiz_flag`, `next_quiz_page`,
  `finish_quiz_attempt`. All are on by default; `HSE_LMS_DISABLED_TOOLS=*quiz*` removes them.
- Answers to a graded quiz must be the user's own: show the question, record the user's decision, and let the
  user confirm the start and the finish.

### Teaching evaluation (`Sop`)

`Sop(lms=None, *, allow_submit=False, **lms_kwargs)` reuses the `Lms` Keycloak session through
lk.hse.ru (no extra login).

| Method | Arguments | Returns |
|---|---|---|
| `login` | | `session`, `sso` or `password` |
| `events` | | `SopEvents(program, events: list[SopEvent])`; `event_id` is set only for an open round |
| `form` | `event_id: int` | `SopForm(questions: list[SopQuestion])`; `name`, `kind` (`choice`/`text`), `question`, `context`, `options` |
| `submit` | `event_id: int, answers: dict[str, str], *, allow_partial=False` | `SopSubmitResult(accepted, message, status_after)`; needs `allow_submit=True` |

Answers are keyed by `SopQuestion.name`; a choice answer may be an option value or its
label. Missing choice answers raise `ValueError` unless `allow_partial=True`. Never
invent ratings or comments: the survey is mandatory and counts in decisions about
teachers. MCP: `sop_list_events`, `sop_get_form`, and `sop_submit(event_id, answers,
allow_partial?)`.

### Service desk (`ServiceDesk`)

`ServiceDesk(lms=None, **lms_kwargs)` logs in to pmo.hse.ru (Jira Service Management Data Center 10.3) through
the same Keycloak session and uses Atlassian's `/rest/servicedeskapi`.

| Method | Arguments | Returns |
|---|---|---|
| `requests` | `status="ALL_REQUESTS"` (`OPEN_REQUESTS`, `CLOSED_REQUESTS`), `ownership="OWNED_REQUESTS"`, `search=None`, `limit=100` | `list[SdRequest(key, summary, status, created, url, fields)]` |
| `request` | `key: str` | `SdRequestDetail` with `comments: list[SdComment]` |
| `desks` | | `list[ServiceDeskInfo(id, name, key, url)]` |
| `request_types` | `service_desk_id, search=None` | `list[SdRequestType]` |
| `request_type_fields` | `service_desk_id, request_type_id` | `list[SdField(id, name, required, options, type, items, custom)]` |
| `transitions` | `key` | `list[SdTransition(id, name)]`: customer status changes, e.g. cancel |
| `approvals` | `key` | `list[SdApproval(id, name, decision, can_answer, approvers)]` |
| `create_request` | `service_desk_id, request_type_id, values, files=None, *, dry_run=False` | `SdWrite` |
| `comment` | `key, body, *, dry_run=False` | `SdWrite` |
| `attach` | `key, files, *, comment=None, dry_run=False` | `SdWrite` |
| `transition` | `key, transition (id or name), *, comment=None, dry_run=False` | `SdWrite` |
| `answer_approval` | `key, approval_id, decision ("approve" or "decline"), *, comment=None, dry_run=False` | `SdWrite` |
| `get` | `path, params=None` | raw JSON of a GET on pmo.hse.ru |

Writes check their input before sending: `create_request` reads the form and maps `values` (keyed by field id or
field name) to Jira's input formats: options by value or label, lists for multi-selects, `"parent / child"` for
cascading selects, `YYYY-MM-DD` dates, ISO date-times (Moscow time when naive), numbers, text. Unknown fields,
options that are not allowed and empty required fields raise `ValueError`. `transition` and `answer_approval`
check against `transitions` / `approvals` (`can_answer`). `SdWrite` holds `calls` (method, path, exact JSON body,
uploaded file names; temporary file ids are placeholders in a dry run), a readable `summary`, `warnings`, and for a
sent `create_request` the new `key` and `url`. Files (paths or `(name, bytes)`) are uploaded to
`servicedesk/{id}/attachTemporaryFile` first, then go into the form's `attachment` field or, if the form has none,
to `request/{key}/attachment` right after creation. Jira's refusal text comes back in `LmsError`. Apwide document
fields (`custom` starts with `com.apwide.document.file-field`) cannot be filled through the API: a warning says so.
Notification subscriptions (`request/{key}/notification`) are Cloud-only; this Jira answers 404, so there is no
method for them.

MCP tools: read-only `servicedesk_list_requests`, `servicedesk_get_request`, `servicedesk_list_desks`,
`servicedesk_list_request_types`, `servicedesk_get_request_type_fields`, `servicedesk_list_transitions`,
`servicedesk_list_approvals`; destructive, with `dry_run`: `servicedesk_create_request(service_desk_id,
request_type_id, values, file_paths?, files?)`, `servicedesk_add_comment(key, body)`,
`servicedesk_add_attachments(key, file_paths?, files?, comment?)`, `servicedesk_transition_request(key,
transition, comment?)`, `servicedesk_answer_approval(key, approval_id, decision, comment?)`. Requests are official
applications: never invent answers, show the dry run to the user and send only after they approve it.

### Personal cabinet (`Lk`)

`Lk(lms=None, *, token=None, token_file=True, **lms_kwargs)` gets a Keycloak access token (JWT, about 24 h,
client `elk`) through the same SSO session and sends it as `Authorization: Bearer` to `lk.hse.ru/api/*`. The
token is kept in `lk.json` next to `session.json` (mode 600) while valid; a 401 triggers one new SSO round.

| Method | Arguments | Returns |
|---|---|---|
| `login` | | `sso` or `password` |
| `profile` | | `LkProfile(name, email, roles, target_groups, programs)`; no phones, birth date or documents |
| `programs` | | `list[LkProgram(program, course, group, study_level, status, credits, gpa, rating, place)]` |
| `schedule` | `start: date \| None = None, days=7` (at most 62) | `list[LkLesson(day, begin, end, name, kind, room, building, lecturer, links)]` |
| `grants` | | `list[LkGrant(name, order, expires)]` |
| `notifications` | `unread_only=False, limit=20` | `LkNotifications(total, unread, items)` |
| `news` | `limit=15` | `list[LkNews(title, url, day)]` |
| `claims`, `tasks` | `limit=100` | `list[LkClaim(number, title, service, state, active, created, updated, system, url, extra)]` |
| `sections` | `include_dpo=False` | `list[LkSection(id, name, url, widgets)]` |
| `next_classes` | | `list[LkLesson]` of the nearest day with classes |
| `unread_count` | | `int` |
| `important_notifications` | | `list[LkNotification]`, the block on top of the main page |
| `announcements` | `unread_only=False, limit=20` | `LkAnnouncements(total, items: LkAnnouncement(id, title, summary, text, links, source, category, important, pinned, read, published))` |
| `news_item` | `url` (a `news` url without `://`) | `LkNewsItem(title, day, tags, text, links, picture)` |
| `contacts` | | `list[LkPerson]` |
| `staff` | `query=None, unit_id=None, limit=10, offset=0` | `LkPeople(total, items: LkPerson(id, name, email, phone_work, phone_internal, city, address, room, positions, in_contacts))` |
| `person` | `user_id=None, email=None` | `LkPerson` with `positions[].chief` |
| `units` / `unit_tree` / `search_units` | `parent_id=None` / `unit_id` / `query` | `list[LkUnit(id, name, code, sub_units, staff, parents, children)]` |
| `services` | `folder=None` (a folder's `folder` value) | `LkCatalog(folder, breadcrumbs, items: LkService(id, name, description, kind, url, folder, path, form_slug, form_type, external, favorite, custom))` |
| `search_services` | `query, limit=20` | `list[LkService]` |
| `my_services` / `popular_services` | — / `ranking="global"\|"personal", limit=16` | `list[LkService]` |
| `claim_form` | `service` (slug or `/student-service/<slug>?components=<type>`), `form_type=None, all_fields=False` | `LkClaimForm(slug, form_type, fields: LkFormField(name, title, component, required, options, file, hidden, prefilled, depends_on, for_type), total_fields, allowed, limit, note)` |
| `faq` / `search_faq` | `category=None` / `query` | `LkFaq(category, breadcrumbs, categories, items)` / `list[LkFaqItem]` |
| `mark_notification_read` | `notification_id, *, dry_run=False` | `LkWrite(action, target, sent, method, path, params, body, note)` |
| `mark_announcement_read` | `announcement_id, read=True, *, dry_run=False` | `LkWrite` |
| `add_contact` / `remove_contact` | `user_id, *, dry_run=False` | `LkWrite` |
| `add_favorite_service` / `remove_favorite_service` | `service_id, *, dry_run=False` | `LkWrite` |
| `send_feedback` | `text, *, topic="elk"\|"postgraduate", dry_run=False` | `LkWrite`; signed with the user's name and e-mail |
| `get` | `path, params=None` | raw JSON of `GET lk.hse.ru/api/<path>` (a path starting with `/` is from the site root) |

Request forms are read, never filed: one formily form (e.g. `student-service-first`) serves dozens of request
types (`components`), and browser scripts show, hide and fill its fields from HR/student data and upload files to
S3. `for_type` is a static hint (the field does not depend on the type, or its script names it); `prefilled` means
a script sets the value. Point the user to `note` (the browser link) to file it.

Never wrap `get-disease`/`set-disease`, `get-body-check-*`, `*psychologist*`, the sensitive fields of
`get-profile`, `get-action-history-*`, phone/e-mail/PEP/password/registration/SMS-code endpoints, `*gph*` and
`sign-gph-doc-*`, `impersonate`, `set-learners`, `/dpo/*`. `claims`/`tasks` always use the token's own e-mail.
`LkPerson` drops birth date, gender, mobile phone and personal e-mail.
MCP tools (read): `lk_get_profile`, `lk_get_schedule`, `lk_get_next_classes`, `lk_list_grants`,
`lk_list_notifications`, `lk_list_important_notifications`, `lk_list_announcements`, `lk_list_news`,
`lk_get_news_item`, `lk_list_claims`, `lk_list_tasks`, `lk_list_sections`, `lk_list_contacts`, `lk_search_staff`,
`lk_get_person`, `lk_list_units`, `lk_get_unit_tree`, `lk_list_services`, `lk_search_services`,
`lk_get_claim_form`, `lk_get_faq`, `lk_search_faq`. Writes (SUBMIT annotation, all with `dry_run`):
`lk_mark_notification_read`, `lk_mark_announcement_read`, `lk_add_contact`, `lk_remove_contact`,
`lk_add_favorite_service`, `lk_remove_favorite_service`, `lk_send_feedback`.

### Course selection (`Electives`)

`Electives(*, token=None, host=None, op_id=None, token_file=True, username=None, password=None,
use_keyring=True, allow_password=True, min_interval=0.7, timeout=30.0, transport=None)`. The session is the
site's `token` cookie (lives about an hour). Token order: a fresh login of this process, argument,
`HSE_LMS_ELECTIVES_TOKEN`, `<config dir>/electives.json` (re-read on every call). When the token is missing or
dead and the HSE password is stored (same sources as `Lms`), `call` logs in through ADFS (auth.hse.ru,
implicit flow) once and retries; `login()` does it explicitly and writes `electives.json`. A rejected password
is never retried in the process (`LoginError`); a second factor stops the login with `LoginError`.

| Method | Arguments | Returns |
|---|---|---|
| `user` | | `ElectivesUser(id, student_id, fio, email)` |
| `operations` | | `list[SelectionOp(id, name, campaign)]`, one per programme and year |
| `campaign` | `op_id=None` | `CampaignInfo(stage, wave, campaign, ed_year, ...)` |
| `courses` | `op_id=None` | `ElectiveCourses(courses: list[ElectiveCourse])`; `status` is the request status text, `None` = not requested |
| `study_plan` | `op_id=None` | `StudyPlan(sections: list[PlanSection])`, a tree by `parent_id`; `kind` is `section` or `course` (with `course_id`, `modules`, `type`) |
| `catalog` | `tab_id=3, op_id=None` | `ElectiveCatalog(courses: list[CatalogCourse])` from `disciplines2` + `disciplines2_q` (`places`); tabs 1 по выбору, 3 факультативы, 5 английский, 6 дополнительные (`CATALOG_TABS`) |
| `magolego` | `slot_id=None, op_id=None` | `ElectiveCatalog` from `getcourses_other_plans?v_course_id=<slot>` + quotas (`places`); the slot is the plan node with `pool=True`; wave 2 only |
| `minor_plan` / `minor` | `op_id=None` / `slot_id, op_id=None` | raw minor plan (`selectedminor_o`, `tree_minor`, `myplan2_m_q`) / `ElectiveCatalog` of a minor slot (tab 8); unverified live (no minor on the test account) |
| `request_history` | `op_id=None` | `list[dict]` as returned, each with `kind` = `course` or `group` |
| `schedule` | `proposal_id=None, op_id=None` | `list[CourseSchedule(groups: list[ScheduleGroup(id, name, type, quota, filled, waiting, mine, status, classes)])]`; `mine` = the student's group; quota/filled from `POST schedule/peo` |
| `login` | `password_prompt=None` | `ElectivesUser`; logs in via ADFS and saves the token |
| `apply` | `course_ids, tab_id=None, minor_slot=None, minor_parent=None, op_id=None, dry_run=False` | `ElectivesWrite`; one `POST /hse/disciplines {result:[{id, deselected:false}], tab_id}` per tab (searched 3, 1, 6, 5, 2, 4), `tab_id:7, parent_id:<slot id_sp>` for МагоЛего, `tab_id:8, parent_id` for a minor slot |
| `choose_schedule` | `course_id, group_ids=None, op_id=None, dry_run=False` | `ElectivesWrite`; one group per group type; previously held groups go with `deselected:true` |
| `withdraw` | `course_ids, op_id=None, dry_run=False` | `ElectivesWrite`; `{id, deselected:true, groups:[{group_id, deselected:true}]}` |

`op_id` may be omitted when the student has exactly one operation; with several, a
`ValueError` lists them. Writes check the current state first (`ValueError` before anything is sent: a live
request already exists, no free places, more than 10 in processing, one group per type, 30 s between
applications) and raise `LmsError` when the site refuses. Between selection waves the site
serves a stub page and calls raise `ServiceUnavailableError`.

MCP tools: `electives_whoami`, `electives_list_operations`, `electives_get_campaign`,
`electives_list_courses`, `electives_get_study_plan`, `electives_list_catalog`, `electives_list_magolego`,
`electives_get_minor`,
`electives_get_request_history`,
`electives_get_schedule`, and the destructive `electives_apply`, `electives_choose_schedule`, `electives_withdraw`
(all three take `dry_run`).

### Graduation theses catalog (`Vkr`)

`Vkr()` reads the public catalog www.hse.ru/edu/vkr/ (about 130 000 theses) through its JSON API
`https://www.hse.ru/n/vkr/api`. No account, no session, nothing written; 0.5 s between requests.

| Method | Args | Returns |
|---|---|---|
| `search` | `title, student, supervisor, faculty, program, year, level ('bachelor'/'master'), min_rating (7..10, "and above"), full_text, language, page` | `VkrPage` (`total`, `page`, `pages`, `works` without abstracts) |
| `work` | `work_id, lang=None` | `VkrWork` with `abstract`, `file_url`, `file_date` |
| `filters` | | `VkrFilters`: campuses with faculties (ids), programmes (`p…` values), years, grades; cached |
| `suggest` | `kind ('title'/'student'/'supervisor'), query` | `list[str]`, at most 100 |
| `download` | `work_id, dest_dir='.'` | `Path`; `LmsError` when the full text is not published |

`faculty` takes an id or a name, `program` a `p…` value or a name: exact title first, then a unique substring;
several matches raise `ValueError` listing them. An unknown id raises `LmsError`; an empty search returns
`total=0`. `Vkr(lang='en')` or `work(id, lang='en')` returns English titles and abstracts where they exist.

MCP tools: `vkr_search`, `vkr_get_work`, `vkr_list_filters`, `vkr_suggest`, `vkr_download_work` (saves into
`<download dir>/vkr`). Do not walk every result page; narrow the search instead.

### Public class timetable (`Ruz`)

`Ruz()` reads the HSE timetable (РУЗ) of any study group or teacher. ruz.hse.ru itself answers only inside the HSE
network (outside, every path redirects to www.hse.ru/eduland/schedule/), so the client uses the same data that
www.hse.ru shows on programme and staff pages: `https://www.hse.ru/n/api/timetable2`. No account, nothing written;
0.5 s between requests. For the user's own timetable prefer `Lk().schedule()` / `lk_get_schedule`.

| Method | Args | Returns |
|---|---|---|
| `programs` | `query, level=None ('bachelor'/'master'), limit=20` | `list[RuzProgram]`: title, level, campus, form, programme `url` |
| `program` | `url` (programme site or its `/timetable` page) | `RuzProgramTimetable`: `courses` with `groups` (`id`, `name`), `pairs` (class times), `modules` with dates |
| `teachers` | `query` (3+ letters), `limit=10` | `list[RuzTeacher]`: `person_id`, `name`, `url`, `positions` |
| `schedule` | `kind ('group'/'lecturer'/'person'), id, start=None, days=7` (1..366) | `list[RuzLesson]` sorted by day and time |
| `lecturer_ids` | `person_id` | lecturer ids of a staff member, read from `www.hse.ru/org/persons/<id>` |
| `lecturer_pages` | `lecturer_ids` | `{lecturer id: staff page url}` |
| `settings` | `unit` | raw timetable settings of an org unit (cached) |

`RuzLesson`: `id, day, begin, end` (campus local time), `pair, discipline, kind, auditorium, auditorium_id, building,
online, lecturers` (`id, name, rank, email`), `groups` (`id, name`), `stream, subgroup, links, note`.
`kind='person'` merges every lecturer id of that staff member. Periods over 180 days are fetched in pieces (the API
limit). An unknown id returns `[]`, the same as a period without classes: the API does not tell them apart. Student,
room and e-mail timetables are not public. A group's timetable lists every flow tied to it (for example all English
groups). Programme and staff pages must be on `*.hse.ru` (`UnsafeRedirectError` otherwise).

MCP tools: `ruz_search_programs`, `ruz_get_program`, `ruz_search_teachers`, `ruz_get_schedule`, all read-only.

## Rules that hold or break the code

1. One account per `Lms` and per MCP server process. Do not build a shared service that
   collects other people's HSE passwords.
2. The password is tried once per process. After a `LoginError` from a rejected password
   the client refuses to try again (Keycloak locks accounts). Fix the credentials and start
   a new process; do not loop on `login()`.
3. `module(cmid)` without `type` works only for modules this client already saw in
   `course()`. From a fresh client pass `type`, which `course()` and `deadlines()` give.
4. Writes are opt-in: `Lms(allow_write=True)`. `submit_assignment` refuses an assignment
   that already has submitted files unless `replace=True`, which removes the old files and
   submits the new ones in one save. It raises if a file does not come back with the same
   SHA-256 or an old file is left. Confirm with the user before calling it, and get an
   explicit yes before `replace=True`.
5. If `submission.needs_final_submit` is `True` after submitting, the assignment wants a
   separate "Submit for grading" press; the library does not do it.
6. `rows`, `dates` and titles are the LMS's own text, in Russian or English depending on
   the course. Use the boolean fields (`submitted`, `graded`, `can_edit`) for logic.
7. `download` and `read_file` accept only `https://edu.hse.ru` URLs; any redirect to
   another host, `http` or another port raises `UnsafeRedirectError`.
8. Do not lower `min_interval` to scrape faster; the LMS is shared infrastructure.

## Common mistakes

```python
# WRONG: the module type is not optional on a fresh client
Lms().module(67890)          # ValueError: module type unknown

# RIGHT: take the type from deadlines() or course()
lms = Lms()
d = lms.deadlines()[0]
lms.module(d.cmid, d.type)
```

```python
# WRONG: submitting with a read-only client
Lms().submit_assignment(cmid, ["report.pdf"])        # WriteNotAllowedError

# RIGHT
with Lms(allow_write=True) as lms:
    result = lms.submit_assignment(cmid, ["report.pdf"])
    assert result.verified == ["report.pdf"]
```

```python
# WRONG: parsing status text
if detail.submission.rows["Submission status"] == "Submitted for grading": ...

# RIGHT
if detail.submission and detail.submission.submitted: ...
```

## Errors

All inherit from `hse_lms.LmsError`.

| Exception | Meaning | What to do |
|---|---|---|
| `SessionExpiredError` | session dead and no way to log in (no credentials, or `allow_password=False`) | pass a fresh cookie or credentials |
| `LoginError` | password rejected, second factor or captcha, unknown login page | stop and tell the user; do not retry |
| `UnsafeRedirectError` | a URL or redirect left the hosts allowed for that client (edu.hse.ru / saml.hse.ru for `Lms`) | do not follow it; report |
| `MethodNotAvailableError` | the AJAX method is not exposed to browser sessions | use another method or an HTML page |
| `WriteNotAllowedError` | write called on a read-only client | create the client with `allow_write=True` |
| `SubmissionError` | Moodle refused the upload or form, or verification failed | show the message to the user |
| `ServiceUnavailableError` | courseselect.hse.ru served a web page instead of JSON (closed between waves) | tell the user; retry when the wave opens |

`ValueError` is raised for bad arguments: unknown module type, a page with several
files, no files to submit.

## Documentation map

| Page | Read it when |
|---|---|
| [Quick start](guide/quickstart.md) | first install, login, CLI and MCP connection |
| [Client setup](guide/clients.md) | MCP config for Claude Code, Claude Desktop, Codex, OpenCode, oh-my-pi, Cursor, VS Code, Zed, Gemini CLI |
| [Configuration](guide/configuration.md) | credentials order, environment variables, files on disk |
| [Service desk](guide/servicedesk.md) | requests on pmo.hse.ru: CLI, SDK, MCP tools |
| [Personal cabinet](guide/lk.md) | lk.hse.ru: timetable, notifications, requests, services and request forms, staff, FAQ, small writes |
| [Teaching evaluation](guide/sop.md) | СОП on lms.hse.ru: login chain, CLI, SDK, MCP tools |
| [Course selection](guide/electives.md) | reading courseselect.hse.ru: token, CLI, SDK, MCP tools |
| [Theses catalog](guide/vkr.md) | public catalog of graduation theses www.hse.ru/edu/vkr: CLI, SDK, MCP tools |
| [Public timetable](guide/ruz.md) | timetable of any group or teacher (РУЗ data on www.hse.ru): CLI, SDK, MCP tools |
| [Advanced](guide/advanced.md) | running the MCP server on your own host, submissions, the login chain |
| [API reference](reference/index.md) | an exact signature or docstring — HTML only |
| [Changelog](changelog.md) | what changed between versions |
