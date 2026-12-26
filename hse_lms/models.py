"""Return types. Plain pydantic models, so they serialize to JSON for the MCP server and the CLI."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class SessionInfo(BaseModel):
    userid: int | None
    login_path: str = Field(description="session | sso | password: how the client got a live session")


class Course(BaseModel):
    id: int
    fullname: str
    shortname: str = ""
    category: str | None = None
    progress: float | None = None
    start: datetime | None = None
    end: datetime | None = None
    favourite: bool = False
    hidden: bool = False
    url: str


class Module(BaseModel):
    cmid: int
    name: str
    type: str = Field(description="Moodle module name: assign, quiz, resource, folder, page, url, forum, label, ...")
    url: str | None = None
    visible: bool = True
    restricted: bool = False
    text: str | None = Field(default=None, description="Label text, only with include_text=True")


class Section(BaseModel):
    id: int
    number: int
    title: str
    visible: bool = True
    restricted: bool = False
    summary: str | None = None
    modules: list[Module] = []


class CourseContents(BaseModel):
    course_id: int
    sections: list[Section]


class Deadline(BaseModel):
    name: str
    course_id: int
    course: str
    type: str | None = Field(default=None, description="assign, quiz, ...")
    cmid: int | None = None
    due: datetime
    overdue: bool = False
    actionable: bool = Field(default=False, description="Moodle offers an action now (submit, attempt)")
    action: str | None = None
    url: str | None = None


class FileRef(BaseModel):
    name: str
    url: str


class SubmissionStatus(BaseModel):
    submitted: bool = False
    graded: bool = False
    rows: dict[str, str] = Field(default_factory=dict, description="Status table as shown in the LMS")
    files: list[FileRef] = Field(default_factory=list, description="Files in your submission")
    feedback: str | None = None
    can_edit: bool = False
    needs_final_submit: bool = Field(default=False, description="Saved as draft, 'Submit assignment' still pending")


class ModuleDetail(BaseModel):
    cmid: int
    type: str
    title: str = ""
    dates: list[str] = Field(default_factory=list)
    description: str = ""
    files: list[FileRef] = Field(default_factory=list, description="Attachments of the activity itself")
    text: str | None = Field(default=None, description="Body of a page module")
    target_url: str | None = Field(default=None, description="Where a url module points")
    submission: SubmissionStatus | None = None
    quiz_info: str | None = None


class GradeItem(BaseModel):
    name: str
    type: str | None = Field(default=None, description="Assignment, Quiz, Aggregation, Manual item, ...")
    level: int | None = None
    cmid: int | None = None
    weight: str | None = None
    grade: str | None = None
    range: str | None = None
    percentage: str | None = None
    feedback: str | None = None
    contribution: str | None = None


class QuizAttempt(BaseModel):
    """One attempt from the quiz page."""

    number: int | None = Field(default=None, description="1 for the first attempt")
    attempt_id: int | None = Field(default=None, description="Set only when the attempt is open for review")
    can_review: bool = False
    summary: dict[str, str] = Field(
        default_factory=dict, description="Status, start, end, marks, grade: as shown in the LMS, language varies"
    )
    note: str | None = Field(default=None, description="What the LMS says when the review is closed")


class QuizOption(BaseModel):
    text: str
    selected: bool = False
    correct: bool | None = Field(
        default=None, description="As marked by the LMS, usually only on chosen options; None when not marked"
    )


class QuizBlank(BaseModel):
    """A typed answer or a drop-down: short answer, numerical, matching, fill in the gaps."""

    label: str = Field(default="", description="The item to match, or [n] as placed in the question text")
    value: str = Field(default="", description="What the user answered, empty if nothing")
    correct: bool | None = None


class QuizQuestion(BaseModel):
    number: str = Field(default="", description="As shown; empty for a description without a question")
    type: str = Field(default="", description="Moodle question type: multichoice, truefalse, essay, match, ...")
    state: str = Field(default="", description="correct | partiallycorrect | incorrect | notanswered | complete | ...")
    mark: str | None = Field(default=None, description="Mark as shown in the LMS")
    text: str = ""
    images: list[FileRef] = Field(default_factory=list, description="Pictures of the question and its options")
    options: list[QuizOption] = Field(default_factory=list)
    blanks: list[QuizBlank] = Field(default_factory=list)
    response: str | None = Field(default=None, description="The user's essay text")
    files: list[FileRef] = Field(default_factory=list, description="Files the user attached to an essay")
    feedback: str | None = None
    right_answer: str | None = Field(default=None, description="Only if the teacher shows it")
    comment: str | None = Field(default=None, description="The teacher's comment")


class QuizReview(BaseModel):
    """A finished attempt: questions, the user's answers and what the teacher chose to show about them."""

    cmid: int
    attempt_id: int
    title: str = ""
    summary: dict[str, str] = Field(default_factory=dict)
    feedback: str | None = Field(default=None, description="Overall feedback of the quiz")
    questions: list[QuizQuestion] = Field(default_factory=list)


