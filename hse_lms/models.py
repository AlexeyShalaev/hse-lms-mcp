"""Return types. Plain pydantic models, so they serialize to JSON for the MCP server and the CLI."""

from __future__ import annotations

from datetime import datetime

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
