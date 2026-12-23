"""High-level fanedit.org client."""
from __future__ import annotations

from typing import Callable, Iterator, List, Optional

from pyfanedit.errors import (
    Unavailable, UnexpectedPageError, UnreadableReply, is_block_page, no_password, raised,
)
from pyfanedit.models import (
    FaneditDetail, FaneditSummary,
    NewsArticle, ReviewerEntry, UserReviewEntry,
)
from pyfanedit.parsers import (
    parse_detail_page, parse_listing_page,
    parse_news_article, parse_news_listing,
    parse_reviewer_rank_page, parse_user_reviews_page,
)
from pyfanedit.session import Session

# Category slug → URL path
CATEGORIES = {
    "fanfix": "category/fanedit-listings/fanfix/",
    "fanmix": "category/fanedit-listings/fanmix/",
    "extended": "category/fanedit-listings/extended-edition/",
    "tv_to_movie": "category/fanedit-listings/tv-to-movie/",
    "movie_to_tv": "category/fanedit-listings/movie-to-tv/",
    "shorts": "category/fanedit-listings/shorts/",
    "special": "category/fanedit-listings/custom-special-edition/",
    "documentary": "category/fanedit-listings/documentary-review/",
    "preservation": "category/preservation-listings/",
    "unapproved": "category/unapproved-fanedits/",
}

#: Failed detail pages in a row that end a crawl: the site blocks, or changed.
MAX_FAILURES_IN_A_ROW = 10

ORDER_CHOICES = ("rdate", "date", "modified", "alpha", "rratio", "rvote")