class QuizInfo(BaseModel):
    """The quiz page: when and how the quiz can be taken."""

    cmid: int
    title: str = ""
    dates: list[str] = Field(default_factory=list)
    description: str = ""
    rules: str | None = Field(default=None, description="Attempts allowed, time limit, grading: as shown in the LMS")
    can_attempt: bool = Field(default=False, description="The LMS offers to start or continue an attempt now")
    attempts: list[QuizAttempt] = Field(default_factory=list)


class QuizSlot(BaseModel):
    slot: int
    number: str = ""
    state: str = Field(default="", description="answersaved | notyetanswered | invalidanswer (incomplete) | ...")
    state_text: str = ""
    flagged: bool = False


class QuizAttemptStatus(BaseModel):
    """Progress of an attempt that is not finished yet; no question texts."""

    cmid: int
    attempt_id: int
    seconds_left: int | None = Field(default=None, description="None when the quiz has no time limit")
    answered: int = 0
    total: int = 0
    slots: list[QuizSlot] = Field(default_factory=list)


class QuizChoice(BaseModel):
    value: str = Field(description="What to pass as the answer")
    text: str = ""
    selected: bool = False


class QuizField(BaseModel):
    """A gap or an item to match."""

    key: str = Field(description="Key of the answer, e.g. sub0")
    label: str = Field(default="", description="The item to match, or [key] as placed in the question text")
    value: str = ""
    choices: list[QuizChoice] = Field(default_factory=list, description="Empty for a text field")


class QuizTask(BaseModel):
    """A question of an attempt in progress."""

    slot: int
    number: str = ""
    type: str = ""
    state: str = ""
    mark: str | None = None
    flagged: bool = False
    text: str = ""
    images: list[FileRef] = Field(default_factory=list)
    multiple: bool = Field(default=False, description="Several options may be chosen")
    options: list[QuizChoice] = Field(default_factory=list)
    fields: list[QuizField] = Field(default_factory=list)
    ordered: bool = Field(default=False, description="Options are items to put in order; listed in the current order")
    response: str | None = Field(default=None, description="Essay text saved so far")
    accepts_files: bool = Field(default=False, description="An essay that takes attachments")
    files: list[str] = Field(default_factory=list, description="Names of the files attached so far")
    supported: bool = Field(default=True, description="False: this type can only be answered in the browser")


class QuizAttemptPage(BaseModel):
    cmid: int
    attempt_id: int
    page: int = Field(description="From 0")
    pages: int
    sequential: bool = Field(default=False, description="Pages open one by one with no way back")
    seconds_left: int | None = None
    questions: list[QuizTask] = Field(default_factory=list)


class QuizStartResult(BaseModel):
    sent: bool = Field(description="False: nothing was started, confirm was not given")
    info: QuizInfo
    attempt_id: int | None = None


class QuizAnswerResult(BaseModel):
    slot: int
    sent: bool
    fields: dict[str, str] = Field(description="Form fields of the question that were (or would be) sent")
    question: QuizTask = Field(description="After saving; before it for a dry run")


class QuizFinishResult(BaseModel):
    sent: bool = Field(description="False: the attempt is still open, confirm was not given")
    status: QuizAttemptStatus = Field(description="Just before finishing")


class Post(BaseModel):
    author: str | None = None
    time: str | None = None
    text: str = ""
    files: list[FileRef] = Field(default_factory=list)


class Discussion(BaseModel):
    id: int
    title: str
    posts: list[Post] = Field(default_factory=list)


