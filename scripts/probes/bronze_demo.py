"""Write one cached /dataRaw response into the Bronze bucket and show write-once behaviour."""

from __future__ import annotations

import json

import _project  # noqa: F401

from clujair.config import load_settings
from clujair.ingestion.bronze import BronzeStore

SOURCE_NAME = "dataRaw_2026-12-12_pm10.json"
DEMO_KEY = "bronze/_demo/pulse_measurements_pm10_2026-12-12.json"


def main() -> None:
    settings = load_settings()
    rows = json.loads((settings.data_dir / "probes" / SOURCE_NAME).read_text(encoding="utf-8"))
    store = BronzeStore.from_settings(settings)

    written = store.put_json(DEMO_KEY, rows, metadata={"row_count": str(len(rows))})
    print(f"bucket: {settings.minio_bucket}")
    print(f"key:    {DEMO_KEY}")
    print(f"result: {'written' if written else 'already exists, left untouched'}")
    print(f"rows read back: {len(store.get_json(DEMO_KEY))}")
    print(f"keys under bronze/_demo/: {store.list_keys('bronze/_demo/')}")


if __name__ == "__main__":
    main()
