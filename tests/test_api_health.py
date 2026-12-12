from clujair.api.app import liveness, readiness


def test_liveness() -> None:
    assert liveness() == {"status": "ok"}


def test_readiness_identifies_infrastructure_stage() -> None:
    assert readiness() == {"status": "ready", "stage": "infrastructure"}