class SubmitResult(BaseModel):
    cmid: int
    uploaded: list[str]
    verified: list[str] = Field(description="Files downloaded back from the LMS with a matching SHA-256")
    status: SubmissionStatus


# ------------------------------------------------- teaching evaluation (СОП, lms.hse.ru/rt)


class SopEvent(BaseModel):
    """One round of the student evaluation of teaching (СОП), usually one per module."""

    number: int | None = None
    period: str
    starts: datetime | None = None
    ends: datetime | None = None
    status: str = Field(description="As shown, e.g. 'Анкета заполнена' or 'СОП завершен, анкета заполнена'")
    event_id: int | None = Field(default=None, description="Set when the questionnaire can be filled now")
    url: str | None = None


class SopEvents(BaseModel):
    program: str | None = Field(default=None, description="Study programme the account belongs to")
    events: list[SopEvent] = Field(default_factory=list)


class SopOption(BaseModel):
    value: str
    label: str


class SopQuestion(BaseModel):
    name: str = Field(description="Form field name; answers are keyed by it")
    kind: Literal["choice", "text"]
    question: str = ""
    context: list[str] = Field(default_factory=list, description="Headings above the question: course, teacher")
    options: list[SopOption] = Field(default_factory=list, description="Choice values with their labels")
    required: bool = False


class SopForm(BaseModel):
    event_id: int
    title: str = ""
    notes: list[str] = Field(default_factory=list, description="Rules shown above the form (time limit, one tab)")
    questions: list[SopQuestion] = Field(default_factory=list)


class SopSubmitResult(BaseModel):
    event_id: int
    accepted: bool = Field(description="The site answered with its thank-you page")
    message: str = ""
    status_after: str | None = Field(default=None, description="Status of this round in the list after submitting")


# ------------------------------------------------------- service desk (pmo.hse.ru, Jira Service Management)


class SdRequest(BaseModel):
    """One of the user's requests (обращения) in the HSE service desk."""

    key: str = Field(description="Issue key, e.g. ITSUPP-123")
    summary: str = ""
    status: str | None = None
    status_date: datetime | None = None
    created: datetime | None = None
    service_desk_id: str | None = None
    request_type_id: str | None = None
    request_type: str | None = Field(default=None, description="Name of the request type, e.g. a certificate")
    url: str | None = None
    fields: dict[str, str] = Field(default_factory=dict, description="Filled form fields by label")


class SdComment(BaseModel):
    author: str | None = None
    created: datetime | None = None
    public: bool = True
    body: str = ""


class SdRequestDetail(SdRequest):
    comments: list[SdComment] = Field(default_factory=list)


class ServiceDeskInfo(BaseModel):
    id: str = Field(description="Service desk id, also the portal id in /servicedesk/customer/portal/<id>")
    name: str
    key: str | None = None
    url: str | None = None


class SdRequestType(BaseModel):
    id: str
    name: str
    description: str = ""
    help_text: str = ""
    service_desk_id: str | None = None
    group_ids: list[str] = Field(default_factory=list)


class SdFieldOption(BaseModel):
    value: str
    label: str
    children: list[SdFieldOption] = Field(default_factory=list, description="Cascading selects: second-level options")


class SdField(BaseModel):
    id: str
    name: str
    description: str = ""
    required: bool = False
    options: list[SdFieldOption] = Field(default_factory=list)
    type: str | None = Field(default=None, description="Jira schema type: string, option, array, ...")
    items: str | None = Field(default=None, description="For arrays: type of the items (option, string, attachment)")
    custom: str | None = Field(default=None, description="Jira custom field type, e.g. ...customfieldtypes:select")


class SdTransition(BaseModel):
    """A status change the customer may make on their own request, e.g. cancel it."""

    id: str
    name: str


class SdApprover(BaseModel):
    name: str | None = None
    decision: str | None = Field(default=None, description="approved | declined | pending")


class SdApproval(BaseModel):
    """An approval step of a request; ``can_answer`` means the user is one of its approvers."""

    id: str
    name: str = ""
    decision: str | None = Field(default=None, description="Final decision: approved | declined | pending")
    can_answer: bool = False
    approvers: list[SdApprover] = Field(default_factory=list)
    created: datetime | None = None
    completed: datetime | None = None


