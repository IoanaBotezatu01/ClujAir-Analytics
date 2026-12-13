from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from clujair.clients import PulseEcoClient


def make_session(payload: object) -> tuple[Mock, Mock]:
    response = Mock()
    response.json.return_value = payload
    session = Mock()
    session.get.return_value = response
    return session, response


def test_get_sensors_uses_auth_and_timeout() -> None:
    session, response = make_session([{"sensorId": "sensor-1", "status": "ACTIVE"}])
    client = PulseEcoClient(
        base_url="https://example.test/rest/",
        username="user",
        password="secret",
        timeout_seconds=12,
        session=session,
    )

    sensors = client.get_sensors()

    assert sensors == [{"sensorId": "sensor-1", "status": "ACTIVE"}]
    response.raise_for_status.assert_called_once_with()
    call = session.get.call_args
    assert call.args == ("https://example.test/rest/sensor",)
    assert call.kwargs["timeout"] == 12
    assert call.kwargs["auth"].username == "user"
    assert call.kwargs["auth"].password == "secret"


def test_get_recent_measurements_rejects_non_array_response() -> None:
    session, _ = make_session({"unexpected": "object"})
    client = PulseEcoClient(
        base_url="https://example.test/rest",
        username="user",
        password="secret",
        session=session,
    )

    with pytest.raises(TypeError, match="JSON array"):
        client.get_recent_measurements()


def test_empty_credentials_are_rejected() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        PulseEcoClient(
            base_url="https://example.test/rest",
            username="",
            password="",
        )


def make_client(payload: object) -> tuple[PulseEcoClient, Mock]:
    session, _ = make_session(payload)
    client = PulseEcoClient(
        base_url="https://example.test/rest",
        username="user",
        password="secret",
        session=session,
    )
    return client, session


DAY_START = datetime(2026, 12, 12, tzinfo=UTC)
DAY_END = datetime(2026, 12, 13, tzinfo=UTC)


def test_get_raw_measurements_sends_metric_and_window() -> None:
    rows = [{"sensorId": "s1", "type": "pm10", "value": "3"}]
    client, session = make_client(rows)

    result = client.get_raw_measurements(metric="pm10", start=DAY_START, end=DAY_END)

    assert result == rows
    call = session.get.call_args
    assert call.args == ("https://example.test/rest/dataRaw",)
    assert call.kwargs["params"] == {
        "type": "pm10",
        "from": "2026-12-12T00:00:00+00:00",
        "to": "2026-12-13T00:00:00+00:00",
    }


def test_get_raw_measurements_returns_empty_list_for_empty_response() -> None:
    client, _ = make_client([])

    assert client.get_raw_measurements(metric="co2", start=DAY_START, end=DAY_END) == []


@pytest.mark.parametrize(
    ("metric", "start", "end", "message"),
    [
        ("", DAY_START, DAY_END, "metric"),
        ("pm10", datetime(2026, 12, 12), DAY_END, "timezone-aware"),
        ("pm10", DAY_START, DAY_START, "after start"),
        ("pm10", DAY_START, DAY_START + timedelta(days=8), "one week"),
    ],
)
def test_get_raw_measurements_validates_arguments(
    metric: str, start: datetime, end: datetime, message: str
) -> None:
    client, session = make_client([])

    with pytest.raises(ValueError, match=message):
        client.get_raw_measurements(metric=metric, start=start, end=end)
    session.get.assert_not_called()


def test_get_raw_measurements_rejects_non_array_response() -> None:
    client, _ = make_client({"unexpected": "object"})

    with pytest.raises(TypeError, match="JSON array"):
        client.get_raw_measurements(metric="pm10", start=DAY_START, end=DAY_END)
