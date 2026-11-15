
import requests
from requests.auth import HTTPBasicAuth
from dotenv import load_dotenv
from pathlib import Path
import os
import json

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config" / ".env"
OUTPUT_PATH = PROJECT_ROOT / "data" / "pulse_eco_sensors.json"

load_dotenv(CONFIG_PATH)

BASE_URL = "https://cluj-napoca.pulse.eco/rest"


def get_sensors():
    username = os.getenv("PULSE_ECO_USERNAME")
    password = os.getenv("PULSE_ECO_PASSWORD")

    if not username or not password:
        raise ValueError("Missing Pulse.eco credentials.")

    response = requests.get(
        f"{BASE_URL}/sensor",
        auth=HTTPBasicAuth(username, password),
        timeout=20
    )

    response.raise_for_status()
    return response.json()


def main():
    try:
        sensors = get_sensors()

        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

        with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
            json.dump(sensors, file, indent=4, ensure_ascii=False)

        active = sum(
            sensor.get("status") == "ACTIVE"
            for sensor in sensors
        )

        print(f"Total sensors: {len(sensors)}")
        print(f"Active sensors: {active}")
        print(f"Other statuses: {len(sensors) - active}")
        print(f"Saved to: {OUTPUT_PATH}")

    except (requests.RequestException, ValueError) as error:
        print(f"Error: {error}")


if __name__ == "__main__":
    main()