class SdCall(BaseModel):
    """One HTTP call of a service desk write."""

    method: str
    path: str
    json_body: Any = Field(default=None, description="JSON body; in a dry run temporary file ids are placeholders")
    files: list[str] = Field(default_factory=list, description="Names of files sent as multipart (uploads)")


class SdWrite(BaseModel):
    """What a service desk write sent (or, with ``dry_run``, would send) to pmo.hse.ru."""

    action: Literal["create", "comment", "attach", "transition", "approval"]
    target: str = Field(description="Request key, or 'service desk id/request type id' for create")
    sent: bool = Field(description="False for a dry run: nothing was sent")
    calls: list[SdCall] = Field(description="HTTP calls in order")
    summary: list[str] = Field(default_factory=list, description="What will be sent, readable: field: value")
    warnings: list[str] = Field(default_factory=list)
    key: str | None = Field(default=None, description="Key of the request, for create after sending")
    url: str | None = None
    note: str | None = Field(default=None, description="What happens next")


# ---------------------------------------------------------------- personal cabinet (lk.hse.ru, "SmartPoint")


class LkProgram(BaseModel):
    """One study programme of the user (current and past)."""

    program: str = ""
    course: int | None = Field(default=None, description="Year of study")
    group: str | None = None
    faculty: str | None = None
    study_form: str | None = None
    study_level: str | None = Field(default=None, description="Бакалавриат, Магистратура, ...")
    status: str | None = Field(default=None, description="Активен, Выпуск, ...")
    credits: str | None = None
    gpa: str | None = None
    rating: str | None = None
    percentile: str | None = None
    place: str | None = Field(default=None, description="Place in the programme rating, e.g. 12 / 80")
    campus: str | None = None


class LkProfile(BaseModel):
    """Who is logged in. Only harmless fields: no phones, birth date, documents or health data."""

    name: str = ""
    email: str | None = None
    roles: list[str] = Field(default_factory=list)
    target_groups: list[str] = Field(default_factory=list)
    programs: list[LkProgram] = Field(default_factory=list)


class LkLesson(BaseModel):
    day: date
    begin: str = Field(description="HH:MM, Moscow time")
    end: str
    name: str
    kind: str | None = Field(default=None, description="Лекция, Семинар, ...")
    room: str | None = None
    building: str | None = None
    lecturer: str | None = None
    stream: str | None = Field(default=None, description="Timetable the lesson comes from, e.g. СПИ 1 курс")
    links: list[str] = Field(default_factory=list, description="Online class links, 'description: url'")


class LkGrant(BaseModel):
    name: str
    order: str | None = Field(default=None, description="The order that granted it")
    expires: date | None = None


class LkNotification(BaseModel):
    id: int
    title: str = ""
    text: str = Field(default="", description="Plain text")
    links: list[str] = Field(default_factory=list)
    important: bool = False
    read: bool = False
    day: date | None = None


class LkNotifications(BaseModel):
    total: int = Field(description="All notifications matching the filter")
    unread: int | None = None
    items: list[LkNotification] = Field(default_factory=list)


class LkNews(BaseModel):
    title: str
    url: str | None = None
    day: date | None = None


class LkClaim(BaseModel):
    """A request (заявка) from the unified list: pmo.hse.ru, bpm.hse.ru and Camunda in one place."""

    number: str
    title: str = ""
    service: str | None = None
    state: str | None = None
    active: bool | None = None
    created: datetime | None = None
    updated: datetime | None = None
    executor: str | None = None
    system: str | None = Field(default=None, description="Host the request lives on, e.g. pmo.hse.ru, bpm.hse.ru")
    url: str | None = None
    extra: dict[str, str] = Field(default_factory=dict, description="Other non-empty fields as text")


class LkSection(BaseModel):
    """A page of the personal cabinet the account can open."""

    id: int
    name: str
    url: str | None = None
    signature: str | None = None
    in_menu: bool = False
    widgets: list[str] = Field(default_factory=list)


class LkAnnouncement(BaseModel):
    """An announcement (объявление) addressed to the user's audience."""

    id: int
    title: str = ""
    summary: str = ""
    text: str = Field(default="", description="Plain text")
    links: list[str] = Field(default_factory=list, description="Links in the text and buttons, 'label: url'")
    source: str | None = Field(default=None, description="Who published it")
    category: str | None = None
    important: bool = False
    pinned: bool = Field(default=False, description="Pinned announcements cannot be marked as read")
    read: bool = False
    published: datetime | None = None


