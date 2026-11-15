
import requests
from requests.auth import HTTPBasicAuth
from dotenv import load_dotenv
from pathlib import Path
from collections import Counter
import os
import json

# Project paths
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config" / ".env"
OUTPUT_PATH = PROJECT_ROOT / "data" / "pulse_eco_data24h.json"

# Load credentials
load_dotenv(CONFIG_PATH)

BASE_URL = "https://cluj-napoca.pulse.eco/rest"


def get_measurements():

    username = os.getenv("PULSE_ECO_USERNAME")
    password = os.getenv("PULSE_ECO_PASSWORD")

    if not username or not password:
        raise ValueError("Missing Pulse.eco credentials.")

    response = requests.get(
        f"{BASE_URL}/data24h",
        auth=HTTPBasicAuth(username, password),
        timeout=30
    )

    response.raise_for_status()

    return response.json()


def main():

    try:
        measurements = get_measurements()

        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

        with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
            json.dump(
                measurements,
                file,
                indent=4,
                ensure_ascii=False
            )

        # Count measurements by type
        measurement_types = Counter(
            item.get("type", "unknown")
            for item in measurements
        )

        print("\nPULSE.ECO DATA VALIDATION")
        print("-------------------------")
        print(f"Total measurements: {len(measurements)}")

        print("\nMeasurements by type:")

        for measurement_type, count in measurement_types.items():
            print(f"{measurement_type}: {count}")

        print("\nSample measurements:")

        for item in measurements[:5]:
            print(item)

        print(f"\nData saved to: {OUTPUT_PATH}")

    except (requests.RequestException, ValueError) as error:
        print(f"API request failed: {error}")


if __name__ == "__main__":
    main()
