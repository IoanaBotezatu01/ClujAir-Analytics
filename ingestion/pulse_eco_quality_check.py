
import json
from pathlib import Path
from datetime import datetime
from collections import Counter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = PROJECT_ROOT / "data" / "pulse_eco_data24h.json"


def main():

    with open(DATA_PATH, "r", encoding="utf-8") as file:
        measurements = json.load(file)

    print("PULSE.ECO DATA QUALITY REPORT")
    print("=" * 35)

    # 1. Check duplicates
    keys = [
        (
            item["sensorId"],
            item["stamp"],
            item["type"]
        )
        for item in measurements
    ]

    duplicates = len(keys) - len(set(keys))

    print(f"\nTotal records: {len(measurements)}")
    print(f"Duplicate measurements: {duplicates}")

    # 2. Check timestamps
    timestamps = []

    for item in measurements:
        try:
            timestamp = datetime.fromisoformat(item["stamp"])
            timestamps.append(timestamp)
        except ValueError:
            pass

    print(f"\nValid timestamps: {len(timestamps)}")
    print(f"Invalid timestamps: {len(measurements) - len(timestamps)}")

    if timestamps:
        print("Oldest measurement:", min(timestamps))
        print("Newest measurement:", max(timestamps))

    # 3. Check numerical values
    invalid_values = Counter()

    for item in measurements:
        try:
            float(item["value"])
        except (ValueError, TypeError):
            invalid_values[item["type"]] += 1

    print("\nInvalid numerical values:")

    if invalid_values:
        for measurement_type, count in invalid_values.items():
            print(f"{measurement_type}: {count}")
    else:
        print("None")

    # 4. Count sensors
    unique_sensors = set(
        item["sensorId"] for item in measurements
    )

    print(f"\nUnique sensors: {len(unique_sensors)}")


if __name__ == "__main__":
    main()
