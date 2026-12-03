"""Development fixture CLI for the shared campus dataset."""
import argparse
from datetime import date
from pathlib import Path

from storage.repository import campus_dataset, database_path


def seed(path: Path, base_date: date, reset=False):
    return campus_dataset.initialize(path, base_date, require_new=True, reset=reset)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-date", type=date.fromisoformat, default=campus_dataset.scenario_now().date())
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    print(seed(database_path(), args.base_date, args.reset))
