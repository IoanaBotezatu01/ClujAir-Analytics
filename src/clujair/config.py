"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PULSE_ECO_BASE_URL = "https://cluj-napoca.pulse.eco/rest"
DEFAULT_OPEN_METEO_BASE_URL = "https://archive-api.open-meteo.com/v1/archive"


class ConfigurationError(ValueError):
    """Raised when required application configuration is missing."""


@dataclass(frozen=True, slots=True)
class Settings:
    """Runtime configuration shared by probes and application services."""

    project_root: Path
    data_dir: Path
    pulse_eco_base_url: str
    open_meteo_base_url: str
    pulse_eco_username: str | None
    pulse_eco_password: str | None

    def pulse_credentials(self) -> tuple[str, str]:
        """Return Pulse.eco credentials or fail with an actionable message."""
        if not self.pulse_eco_username or not self.pulse_eco_password:
            raise ConfigurationError(
                "Missing Pulse.eco credentials. Set PULSE_ECO_USERNAME and "
                "PULSE_ECO_PASSWORD in the project-root .env file."
            )
        return self.pulse_eco_username, self.pulse_eco_password


def load_settings(
    env_file: Path | None = None,
    *,
    project_root: Path = PROJECT_ROOT,
) -> Settings:
    """Load settings, using the project-root ``.env`` file by default."""
    root = project_root.resolve()
    load_dotenv(dotenv_path=env_file or root / ".env", override=False)

    return Settings(
        project_root=root,
        data_dir=Path(os.getenv("CLUJAIR_DATA_DIR", str(root / "data"))).resolve(),
        pulse_eco_base_url=os.getenv(
            "PULSE_ECO_BASE_URL", DEFAULT_PULSE_ECO_BASE_URL
        ).rstrip("/"),
        open_meteo_base_url=os.getenv(
            "OPEN_METEO_BASE_URL", DEFAULT_OPEN_METEO_BASE_URL
        ).rstrip("/"),
        pulse_eco_username=os.getenv("PULSE_ECO_USERNAME"),
        pulse_eco_password=os.getenv("PULSE_ECO_PASSWORD"),
    )
