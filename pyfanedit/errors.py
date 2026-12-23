"""The errors of this package.

Each error is also the error that a caller caught before for that failure:
the error of the HTTP client, or :class:`UnexpectedPageError`.
"""
from __future__ import annotations

import re
import time
from email.utils import parsedate_to_datetime
from functools import lru_cache

import requests


class FaneditError(Exception):
    """Base class of every error that this package raises."""


class UnexpectedPageError(RuntimeError):
    """The reply is not the asked page: a block or error page, or a page with a
    new layout."""


class NotFound(FaneditError, requests.HTTPError):
    """fanedit.org answered 404: it has no such page."""

    def __str__(self) -> str:  # not the "[Errno ...]" form of OSError
        return str(self.args[0]) if self.args else ""


class Unavailable(FaneditError, requests.RequestException):
    """No usable answer: time limit, connection, 429, 5xx or a block page."""

    status: int | None = None
    retry_after: float | None = None

    def __reduce__(self):  # for a cause that gives no joined class
        return _restore, (type(self), type(self), self.args), _state(self)

    def __str__(self) -> str:  # not the "[Errno ...]" form of OSError
        return str(self.args[0]) if self.args else ""


class AccessDenied(Unavailable):
    """HTTP 401 or 403 without a block page."""


class UnreadableReply(FaneditError, UnexpectedPageError):
    """The parser does not know the layout of the page."""


def _state(exc: BaseException) -> dict:
    """What a copy of *exc* takes over."""
    state = dict(exc.__dict__)
    if isinstance(exc, OSError):  # these are not in the __dict__
        state.update(errno=exc.errno, strerror=exc.strerror, filename=exc.filename)
    return state


def _restore(kind: type, error: type, args: tuple) -> BaseException:
    """An unpickled or copied error of the class that :func:`_also` makes."""
    return _blank(_also(kind, error), args)


def _blank(cls: type, args: tuple) -> BaseException:
    """An instance with *args*, and no ``__init__``: that of the other class
    can ask for more than a message."""
    # CPython refuses the __new__ of another base for a class that is an OSError
    exc = OSError.__new__(cls) if issubclass(cls, OSError) else cls.__new__(cls)
    exc.args = args
    return exc


def _also(kind: type, error: type) -> type:
    """:func:`_join`, for an *error* that this module joined before too."""
    # join its other class, not the joined one, so that the error still pickles
    return _join(kind, vars(error).get("_joined", error))


@lru_cache(maxsize=None)
def _join(kind: type, error: type) -> type:
    """*kind* as a subclass of *error* too, so ``except error`` catches it, or
    *kind* alone when Python cannot join the two."""
    if issubclass(kind, error):
        return kind

    def reduce(self):
        return _restore, (kind, error, self.args), _state(self)

    # __str__: KeyError and UnicodeError do not print a plain message
    try:
        return type(kind.__name__, (kind, error), {
            "__module__": __name__, "__reduce__": reduce, "_joined": error,
            "__str__": lambda self: str(self.args[0])})
    except TypeError:
        return kind


def raised(kind: type, error: BaseException, message: str, **state) -> BaseException:
    """A *kind* with *message* that is also of the class of *error*."""
    exc = _blank(_also(kind, type(error)), (message,))
    exc.__dict__.update({"response": None, "request": None})
    exc.__dict__.update(error.__dict__)
    exc.__dict__.update(state)
    if isinstance(error, OSError):
        exc.errno, exc.strerror, exc.filename = error.errno, error.strerror, error.filename
    return exc


def no_password(url: str) -> str:
    """*url* without the user and password in front of the host."""
    return re.sub(r"(?<=//)[^/?#\s]*@", "", url)


def is_transport(error: BaseException) -> bool:
    """A failure to get a reply. A wrong URL or argument is not one."""
    if isinstance(error, ValueError):
        return False
    # RuntimeError: unblock_requests raises it for a challenge or no snapshot.
    # curl_cffi is optional, and its errors are no subclass of those of requests
    return (isinstance(error, (OSError, RuntimeError))
            or type(error).__module__.startswith("curl_cffi"))


def is_block_page(text: str, headers=()) -> bool:
    """Whether a reply is a challenge page in place of the asked one."""
    return ("cf-mitigated" in headers or "challenge-form" in text
            or "<title>Just a moment" in text or "<title>Attention Required" in text)


def _retry_after(headers) -> float | None:
    """The seconds that ``Retry-After`` asks for, given as a number or a date."""
    header = str(headers.get("Retry-After") or "").strip()
    if header.isdecimal():
        return float(header)
    try:
        return max(0.0, parsedate_to_datetime(header).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return None


def refused(what: str, error: BaseException, response) -> BaseException:
    """The error for a reply that ``raise_for_status`` refuses."""
    status = response.status_code
    headers = getattr(response, "headers", {})
    blocked = is_block_page(getattr(response, "text", ""), headers)
    kind = Unavailable
    if status == 404 and not blocked:
        kind = NotFound
    elif status in (401, 403) and not blocked:
        kind = AccessDenied
    return raised(kind, error, f"{what}: HTTP {status}", status=status, response=response,
                  retry_after=_retry_after(headers) if status in (429, 503) else None)