class FaneditClient:
    """Scraping client for fanedit.org / IFDB."""

    def __init__(
        self,
        impersonate: str = "chrome120",
        cache_ttl: float = 300.0,
        session: Optional["Session"] = None,
        session_factory=None,
        timeout: float = 30,
    ) -> None:
        """Create a fanedit.org client.

        Args:
            impersonate: curl_cffi browser fingerprint (ignored for plain
                ``requests`` transport).
            cache_ttl: per-URL cache TTL in seconds.
            session: pre-built :class:`Session` instance to use directly
                (e.g. for testing or when sharing a session across clients).
                When provided, ``impersonate`` and ``cache_ttl`` are ignored.
            session_factory: optional callable returning the underlying
                HTTP session (e.g. ``curl_cffi.requests.Session`` or
                ``requests.Session``). Forwarded to :class:`Session`.
            timeout: time limit of one request in seconds. Not used with
                ``session``.
        """
        if session is not None:
            self._s = session
        else:
            self._s = Session(
                impersonate=impersonate,
                cache_ttl=cache_ttl,
                session_factory=session_factory,
                timeout=timeout,
            )

    def _read(self, parse, html: str, what: str, *args):
        """``parse(html)``, or the error of a page that it cannot read."""
        what = no_password(what)
        try:
            lower = html.lower()
            if "<html" in lower and "</html>" not in lower:
                raise UnexpectedPageError("the page is cut short")
            return parse(html, *args)
        except (UnexpectedPageError, ArithmeticError, AttributeError, LookupError,
                RecursionError, TypeError, ValueError) as exc:
            if is_block_page(html):
                raise raised(Unavailable, exc, f"{what}: a block page", status=200) from exc
            raise raised(UnreadableReply, exc, f"{what}: {exc}") from exc

    @staticmethod
    def _pages(get, max_pages: int):
        """The entries of ``get(page)``, page after page."""
        page, empty = 1, 0
        while True:
            items, next_url = get(page)
            yield from items
            empty = 0 if items else empty + 1
            if not next_url or (max_pages and page >= max_pages):
                return
            if empty == 2:
                raise UnreadableReply(f"page {page}: two pages in a row with no entry")
            page += 1

    # ------------------------------------------------------------------
    # Category browsing
    # ------------------------------------------------------------------

    def get_category(
        self,
        category: str,
        page: int = 1,
    ) -> tuple[List[FaneditSummary], Optional[str]]:
        """Return one page of a category.

        ``category`` may be a key from ``CATEGORIES`` or a full URL path.
        Returns (items, next_page_url).
        """
        path = CATEGORIES.get(category, category)
        params = {"pg": page} if page > 1 else None
        html = self._s.get(path, params=params)
        return self._read(parse_listing_page, html, "listing")

    def iter_category(self, category: str, max_pages: int = 0) -> Iterator[FaneditSummary]:
        """Yield all fanedits in a category across pages."""
        yield from self._pages(lambda page: self.get_category(category, page=page), max_pages)

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(
        self,
        keywords: str,
        scope: str = "title",
        query_type: str = "all",
        order: str = "rdate",
        page: int = 1,
    ) -> tuple[List[FaneditSummary], Optional[str]]:
        """Search the IFDB.

        Args:
            keywords: search terms
            scope: "title" | "reviews"
            query_type: "all" | "any" | "exact"
            order: one of ORDER_CHOICES
            page: 1-based page number

        Returns:
            (items, next_page_url)
        """
        params: dict = {
            "query": query_type,
            "scope": scope,
            "keywords": keywords,
            "order": order,
        }
        if page > 1:
            params["pg"] = page
        html = self._s.get("fanedit-search/search-results/", params=params)
        return self._read(parse_listing_page, html, "listing")

    def iter_search(
        self,
        keywords: str,
        scope: str = "title",
        query_type: str = "all",
        order: str = "rdate",
        max_pages: int = 0,
    ) -> Iterator[FaneditSummary]:
        """Yield all search results across pages."""
        yield from self._pages(lambda page: self.search(
            keywords, scope=scope, query_type=query_type, order=order, page=page), max_pages)

    # ------------------------------------------------------------------
    # Tag / franchise browsing
    # ------------------------------------------------------------------

    def get_by_tag(
        self,
        tag_type: str,
        tag_value: str,
        page: int = 1,
    ) -> tuple[List[FaneditSummary], Optional[str]]:
        """Browse by a tag, e.g. get_by_tag("franchise", "star-wars").

        Common tag_type values: franchise, faneditorname, originalmovietitle,
        fanedittype, faneditreleasedate, award.
        """
        path = f"fanedit-search/tag/{tag_type}/{tag_value}/"
        params: dict = {"criteria": "2"}
        if page > 1:
            params["pg"] = page
        html = self._s.get(path, params=params)
        return self._read(parse_listing_page, html, "listing")

    def iter_by_tag(
        self, tag_type: str, tag_value: str, max_pages: int = 0
    ) -> Iterator[FaneditSummary]:
        yield from self._pages(lambda page: self.get_by_tag(tag_type, tag_value, page=page), max_pages)

    # ------------------------------------------------------------------
    # Curated lists
    # ------------------------------------------------------------------

    def get_latest(self, page: int = 1) -> tuple[List[FaneditSummary], Optional[str]]:
        html = self._s.get("latest-ifdb-fanedits/", params={"pg": page} if page > 1 else None)
        return self._read(parse_listing_page, html, "listing")

    def get_top_trusted_rated(self, page: int = 1) -> tuple[List[FaneditSummary], Optional[str]]:
        html = self._s.get("top-trusted-reviewer-rated-fanedits/", params={"pg": page} if page > 1 else None)
        return self._read(parse_listing_page, html, "listing")

    def get_top_user_rated(self, page: int = 1) -> tuple[List[FaneditSummary], Optional[str]]:
        html = self._s.get("top-user-rated-fanedits/", params={"pg": page} if page > 1 else None)
        return self._read(parse_listing_page, html, "listing")

    def get_most_popular(self, page: int = 1) -> tuple[List[FaneditSummary], Optional[str]]:
        html = self._s.get("most-popular/", params={"pg": page} if page > 1 else None)
        return self._read(parse_listing_page, html, "listing")

    def get_award_winners(self, page: int = 1) -> tuple[List[FaneditSummary], Optional[str]]:
        return self.get_by_tag("award", "fanedit-of-the-month", page=page)

    # ------------------------------------------------------------------
    # Detail
    # ------------------------------------------------------------------

    def search_by_original_title(
        self,
        title: str,
        *,
        order: str = "rdate",
    ) -> List[FaneditSummary]:
        """Return all fanedits whose ``original_title`` matches ``title`` exactly.

        Uses an exact-phrase search then filters by ``original_title`` so that
        e.g. ``"Alien"`` doesn't also return ``"Aliens"`` fanedits.

        This is the recommended way to look up fanedits for a specific film
        when you don't have an IMDb id.  The ``original_title`` field is
        populated on every listing-page result and is more reliable than the
        fanedit title itself.
        """
        items = self.iter_search(title, scope="title", query_type="exact", order=order)
        lower = title.strip().lower()
        return [
            it for it in items
            if it.original_title and it.original_title.strip().lower() == lower
        ]

    def get_detail(self, url: str) -> FaneditDetail:
        """Fetch and parse a single fanedit detail page.

        ``url`` may be a full URL or a slug like ``/star-wars-despecialized/``.
        The returned :class:`FaneditDetail` includes ``fanedit_id`` (the
        WordPress post ID) extracted from the page body classes.
        """
        if not url.startswith("http"):
            url = "https://fanedit.org/" + url.strip("/") + "/"
        html = self._s.get(url)
        return self._read(parse_detail_page, html, url, url)

    def crawl(
        self,
        *,
        categories=None,
        detail: bool = True,
        max_per_category: int = 0,
        seen=None,
        on_error: Optional[Callable[[str, Exception], None]] = None,
    ) -> Iterator["FaneditDetail | FaneditSummary"]:
        """Yield the fanedits of *categories*.

        A detail page that fails raises. With ``on_error`` it is called with
        the URL and the error, and the crawl goes on, until
        ``MAX_FAILURES_IN_A_ROW`` pages in a row fail.
        """
        failures = 0
        if categories is None:
            categories = list(CATEGORIES.keys())
        if seen is None:
            seen = set()
        for category in categories:
            count = 0
            for summary in self.iter_category(category, max_pages=0):
                if max_per_category and count >= max_per_category:
                    break
                if summary.url in seen:
                    continue
                seen.add(summary.url)
                count += 1
                if detail:
                    try:
                        item = self.get_detail(summary.url)
                    except Exception as exc:
                        failures += 1
                        if on_error is None:
                            raise
                        on_error(summary.url, exc)
                        if failures >= MAX_FAILURES_IN_A_ROW:
                            raise
                        continue
                    failures = 0
                    yield item
                else:
                    yield summary

    def get_detail_by_slug(self, slug: str) -> FaneditDetail:
        """Convenience wrapper: fetch a detail page by slug.

        ``slug`` is the last path component of the IFDB URL, e.g.
        ``"star-wars-despecialized"``.  Equivalent to
        ``get_detail("https://fanedit.org/{slug}/")``.
        """
        return self.get_detail(f"https://fanedit.org/{slug.strip('/')}/")


    # ------------------------------------------------------------------
    # Reviewer leaderboard
    # ------------------------------------------------------------------

    def get_reviewer_rank(self, page: int = 1) -> tuple[List[ReviewerEntry], Optional[str]]:
        """Return one page of the reviewer leaderboard (50 per page, ~3 400 total).

        Each entry includes numeric user_id, which can be passed directly to
        ``get_user_reviews()`` without needing to know the username.
        """
        html = self._s.get("reviewer-rank/", params={"pg": page} if page > 1 else None)
        return self._read(parse_reviewer_rank_page, html, "reviewer rank")

    def iter_reviewer_rank(self, max_pages: int = 0) -> Iterator[ReviewerEntry]:
        """Yield all reviewers from the leaderboard across pages."""
        yield from self._pages(lambda page: self.get_reviewer_rank(page=page), max_pages)

    # ------------------------------------------------------------------
    # Reviews by user
    # ------------------------------------------------------------------

    REVIEW_ORDER_CHOICES = (
        "rdate",     # most recent
        "date",      # oldest
        "rating",    # most positive
        "rrating",   # most critical
        "updated",   # last updated
        "helpful",   # most helpful
        "rhelpful",  # least helpful
        "discussed", # most discussed
    )

    def get_user_reviews(
        self,
        user_id: int,
        page: int = 1,
        order: str = "rdate",
    ) -> tuple[List[UserReviewEntry], Optional[str]]:
        """Return one page of reviews written by a specific user.

        Args:
            user_id: numeric jReviews user ID (from ReviewerEntry.user_id or
                     the /reviewer-rank/ page anchor id="user-N")
            page: 1-based page number
            order: one of REVIEW_ORDER_CHOICES
        """
        params: dict = {"order": order}
        if page > 1:
            params["pg"] = page
        html = self._s.get(f"my-reviews/{user_id}/", params=params)
        return self._read(parse_user_reviews_page, html, "user reviews")

    def iter_user_reviews(
        self,
        user_id: int,
        order: str = "rdate",
        max_pages: int = 0,
    ) -> Iterator[UserReviewEntry]:
        """Yield all reviews written by a user across pages."""
        yield from self._pages(lambda page: self.get_user_reviews(user_id, page=page, order=order), max_pages)

    def get_latest_user_reviews(self, page: int = 1) -> tuple[List[FaneditSummary], Optional[str]]:
        """Return the latest user reviews feed (all users)."""
        html = self._s.get("latest-user-reviews/", params={"pg": page} if page > 1 else None)
        return self._read(parse_listing_page, html, "listing")

    def get_latest_trusted_reviews(self, page: int = 1) -> tuple[List[FaneditSummary], Optional[str]]:
        """Return the latest trusted-reviewer reviews feed."""
        html = self._s.get("latest-trusted-reviewer-reviews/", params={"pg": page} if page > 1 else None)
        return self._read(parse_listing_page, html, "listing")

    # ------------------------------------------------------------------
    # News
    # ------------------------------------------------------------------

    def get_news(self) -> List[NewsArticle]:
        """Return the news front page article cards (up to ~15 articles)."""
        html = self._s.get("forums/news-publisher/")
        return self._read(parse_news_listing, html, "news")

    def get_news_article(self, url: str) -> NewsArticle:
        """Fetch a full news article, including body text and mentioned IFDB URLs.

        ``url`` may be a full URL or a forums-relative path like
        ``/forums/news-publisher/some-article.185/``.
        """
        if not url.startswith("http"):
            if url and not url.startswith("/"):
                raise ValueError(f"not a URL or a path that starts with '/': {url!r}")
            url = "https://fanedit.org" + url
        html = self._s.get(url)
        return self._read(parse_news_article, html, url, url)
