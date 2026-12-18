"""Exceptions raised by the client. Messages never contain cookies, tokens or passwords."""


class LmsError(Exception):
    """Base class for all hse_lms errors."""


class SessionExpiredError(LmsError):
    """The LMS session is dead and the client is not allowed (or not able) to log in again."""


class LoginError(LmsError):
    """Keycloak rejected the password, asked for a second factor or captcha, or showed an unknown page."""


class UnsafeRedirectError(LmsError):
    """A URL or redirect left the hosts allowed for that site (e.g. edu.hse.ru and saml.hse.ru for `Lms`),
    switched to http or to another port."""


class MethodNotAvailableError(LmsError):
    """The AJAX method is not exposed to browser sessions on edu.hse.ru (servicenotavailable)."""


class WriteNotAllowedError(LmsError):
    """A write operation (submitting an assignment) was called on a client created without allow_write=True."""


class SubmissionError(LmsError):
    """Moodle refused the upload or the form, or the uploaded file did not come back intact."""


class ServiceUnavailableError(LmsError):
    """The site answered with a web page instead of JSON: closed between selection waves or under maintenance."""
