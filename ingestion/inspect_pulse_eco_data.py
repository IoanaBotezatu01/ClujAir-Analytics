
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = PROJECT_ROOT / "data" / "pulse_eco_data24h.json"


def main():

    with open(DATA_PATH, "r", encoding="utf-8") as file:
        measurements = json.load(file)

    print("TOTAL RECORDS:", len(measurements))

    if not measurements:
        print("No measurements available.")
        return

    print("\nAVAILABLE FIELDS:")
    print(list(measurements[0].keys()))
    
    print("\nMISSING VALUES:")

    fields = measurements[0].keys()

    for field in fields:
        missing = sum(
            item.get(field) is None
            or item.get(field) == ""
            for item in measurements
        )

        print(f"{field}: {missing}")


if __name__ == "__main__":
    main()