class LkAnnouncements(BaseModel):
    total: int = Field(description="All announcements the site reports")
    items: list[LkAnnouncement] = Field(default_factory=list)


class LkNewsItem(BaseModel):
    """A news item published inside the cabinet (not on www.hse.ru)."""

    title: str = ""
    day: date | None = None
    tags: list[str] = Field(default_factory=list)
    text: str = Field(default="", description="Plain text")
    links: list[str] = Field(default_factory=list)
    picture: str | None = None


class LkPosition(BaseModel):
    unit: str | None = None
    unit_id: int | None = None
    position: str | None = None
    main: bool | None = None
    acting: bool = Field(default=False, description="Temporarily performs the duties (исполнение обязанностей)")
    chief: str | None = Field(default=None, description="Head of the unit, when the site says")


class LkPerson(BaseModel):
    """A university employee from the directory. Work contacts only: no birth date, mobile or personal e-mail."""

    id: int | None = Field(default=None, description="user_id for lk_get_person and contacts")
    name: str = ""
    email: str | None = None
    phone_work: str | None = None
    phone_internal: str | None = None
    city: str | None = None
    address: str | None = None
    room: str | None = None
    positions: list[LkPosition] = Field(default_factory=list)
    in_contacts: bool | None = Field(default=None, description="The person is in the user's contacts")


class LkPeople(BaseModel):
    total: int = Field(description="All matches; page with offset")
    items: list[LkPerson] = Field(default_factory=list)


class LkUnit(BaseModel):
    """A unit (подразделение) of the university."""

    id: int
    name: str = ""
    code: str | None = None
    sub_units: int | None = Field(default=None, description="How many units are directly inside")
    staff: int | None = Field(default=None, description="How many employees")
    parents: list[str] = Field(default_factory=list, description="Names of the units above it, top first")
    children: list[LkUnit] = Field(default_factory=list, description="Units inside, when the call returns them")


class LkService(BaseModel):
    """An entry of the service catalog: a folder or a service (form, link, mail)."""

    id: int | None = None
    name: str = ""
    description: str | None = None
    kind: str | None = Field(default=None, description="folder or service")
    url: str | None = Field(default=None, description="What the site opens; relative paths are on lk.hse.ru")
    folder: str | None = Field(default=None, description="For a folder: the value to pass to lk_list_services")
    path: str | None = Field(default=None, description="Folders the entry is in")
    form_slug: str | None = Field(default=None, description="A request form of the cabinet: pass to lk_get_claim_form")
    form_type: str | None = Field(default=None, description="Request type inside the form ('components')")
    external: bool = Field(default=False, description="Opens another site (pmo.hse.ru, a mailto link, ...)")
    favorite: bool | None = Field(default=None, description="In the user's favourite services")
    custom: bool = Field(default=False, description="A link the user added to the services widget")


class LkCatalog(BaseModel):
    folder: str | None = Field(default=None, description="None for the top of the catalog")
    breadcrumbs: list[str] = Field(default_factory=list)
    items: list[LkService] = Field(default_factory=list)


class LkFormOption(BaseModel):
    value: str
    label: str


class LkFormField(BaseModel):
    """A field of a request form. The site shows, hides and fills fields with scripts that are not run here."""

    name: str
    title: str = ""
    title_en: str | None = None
    component: str | None = Field(default=None, description="Input, Select, DatePicker, UploadElkS3 (files), ...")
    type: str | None = None
    required: bool = False
    description: str | None = None
    options: list[LkFormOption] = Field(default_factory=list)
    file: bool = Field(default=False, description="An attachment")
    hidden: bool = Field(default=False, description="Never shown to the user")
    prefilled: bool = Field(default=False, description="The site fills it from the user's data")
    depends_on: list[str] = Field(default_factory=list, description="Fields whose values change this one")
    for_type: bool | None = Field(
        default=None, description="Part of the requested form_type: does not depend on it, or its logic names it"
    )


