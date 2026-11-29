"""Unofficial SDK, CLI and MCP server for HSE SmartLMS (edu.hse.ru): courses, deadlines, grades, files, submissions."""

from .__version__ import __version__
from .client import BASE_URL, FileInput, Lms
from .errors import (
    LmsError,
    LoginError,
    MethodNotAvailableError,
    SessionExpiredError,
    SubmissionError,
    UnsafeRedirectError,
    WriteNotAllowedError,
)
from .models import (
    Course,
    CourseContents,
    Deadline,
    Discussion,
    FileRef,
    GradeItem,
    Module,
    ModuleDetail,
    Post,
    Section,
    SessionInfo,
    SubmissionStatus,
    SubmitResult,
)

__all__ = [
    "BASE_URL",
    "Course",
    "CourseContents",
    "Deadline",
    "Discussion",
    "FileInput",
    "FileRef",
    "GradeItem",
    "Lms",
    "LmsError",
    "LoginError",
    "MethodNotAvailableError",
    "Module",
    "ModuleDetail",
    "Post",
    "Section",
    "SessionExpiredError",
    "SessionInfo",
    "SubmissionError",
    "SubmissionStatus",
    "SubmitResult",
    "UnsafeRedirectError",
    "WriteNotAllowedError",
    "__version__",
]
