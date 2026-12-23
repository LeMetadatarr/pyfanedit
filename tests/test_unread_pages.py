"""Detail fields, converter and failure behaviour, on the saved pages."""
from __future__ import annotations

import glob
import os

import pytest
from mediavocab import MediaType, VariantKind

import pyfanedit.client as client_module
from pyfanedit import FaneditClient, UnexpectedPageError, fanedit_to_release
from pyfanedit import dataset
from pyfanedit.parsers import parse_detail_page, parse_listing_page

CASSETTES = os.path.join(os.path.dirname(__file__), "cassettes", "test_client_vcr")
BLOCKED = "<html><head><title>Just a moment...</title></head><body></body></html>"
# a page of the site's review component with no entry
EMPTY = '<html><body><div class="jr-page"></div></body></html>'


def _page(prefix):
    path, = glob.glob(os.path.join(CASSETTES, prefix + "*.html"))
    with open(path, encoding="utf-8") as f:
        return f.read()


def _listing(*slugs, next_url=""):
    items = "".join(
        f'<div class="jr-layout-outer"><div class="jrListingTitle">'
        f'<a href="https://fanedit.org/{slug}/">{slug}</a></div>'
        f'<div class="jrFieldRow"><div class="jrFieldLabel">Original Movie/Show Title:</div>'
        f'<div class="jrFieldValue">Alien</div></div></div>' for slug in slugs)
    nav = (f'<div class="jrPagination"><span class="jrPageCurrent">1</span>'
           f'<a href="{next_url}">2</a></div>') if next_url else ""
    return f'<html><body><div class="jr-page">{items}{nav}</div></body></html>'


