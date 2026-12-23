"""The client contract: the class of each error, and what a caller caught before.

No network. The fuzz changes the saved pages with a fixed seed.
"""
import copy
import importlib
import logging
import pickle
import random
from pathlib import Path

import pytest
import requests
from harvestkit import testkit

from pyfanedit import FaneditClient, UnexpectedPageError
from pyfanedit.session import Session

PAGES = Path(__file__).parent / "cassettes" / "test_client_vcr"
BLOCK = "<html><head><title>Just a moment...</title></head><body></body></html>"


def entry(slug):
    return (f'<div class="jr-layout-outer"><div class="jrListingTitle">'
            f'<a href="https://fanedit.org/{slug}/">{slug}</a></div></div>')


def listing(*entries, next_url=""):
    nav = (f'<div class="jrPagination"><span class="jrPageCurrent">1</span>'
           f'<a href="{next_url}">2</a></div>') if next_url else ""
    return f'<html><body><div class="jr-page">{"".join(entries)}{nav}</div></body></html>'


DETAIL = '<html><body><h1><span itemprop="headline">A title</span></h1></body></html>'


def reply(status=200, text="", headers=None):
    resp = requests.Response()
    resp.status_code, resp.encoding = status, "utf-8"
    resp.headers.update(headers or {"Content-Type": "text/html"})
    resp._content = text.encode()
    return resp


class Underlying:
    """The session under :class:`Session`, with a time limit argument."""

    def __init__(self, answer):
        self.answer, self.timeouts = answer, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.timeouts.append(timeout)
        answer = self.answer(params or {}) if callable(self.answer) else self.answer
        if isinstance(answer, BaseException):
            raise answer
        return answer


def client(answer, **kwargs):
    under = Underlying(answer)
    return FaneditClient(session_factory=lambda **_: under, **kwargs), under


CALLS = {
    "search": lambda c: c.search("x"),
    "detail": lambda c: c.get_detail("abc"),
    "rank": lambda c: c.get_reviewer_rank(),
    "news": lambda c: c.get_news(),
}


def raised(call, answer):
    with pytest.raises(Exception) as info:
        CALLS[call](client(answer)[0])
    return info.value


def survives_pickle_and_copy(error):
    for twin in (pickle.loads(pickle.dumps(error)), copy.copy(error), copy.deepcopy(error)):
        assert type(twin) is type(error) and str(twin) == str(error) != ""


PATHS = {"search": "/fanedit-search/search-results/", "detail": "/abc/",
         "rank": "/reviewer-rank/", "news": "/forums/news-publisher/"}


def saved(prefix):
    path, = PAGES.glob(prefix + "*.html")
    return path.read_text(encoding="utf-8")


GOOD = {"search": listing(entry("a")), "detail": DETAIL,
        "rank": saved("reviewer-rank"), "news": saved("forums_news-publisher")}


@pytest.mark.parametrize("call", CALLS)
def test_the_failures_of_the_testkit(call):
    errors = importlib.import_module("pyfanedit.errors")
    with testkit.FakeSite() as site:
        site.reply(PATHS[call], GOOD[call])
        testkit.check_failures(
            lambda: CALLS[call](FaneditClient(session_factory=lambda **_: site.session(),
                                              timeout=site.time_limit)),
            errors, site)


def test_a_search_that_fails_at_the_second_page_raises():
    errors = importlib.import_module("pyfanedit.errors")
    with testkit.FakeSite() as site:
        site.reply(PATHS["search"], listing(entry("a"), next_url="?pg=2"))
        site.reply(r"/fanedit-search/search-results/\?.*pg=2.*", listing(entry("b")))
        testkit.check_search_stops(
            lambda: FaneditClient(session_factory=lambda **_: site.session(),
                                  timeout=site.time_limit).iter_search("x"),
            errors, site)


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("cause", [
    requests.ConnectionError, requests.ConnectTimeout, requests.ReadTimeout,
    requests.TooManyRedirects, requests.exceptions.SSLError,
    requests.exceptions.ProxyError, requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ContentDecodingError, RuntimeError,
])
def test_a_request_error_is_still_that_error(call, cause):
    first = cause("down")
    error = raised(call, first)
    assert type(error).__name__ == "Unavailable"
    assert isinstance(error, cause) and error.__cause__ is first
    assert (error.status, error.retry_after, error.response) == (None, None, None)
    survives_pickle_and_copy(error)


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("status, kind, seconds", [
    (401, "AccessDenied", None), (403, "AccessDenied", None), (404, "NotFound", None),
    (408, "Unavailable", None), (429, "Unavailable", 120.0), (500, "Unavailable", None),
    (503, "Unavailable", 120.0),
])
def test_an_http_error(call, status, kind, seconds):
    answer = reply(status, headers={"Retry-After": "120"})
    error = raised(call, answer)
    assert type(error).__name__ == kind
    assert isinstance(error, requests.HTTPError) and error.response is answer
    if kind != "NotFound":
        assert (error.status, error.retry_after) == (status, seconds)
    survives_pickle_and_copy(error)


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("status", [200, 403, 404])
def test_a_block_page_is_unavailable_and_still_an_unexpected_page(call, status):
    error = raised(call, reply(status, BLOCK))
    assert (type(error).__name__, error.status) == ("Unavailable", status)
    if status == 200:
        assert isinstance(error, UnexpectedPageError)
    survives_pickle_and_copy(error)


