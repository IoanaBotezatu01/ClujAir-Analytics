
import requests
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUTPUT_PATH = PROJECT_ROOT / "data" / "open_meteo_weather.json"

BASE_URL = "https://archive-api.open-meteo.com/v1/archive"

PARAMS = {
    "latitude": 46.7712,
    "longitude": 23.6236,
    "start_date": "2026-11-14",
    "end_date": "2026-11-15",
    "hourly": [
        "temperature_2m",
        "relative_humidity_2m",
        "precipitation",
        "wind_speed_10m",
        "wind_direction_10m"
    ],
    "timezone": "Europe/Bucharest"
}


def main():

    try:
        response = requests.get(
            BASE_URL,
            params=PARAMS,
            timeout=30
        )

        print("HTTP Status:", response.status_code)

        response.raise_for_status()

        weather = response.json()

        hourly = weather["hourly"]

        print("\nOPEN-METEO API VALIDATION")
        print("------------------------")
        print("Location:", weather["latitude"], weather["longitude"])
        print("Timezone:", weather["timezone"])
        print("Total hourly records:", len(hourly["time"]))

        print("\nAvailable variables:")

        for variable in hourly:
            if variable != "time":
                print(variable, ":", len(hourly[variable]))

        OUTPUT_PATH.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with open(OUTPUT_PATH, "w", encoding="utf-8") as file:
            json.dump(
                weather,
                file,
                indent=4,
                ensure_ascii=False
            )

        print("\nSample weather observations:")

        for i in range(min(3, len(hourly["time"]))):
            print({
                variable: values[i]
                for variable, values in hourly.items()
            })

        print("\nSaved to:", OUTPUT_PATH)

    except requests.RequestException as error:
        print("API request failed:", error)


if __name__ == "__main__":
    main()
