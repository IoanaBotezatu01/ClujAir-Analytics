from pathlib import Path

import pytest

from clujair import cli
from clujair.config import load_settings


def test_backfill_requires_a_positive_day_count() -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["backfill", "--days", "0"])

    assert error.value.code == 2


def test_backfill_reports_missing_credentials_before_touching_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("PULSE_ECO_USERNAME", raising=False)
    monkeypatch.delenv("PULSE_ECO_PASSWORD", raising=False)
    settings = load_settings(env_file=tmp_path / "missing.env", project_root=tmp_path)
    monkeypatch.setattr(cli, "load_settings", lambda: settings)

    code = cli.main(["backfill", "--days", "1"])

    assert code == 2
    assert "Missing Pulse.eco credentials" in capsys.readouterr().err
