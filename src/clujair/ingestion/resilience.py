"""Retries with exponential backoff and request pacing for upstream API calls."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

import requests

T = TypeVar("T")

# Temporary server-side conditions; other 4xx errors mean the request itself is wrong.
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


class RetriesExhausted(RuntimeError):
    """Every attempt failed with a retryable error."""

    def __init__(self, attempts: int, last_error: Exception) -> None:
        super().__init__(f"Gave up after {attempts} attempts: {last_error}")
        self.attempts = attempts
        self.last_error = last_error


def is_retryable(error: requests.RequestException) -> bool:
    """Return True for network failures and temporary HTTP statuses."""
    if isinstance(error, requests.ConnectionError | requests.Timeout):
        return True
    if isinstance(error, requests.HTTPError):
        # Compare with None: a Response is falsy when its status is an error.
        return error.response is not None and error.response.status_code in RETRYABLE_STATUS
    return False


def _delay(attempt: int, error: requests.RequestException, base: float, cap: float) -> float:
    response = getattr(error, "response", None)
    if response is not None and response.status_code == 429:
        try:
            return min(cap, max(0.0, float(response.headers["Retry-After"])))
        except (KeyError, ValueError):
            pass
    return min(cap, base * float(2 ** (attempt - 1)))


def call_with_retries(
    operation: Callable[[], T],
    *,
    attempts: int = 4,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Run ``operation``, retrying retryable failures with exponential backoff."""
    if attempts < 1:
        raise ValueError("attempts must be at least 1.")

    for attempt in range(1, attempts + 1):
        try:
            return operation()
        except requests.RequestException as error:
            if not is_retryable(error):
                raise
            if attempt == attempts:
                raise RetriesExhausted(attempts, error) from error
            sleep(_delay(attempt, error, base_delay, max_delay))
    raise AssertionError("unreachable")


class Pacer:
    """Guarantee a minimum interval between consecutive calls."""

    def __init__(
        self,
        min_interval: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min_interval = min_interval
        self._clock = clock
        self._sleep = sleep
        self._last_call: float | None = None

    def wait(self) -> None:
        """Block until at least ``min_interval`` seconds passed since the previous call."""
        if self._last_call is not None:
            remaining = self._min_interval - (self._clock() - self._last_call)
            if remaining > 0:
                self._sleep(remaining)
        self._last_call = self._clock()