class LkClaimForm(BaseModel):
    """A request form (заявка) of the cabinet with its fields. Reading it sends nothing."""

    slug: str
    form_type: str | None = None
    fields: list[LkFormField] = Field(default_factory=list)
    total_fields: int = Field(description="Fields in the whole form, before filtering by form_type")
    allowed: bool | None = Field(
        default=None, description="False: the site refuses a new request of this type now (limit reached, closed)"
    )
    limit: str | None = Field(default=None, description="What the site says about the limit of such requests")
    note: str | None = None


class LkFaqItem(BaseModel):
    id: int | None = None
    question: str = ""
    answer: str = Field(default="", description="Plain text")
    links: list[str] = Field(default_factory=list)
    category: str | None = None
    tags: list[str] = Field(default_factory=list)


class LkFaqCategory(BaseModel):
    url: str = Field(description="Pass to lk_get_faq; an https link opens another site")
    title: str = ""
    description: str | None = None


class LkFaq(BaseModel):
    category: str | None = None
    breadcrumbs: list[str] = Field(default_factory=list)
    categories: list[LkFaqCategory] = Field(default_factory=list)
    items: list[LkFaqItem] = Field(default_factory=list)


class LkWrite(BaseModel):
    """What a write call sent (or, with ``dry_run``, would send) to lk.hse.ru."""

    action: str
    target: str = Field(description="What the call is about, in words")
    sent: bool = Field(description="False for a dry run: nothing was sent")
    method: str
    path: str = Field(description="Under https://lk.hse.ru/api/")
    params: dict[str, Any] = Field(default_factory=dict)
    body: dict[str, Any] = Field(default_factory=dict)
    note: str | None = None


# ---------------------------------------------------------------- electives (courseselect.hse.ru)


class ElectivesUser(BaseModel):
    id: int | None = None
    student_id: str | None = Field(default=None, description="employee_id: the uuid the API calls v_id")
    fio: str | None = None
    email: str | None = None
    campus: int | None = None
    role: int | None = None


class SelectionOp(BaseModel):
    """One "selection operation": a programme and year the student picks courses for."""

    id: str
    name: str
    campaign: int | None = Field(default=None, description="'campany' in the API")
    vschb: bool | None = None
    wave2_alt: bool | None = None


class CampaignInfo(BaseModel):
    op_id: str
    stage: int | None = None
    wave: int | None = None
    campaign: int | None = Field(default=None, description="'campany' in the API")
    ed_year: int | None = None
    tr_level: int | None = None
    exch: int | None = None
    wave2_alt: bool | None = None


class ElectiveGroup(BaseModel):
    id: str
    name: str | None = None
    type: str | None = Field(default=None, description="'Группа' (seminar group) or 'Поток студентов' (lectures)")
    status: str | None = Field(default=None, description="Schedule status of this study group, if any")


class ElectiveCourse(BaseModel):
    id: str = Field(description="Proposal id; pass it to the schedule call")
    name: str | None = None
    credits: float | None = None
    status: str | None = Field(default=None, description="enroll_status_name, e.g. 'Включена в ИУП'")
    status_id: int | None = None
    wave: int | None = None
    mandatory: bool | None = None
    tab: str | None = None
    faculty: str | None = None
    department: str | None = None
    lang: str | None = None
    modules: str | None = None
    groups: list[ElectiveGroup] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict, description="Other fields exactly as the API returned them")


class ElectiveCourses(BaseModel):
    op_id: str
    stage: int | None = None
    wave: int | None = None
    credits_required: Any = None
    current_learn_period: Any = None
    courses: list[ElectiveCourse] = Field(default_factory=list)


class CatalogCourse(BaseModel):
    """A course on offer in one tab of the catalog, e.g. a факультатив from another faculty or campus."""

    id: str = Field(description="Proposal id; pass it to the schedule call")
    name: str | None = None
    credits: float | None = None
    tab_id: int | None = None
    tab: str | None = None
    campus: str | None = None
    faculty: str | None = None
    department: str | None = None
    lang: str | None = None
    format: str | None = Field(default=None, description="e.g. 'онлайн', 'очно'")
    ed_form: str | None = None
    modules: list[int] = Field(default_factory=list, description="Modules (1-4) the course runs in")
    paid: bool = Field(default=False, description="The course costs money ('paid' or 'ispaid' in the API)")
    min_grade: float | None = Field(default=None, description="Minimum grade required to apply, 0 = none")
    max_count: int | None = Field(default=None, description="How many students it takes")
    places: int | None = Field(default=None, description="Free places left (quotas), when known")
    audience: str | None = Field(default=None, description="'aud_scope', e.g. 'для всех'")
    status: str | None = Field(default=None, description="The student's request status, if any")
    url: str | None = Field(default=None, description="The course programme page")
    extra: dict[str, Any] = Field(default_factory=dict, description="Other fields exactly as the API returned them")


