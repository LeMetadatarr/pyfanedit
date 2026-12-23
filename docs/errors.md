# Errors

A failed call raises one of these classes. All of them are subclasses of `FaneditError`. You can import them from `pyfanedit` or from `pyfanedit.errors`.

| Class | When | Also caught as |
| :--- | :--- | :--- |
| `NotFound` | fanedit.org answers 404 | `requests.HTTPError` |
| `Unavailable` | No usable answer: time limit, connection, 429, 5xx, a block page or another HTTP error. It has `status`, `retry_after` and `response` | `requests.RequestException` |
| `AccessDenied` | 401 or 403 that is not a block page. A subclass of `Unavailable` | as `Unavailable` |
| `UnreadableReply` | The page has a layout that the parser does not know, is cut short, or holds no entry that can be read | `pyfanedit.UnexpectedPageError`, `RuntimeError` |

Each error is also of the class of the error that caused it, for example `requests.ConnectionError` or `requests.HTTPError`. That first error is the `__cause__`. A block page with status 200 is `Unavailable` and also `UnexpectedPageError`.

`retry_after` comes from the `Retry-After` header of a 429 or a 503. The client does not wait and does not try again.

One entry of a list that cannot be read is left out with a warning. A walk over pages raises when two pages in a row have no entry and name a next page.

`get_news_article` raises `ValueError` for a relative path, such as `forums/a/`. A user name and password in a URL are not in the message. The `__cause__` can hold them.

```python
from pyfanedit import FaneditClient, FaneditError, NotFound, Unavailable

try:
    detail = FaneditClient(timeout=10).get_detail("the-dark-side-of-the-rainbow")
except NotFound:
    print("no such fanedit")
except Unavailable as exc:
    print("no answer:", exc.status, exc.retry_after)
except FaneditError as exc:
    print("failed:", exc)
```

`timeout` is the time limit of one direct request in seconds, 30 by default. FlareSolverr, Browserless and Wayback keep their own limits.

## By version

| Case | 0.4.2a1 and earlier | 0.4.3a1 | Later releases |
| :--- | :--- | :--- | :--- |
| No reply | error of the HTTP client | error of the HTTP client | `Unavailable`, also that error |
| HTTP 404 | `HTTPError` of the HTTP client | the same | `NotFound`, also that error |
| Other HTTP error status | `HTTPError` of the HTTP client | the same | `Unavailable` or `AccessDenied`, also that error |
| Block page with status 200 | an empty list or an empty record | `UnexpectedPageError` | `Unavailable`, also `UnexpectedPageError` |
| Page of another layout | an empty list or an empty record | `UnexpectedPageError` | `UnreadableReply` |
| A list entry that cannot be read | error of Python | the same | left out with a warning |

---
[Home](index.md)