@pytest.mark.parametrize("call", CALLS)
def test_a_page_of_another_layout_is_unreadable(call):
    error = raised(call, reply(200, "<html><body>Hello</body></html>"))
    assert type(error).__name__ == "UnreadableReply"
    assert isinstance(error, UnexpectedPageError)
    survives_pickle_and_copy(error)


def test_a_count_over_the_limit_of_python_is_unreadable():
    page = ('<html><body><div class="jrOverallUser"><span class="jrRatingValue">4 ('
            + "1" * 5000 + ')</span></div><div class="jrFieldRow"></div></body></html>')
    error = raised("detail", reply(200, page))
    assert type(error).__name__ == "UnreadableReply" and isinstance(error, ValueError)


@pytest.mark.parametrize("url, kind", [
    ("http://[broken", ValueError), ("forums/x.1/", ValueError),
])
def test_a_wrong_argument_is_not_unavailable(url, kind):
    with pytest.raises(kind) as info:
        FaneditClient().get_news_article(url)
    assert type(info.value).__name__ != "Unavailable"


def test_one_bad_entry_is_skipped_with_a_warning(caplog):
    bad = '<div class="jr-layout-outer"><div class="jrListingTitle"><a>no link</a></div></div>'
    with caplog.at_level(logging.WARNING):
        items, _ = client(reply(200, listing(bad, entry("a"))))[0].search("x")
    assert [item.slug for item in items] == ["a"] and caplog.records
    error = raised("search", reply(200, listing(bad)))
    assert type(error).__name__ == "UnreadableReply" and isinstance(error, KeyError)


@pytest.mark.parametrize("call", [
    lambda c: c.iter_search("x"), lambda c: c.iter_category("fanfix"),
    lambda c: c.iter_by_tag("franchise", "x"),
])
def test_two_pages_in_a_row_with_no_entry_raise(call):
    c, under = client(reply(200, listing(next_url="?pg=2")))
    with pytest.raises(UnexpectedPageError):
        list(call(c))
    assert len(under.timeouts) == 2


def test_the_time_limit_is_thirty_seconds_unless_the_caller_sets_it():
    for kwargs, seconds in (({}, 30), ({"timeout": 3}, 3)):
        c, under = client(reply(200, listing(entry("a"))), **kwargs)
        c.search("x")
        assert under.timeouts == [seconds]


def test_a_session_without_a_time_limit_argument_is_still_accepted():
    class NoLimit:
        def get(self, url, params=None, headers=None):
            return reply(200, listing(entry("a")))

    assert Session(session_factory=lambda **_: NoLimit()).get("x")


def test_fuzz_over_the_saved_pages():
    rng = random.Random(20261223)
    pages = [path.read_text(encoding="utf-8") for path in sorted(PAGES.glob("*.html"))]
    calls = [*CALLS.values(), lambda c: c.get_latest(), lambda c: c.get_user_reviews(1)]
    odd = ["", "<div>", "</div>", '<a href="">', "<a>", "9" * 400, 'class="jr-page"',
           "Infinity", "<html>", "</html>"]
    for _ in range(300):
        page = rng.choice(pages)
        for _ in range(rng.randint(1, 5)):
            at = rng.randrange(len(page))
            page = page[:at] + rng.choice(odd) + page[at + rng.randrange(200):]
        for call in calls:
            try:
                call(client(reply(200, page))[0])
            except Exception as exc:
                assert type(exc).__module__.startswith("pyfanedit"), repr(exc)
