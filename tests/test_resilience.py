from typing import Any

import pytest
import requests

from clujair.ingestion.resilience import Pacer, RetriesExhausted, call_with_retries


def http_error(status: int, headers: dict[str, str] | None = None) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status
    response.headers.update(headers or {})
    return requests.HTTPError(f"HTTP {status}", response=response)


class Flaky:
    """Callable that raises each queued error in turn, then returns ``"ok"``."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)
        self.calls = 0

    def __call__(self) -> str:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return "ok"


def run(operation: Any, **kwargs: Any) -> tuple[str, list[float]]:
    sleeps: list[float] = []
    result = call_with_retries(operation, sleep=sleeps.append, **kwargs)
    return result, sleeps


def test_success_on_first_try_never_sleeps() -> None:
    operation = Flaky()

    assert run(operation) == ("ok", [])
    assert operation.calls == 1


def test_retries_temporary_http_errors_with_doubling_delay() -> None:
    operation = Flaky(http_error(503), http_error(500))

    assert run(operation) == ("ok", [1.0, 2.0])
    assert operation.calls == 3


def test_delay_is_capped() -> None:
    operation = Flaky(*[http_error(503) for _ in range(4)])

    _, sleeps = run(operation, attempts=5, base_delay=10, max_delay=25)

    assert sleeps == [10, 20, 25, 25]


@pytest.mark.parametrize("error", [requests.ConnectionError(), requests.Timeout()])
def test_network_failures_are_retried(error: Exception) -> None:
    assert run(Flaky(error)) == ("ok", [1.0])


def test_gives_up_after_the_last_attempt() -> None:
    operation = Flaky(*[http_error(503) for _ in range(3)])
    sleeps: list[float] = []

    with pytest.raises(RetriesExhausted) as exhausted:
        call_with_retries(operation, attempts=3, sleep=sleeps.append)

    assert exhausted.value.attempts == 3
    assert isinstance(exhausted.value.last_error, requests.HTTPError)
    assert operation.calls == 3
    assert len(sleeps) == 2


@pytest.mark.parametrize("status", [400, 401, 404])
def test_client_errors_are_not_retried(status: int) -> None:
    operation = Flaky(http_error(status))

    with pytest.raises(requests.HTTPError):
        run(operation)
    assert operation.calls == 1


def test_non_request_errors_propagate_immediately() -> None:
    operation = Flaky(ValueError("bug"))

    with pytest.raises(ValueError, match="bug"):
        run(operation)
    assert operation.calls == 1


def test_rate_limit_honours_retry_after_up_to_the_cap() -> None:
    assert run(Flaky(http_error(429, {"Retry-After": "7"}))) == ("ok", [7.0])
    assert run(Flaky(http_error(429, {"Retry-After": "999"})), max_delay=30) == ("ok", [30.0])
    assert run(Flaky(http_error(429, {"Retry-After": "soon"}))) == ("ok", [1.0])


def test_attempts_must_be_positive() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        call_with_retries(Flaky(), attempts=0)


class FakeClock:
    def __init__(self) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_pacer_waits_only_for_the_remaining_interval() -> None:
    clock = FakeClock()
    pacer = Pacer(1.0, clock=clock, sleep=clock.sleep)

    pacer.wait()
    clock.now += 0.25
    pacer.wait()

    assert clock.sleeps == [0.75]


def test_pacer_does_not_wait_when_enough_time_has_passed() -> None:
    clock = FakeClock()
    pacer = Pacer(1.0, clock=clock, sleep=clock.sleep)

    pacer.wait()
    clock.now += 5
    pacer.wait()

    assert clock.sleeps == []