class _Pages:
    """A session that answers from a function of (path, params)."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def get(self, path, params=None, use_cache=True):
        self.calls.append((path, dict(params or {})))
        reply = self.answer(path, dict(params or {}))
        if isinstance(reply, Exception):
            raise reply
        return reply


def test_detail_title_counts_and_fields():
    detail = parse_detail_page(_page("the-dark-side"),
                               "https://fanedit.org/the-dark-side-of-the-rainbow/")
    assert detail.title == "The Dark Side of the Rainbow"
    assert detail.user_rating_count == 2
    assert not {"review", "format watched", "do you recommend this edit?"} & set(detail.extra_fields)
    assert detail.user_reviews[0].body.startswith("I will start by admitting")


def test_listing_vote_count():
    items, _ = parse_listing_page(_page("most-popular"))
    assert items[0].user_rating_count == 46


def test_available_in_hd_row():
    row = ('<div class="jrFieldRow"><div class="jrFieldLabel">Available in HD:</div>'
           '<div class="jrFieldValue">Yes</div></div>')
    assert parse_detail_page(row, "https://fanedit.org/x/").available_in == "HD"


@pytest.mark.parametrize("fanedit_type,kind", [
    ("FanFix", VariantKind.FANEDIT), ("FanMix", VariantKind.FANEDIT),
    ("Extended Edition", VariantKind.EXTENDED), ("TV-to-Movie", VariantKind.TV_TO_MOVIE),
    ("Movie-to-TV", VariantKind.MOVIE_TO_TV), ("Short", VariantKind.FANEDIT),
    ("Special Project", VariantKind.FANEDIT), ("Documentary/Review", VariantKind.OTHER),
])
def test_converter_type(fanedit_type, kind):
    item = next(i for i in _recorded() if i.fanedit_type == fanedit_type)
    work = fanedit_to_release(item).work
    assert work.variant_kind is kind
    assert work.media_type is (
        MediaType.EPISODIC_SERIES if kind is VariantKind.MOVIE_TO_TV else MediaType.MOVIE)


def test_converter_year_and_date():
    dated = [i for i in _recorded() if i.release_date]
    assert dated
    for item in dated:
        year = item.release_date.split()[-1]
        release = fanedit_to_release(item)
        assert release.work.year == int(year)
        assert str(release.release_date).startswith(year + "-")


def _recorded():
    return [i for name in glob.glob(os.path.join(CASSETTES, "*.html"))
            for i in parse_listing_page_or_empty(name)]


def parse_listing_page_or_empty(path):
    try:
        with open(path, encoding="utf-8") as f:
            return parse_listing_page(f.read())[0]
    except UnexpectedPageError:
        return []


@pytest.mark.parametrize("call", [
    lambda c: c.search("x"), lambda c: c.get_latest(), lambda c: c.get_category("fanfix"),
    lambda c: c.get_reviewer_rank(), lambda c: c.get_user_reviews(1),
    lambda c: c.get_latest_user_reviews(), lambda c: c.get_detail("abc"),
    lambda c: c.get_news(), lambda c: c.get_news_article("https://fanedit.org/forums/x.1/"),
])
def test_a_blocked_page_raises(call):
    with pytest.raises(UnexpectedPageError):
        call(FaneditClient(session=_Pages(lambda path, params: BLOCKED)))


@pytest.mark.parametrize("call", [
    lambda c: c.search("x"), lambda c: c.get_reviewer_rank(), lambda c: c.get_user_reviews(1),
])
def test_a_page_with_no_entry_is_an_empty_list(call):
    assert call(FaneditClient(session=_Pages(lambda path, params: EMPTY))) == ([], None)


def _catalogue(fail):
    def answer(path, params):
        if path.startswith("category/"):
            return _listing("a", "b", "c")
        slug = path.rstrip("/").rsplit("/", 1)[-1]
        if slug in fail:
            return OSError("HTTP 500")
        return f'<html><body><h1><span itemprop="headline">{slug}</span></h1></body></html>'
    return _Pages(answer)


def test_crawl_raises_on_a_failed_page():
    crawl = FaneditClient(session=_catalogue({"b"})).crawl(categories=["fanfix"])
    assert next(crawl).title == "a"
    with pytest.raises(OSError):
        next(crawl)


def test_crawl_reports_failures_and_stops_after_ten(monkeypatch):
    failed = []
    client = FaneditClient(session=_catalogue({"b"}))
    titles = [d.title for d in client.crawl(categories=["fanfix"],
                                            on_error=lambda url, exc: failed.append(url))]
    assert titles == ["a", "c"] and failed == ["https://fanedit.org/b/"]

    monkeypatch.setattr(client_module, "MAX_FAILURES_IN_A_ROW", 2)
    client = FaneditClient(session=_catalogue({"a", "b", "c"}))
    with pytest.raises(OSError):
        list(client.crawl(categories=["fanfix"], on_error=lambda url, exc: None))


def _export(tmp_path, monkeypatch):
    monkeypatch.setattr(dataset, "FaneditClient",
                        lambda: FaneditClient(session=_catalogue({"b"})))
    dataset.export(str(tmp_path / "out.jsonl"))


def test_export_raises_on_a_failed_page(tmp_path, monkeypatch):
    with pytest.raises(OSError):
        _export(tmp_path, monkeypatch)
    assert (tmp_path / "out.jsonl.seen").read_text().split() == ["https://fanedit.org/a/"]


@pytest.mark.xfail(strict=True, raises=OSError, reason="https://github.com/LeMetadatarr/pyfanedit/issues/31")
def test_export_gets_past_a_page_that_always_fails(tmp_path, monkeypatch):
    _export(tmp_path, monkeypatch)
    assert "https://fanedit.org/c/" in (tmp_path / "out.jsonl.seen").read_text()


def test_search_by_original_title_reads_every_page():
    pages = _Pages(lambda path, params: _listing("b") if params.get("pg") else
                   _listing("a", next_url="https://fanedit.org/?pg=2"))
    found = FaneditClient(session=pages).search_by_original_title("alien")
    assert [item.slug for item in found] == ["a", "b"]
    assert len(pages.calls) == 2
