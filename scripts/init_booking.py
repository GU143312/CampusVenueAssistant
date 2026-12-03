"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.
Create a separate, repeat-safe booking fixture; never reset an existing database.
"""
import argparse
from datetime import date

from domain.booking_service import BookingService
from scripts.seed import seed
from storage.repository import database_path


def initialize(base_date):
    path = database_path()
    if not path.exists():
        seed(path, base_date)
    BookingService(path).initialize()
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-date", type=date.fromisoformat, required=True)
    print(initialize(parser.parse_args().base_date))