class ElectiveCatalog(BaseModel):
    op_id: str
    tab_id: int | None = Field(
        default=None, description="Catalog tab (1 по выбору, 3 факультативы, 5 английский, 6 дополнительные, 8 minor)"
    )
    slot_id: str | None = Field(default=None, description="МагоЛего or minor: the slot the courses are offered for")
    stage: int | None = None
    wave: int | None = None
    credits_required: Any = None
    student_grade: Any = None
    total: int | None = Field(default=None, description="Matching courses before a limit was applied")
    courses: list[CatalogCourse] = Field(default_factory=list)


class ElectivesWrite(BaseModel):
    """What a write call sent (or, with ``dry_run``, would send) to courseselect.hse.ru."""

    action: Literal["apply", "schedule", "withdraw"]
    courses: list[str] = Field(description="Names (or ids) of the courses the call is about")
    sent: bool = Field(description="False for a dry run: nothing was sent")
    requests: list[dict[str, Any]] = Field(description="Bodies of POST /hse/disciplines, one per request")
    note: str | None = Field(default=None, description="What happens next on the site")


class PlanSection(BaseModel):
    """A node of the curriculum tree: a section, or a course inside one (``kind``)."""

    id: int | str
    parent_id: int | str | None = None
    kind: Literal["section", "course"] = "section"
    name: str | None = None
    level: int | None = None
    credits: float | None = None
    capacity_from: Any = None
    capacity_to: Any = None
    course_id: str | None = Field(default=None, description="Courses: proposal id, as in `courses` and `schedule`")
    type: str | None = Field(default=None, description="Courses: e.g. 'Обязательный предмет'")
    subject_class: str | None = None
    modules: list[int] = Field(default_factory=list, description="Courses: modules (1-4) the course runs in")
    lang: str | None = None
    url: str | None = Field(default=None, description="Courses: the course programme page")
    pool: bool = Field(
        default=False, description="A slot filled from the whole university's courses (МагоЛего): see `magolego`"
    )
    places: int | None = Field(default=None, description="Free places left (courses only), when known")


class StudyPlan(BaseModel):
    op_id: str
    stage: int | None = None
    wave: int | None = None
    base: Any = None
    sections: list[PlanSection] = Field(default_factory=list)


class ScheduleClass(BaseModel):
    day: date | None = None
    begin: str | None = None
    end: str | None = None
    kind: str | None = Field(default=None, description="e.g. 'Лекция', 'Семинар'")
    room: str | None = None
    building: str | None = None
    lecturer: str | None = None
    format: str | None = Field(default=None, description="e.g. 'Аудиторное', 'Онлайн'")


class ScheduleGroup(BaseModel):
    """One study group (seminar group or lecture stream) of a course, with its classes."""

    id: str
    name: str | None = None
    type: str | None = Field(default=None, description="'Группа' or 'Поток студентов'")
    quota: int | None = Field(default=None, description="Free places as the site shows them")
    filled: int | None = Field(default=None, description="Students already in the group (schedule/peo)")
    waiting: int | None = None
    mine: bool = Field(default=False, description="The student is in this group (or has asked for it)")
    status: str | None = Field(default=None, description="The student's status in this group, if any")
    classes: list[ScheduleClass] = Field(default_factory=list)


class CourseSchedule(BaseModel):
    course_id: str
    name: str | None = None
    status: str | None = None
    groups: list[ScheduleGroup] = Field(default_factory=list)


class VkrPerson(BaseModel):
    name: str
    url: str | None = Field(default=None, description="Staff page on hse.ru, when the person has one")


