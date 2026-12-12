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
