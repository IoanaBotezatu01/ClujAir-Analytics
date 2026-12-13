from pathlib import Path

import pytest

from clujair.config import ConfigurationError, load_settings


def test_load_settings_uses_project_root_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PULSE_ECO_USERNAME", raising=False)
    monkeypatch.delenv("PULSE_ECO_PASSWORD", raising=False)
    (tmp_path / ".env").write_text(
        "PULSE_ECO_USERNAME=test-user\nPULSE_ECO_PASSWORD=test-password\n",
        encoding="utf-8",
    )

    settings = load_settings(project_root=tmp_path)

    assert settings.project_root == tmp_path.resolve()
    assert settings.data_dir == (tmp_path / "data").resolve()
    assert settings.pulse_credentials() == ("test-user", "test-password")


def test_missing_pulse_credentials_fail_when_requested(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PULSE_ECO_USERNAME", raising=False)
    monkeypatch.delenv("PULSE_ECO_PASSWORD", raising=False)

    settings = load_settings(env_file=tmp_path / "missing.env", project_root=tmp_path)

    with pytest.raises(ConfigurationError, match="Missing Pulse.eco credentials"):
        settings.pulse_credentials()


def test_minio_settings_default_to_the_local_host_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("MINIO_HOST_ENDPOINT", "MINIO_ROOT_USER", "MINIO_ROOT_PASSWORD", "MINIO_BUCKET"):
        monkeypatch.delenv(name, raising=False)

    settings = load_settings(env_file=tmp_path / "missing.env", project_root=tmp_path)

    assert settings.minio_endpoint == "http://localhost:9000"
    assert settings.minio_bucket == "clujair-data"
    assert "clujair-local-secret" not in repr(settings)


def test_minio_host_endpoint_is_read_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MINIO_HOST_ENDPOINT", "http://example.test:9000/")

    settings = load_settings(env_file=tmp_path / "missing.env", project_root=tmp_path)

    assert settings.minio_endpoint == "http://example.test:9000"