class VkrWork(BaseModel):
    """A graduation thesis (VKR) from the public catalog www.hse.ru/edu/vkr/."""

    id: int
    title: str
    student: str | None = None
    supervisors: list[VkrPerson] = Field(default_factory=list)
    year: int | None = None
    level: str | None = Field(default=None, description="'Бакалавриат' or 'Магистратура'")
    rating: int | None = Field(default=None, description="Grade on the 10-point scale, if published")
    faculty: str | None = None
    faculty_url: str | None = None
    program: str | None = None
    program_url: str | None = None
    has_en_version: bool = Field(default=False, description="Title and abstract exist in English (lang='en')")
    abstract: str | None = Field(default=None, description="Only in vkr.work(id), not in search results")
    file_url: str | None = Field(default=None, description="Full text, when the author allowed it; vkr.work only")
    file_date: datetime | None = None
    url: str


class VkrPage(BaseModel):
    total: int = Field(description="Works matching the query")
    page: int
    pages: int
    works: list[VkrWork] = Field(default_factory=list)


class VkrOption(BaseModel):
    value: str = Field(description="What to pass to search (faculty id, program value)")
    title: str


class VkrCampus(BaseModel):
    id: str
    title: str
    faculties: list[VkrOption] = Field(default_factory=list)


class VkrFilters(BaseModel):
    campuses: list[VkrCampus] = Field(default_factory=list)
    programs: list[VkrOption] = Field(default_factory=list)
    years: list[int] = Field(default_factory=list)
    ratings: list[VkrOption] = Field(default_factory=list)


# ---------------------------------------------------------------- public timetable (RUZ)


class RuzProgram(BaseModel):
    """An HSE degree programme from the www.hse.ru catalog."""

    id: int
    title: str
    level: str | None = Field(default=None, description="'ba' (bachelor) or 'ma' (master)")
    campus: str | None = None
    form: str | None = Field(default=None, description="Очная, Заочная, ...")
    url: str = Field(description="Programme site; pass it to ruz.program() for its groups")


class RuzRef(BaseModel):
    id: int = Field(description="Timetable id (oid)")
    name: str


class RuzCourse(BaseModel):
    course: str = Field(description="Year of study as the site labels it, e.g. '1 курс'")
    groups: list[RuzRef] = Field(default_factory=list, description="Study groups with their timetable ids")


class RuzPair(BaseModel):
    number: int
    begin: str = Field(description="HH:MM, local time of the campus")
    end: str


class RuzModule(BaseModel):
    name: str
    start: date
    end: date


class RuzProgramTimetable(BaseModel):
    title: str
    url: str = Field(description="The programme's timetable page")
    unit: int | None = Field(default=None, description="Org unit id of the page")
    campus: str | None = Field(default=None, description="msk, spb, nnov, perm")
    courses: list[RuzCourse] = Field(default_factory=list)
    pairs: list[RuzPair] = Field(default_factory=list, description="Class times of the campus")
    modules: list[RuzModule] = Field(default_factory=list, description="Study modules (terms) and their dates")


class RuzTeacher(BaseModel):
    person_id: int = Field(description="Staff page id, www.hse.ru/org/persons/<id>; schedule(kind='person') takes it")
    name: str
    url: str
    positions: list[str] = Field(default_factory=list, description="'Position, unit' for each job")


class RuzLecturer(BaseModel):
    id: int | None = Field(default=None, description="Lecturer timetable id: schedule(kind='lecturer') takes it")
    name: str
    rank: str | None = Field(default=None, description="Доцент, Профессор, ...")
    email: str | None = None


class RuzLesson(BaseModel):
    id: int = Field(description="Lesson id in the timetable")
    day: date
    begin: str = Field(description="HH:MM, local time of the campus")
    end: str
    pair: int | None = Field(default=None, description="Number of the class period in the day")
    discipline: str
    kind: str | None = Field(default=None, description="Лекция, Семинар, Практическое занятие, Экзамен, ...")
    auditorium: str | None = None
    auditorium_id: int | None = None
    building: str | None = None
    online: bool = Field(default=False, description="The class is held online")
    lecturers: list[RuzLecturer] = Field(default_factory=list)
    groups: list[RuzRef] = Field(default_factory=list, description="Groups or flows the lesson is for")
    stream: str | None = None
    subgroup: str | None = None
    links: list[str] = Field(default_factory=list, description="Online class links, 'description: url'")
    note: str | None = None
