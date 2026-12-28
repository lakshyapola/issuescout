"""Read settings from the .env file."""

import os
from pathlib import Path

from dotenv import load_dotenv


def get_setting(name):
    """Return a setting, or "" if it is missing. Never print the result."""
    load_dotenv(Path(__file__).with_name(".env"))
    return os.getenv(name, "").strip()
