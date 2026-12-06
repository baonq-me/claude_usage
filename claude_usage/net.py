"""HTTP with short timeouts and retry on transient failures.

Transient: connection refused/reset/dropped, timeouts, responses cut off mid-way
(ChunkedEncodingError / ContentDecodingError), and HTTP 5xx. These are retried with
exponential backoff; a 503 Retry-After header is honoured (capped).
Anything else is returned at once for the caller to handle. That includes 429: retrying
a rate limit quickly only makes it worse, so callers back off for much longer.
"""
import time

import requests

from . import config

TRANSIENT_STATUS = {500, 502, 503, 504}
TRANSIENT_ERRORS = (
    requests.ConnectionError,  # refused, reset, DNS failure, remote closed
    requests.Timeout,          # connect or read timeout
    requests.exceptions.ChunkedEncodingError,  # response cut off
    requests.exceptions.ContentDecodingError,
)


def retry_after_s(r: requests.Response) -> float | None:
    """The Retry-After header in seconds (uncapped), or None if missing or not a number."""
    try:
        value = float(r.headers.get("Retry-After"))
    except (TypeError, ValueError, AttributeError):  # missing, or an HTTP-date we don't parse
        return None
    return value if value > 0 else None


def _retry_after(r: requests.Response) -> float | None:
    value = retry_after_s(r)
    return min(value, config.RETRY_AFTER_MAX_S) if value is not None else None


def request(method: str, url: str, *, sleep=time.sleep, **kwargs) -> requests.Response:
    """Like requests.request, with timeouts and retries. Raises the last error if all attempts fail."""
    kwargs.setdefault("timeout", (config.CONNECT_TIMEOUT_S, config.READ_TIMEOUT_S))
    attempts = 1 + max(0, config.HTTP_RETRIES)
    for attempt in range(attempts):
        last = attempt == attempts - 1
        try:
            r = getattr(requests, method.lower())(url, **kwargs)
            if r.status_code in TRANSIENT_STATUS and not last:
                r.content  # read the body so the connection is released
                sleep(_retry_after(r) or config.RETRY_BACKOFF_S * 2 ** attempt)
                continue
            r.content  # read the whole body now, so a cut-off body is retried here
            return r
        except TRANSIENT_ERRORS:
            if last:
                raise
            sleep(config.RETRY_BACKOFF_S * 2 ** attempt)
    raise AssertionError("unreachable")


def get(url: str, **kwargs) -> requests.Response:
    return request("GET", url, **kwargs)


def post(url: str, **kwargs) -> requests.Response:
    return request("POST", url, **kwargs)
