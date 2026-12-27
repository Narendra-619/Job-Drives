"""Configuration loader reading environment variables and .env."""
from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DASHBOARD_DIR = BASE_DIR / "dashboard"

# Load local .env if present (GitHub Actions injects env vars directly)
load_dotenv(BASE_DIR / ".env")

def _get_env(keys: list[str], default: str = "") -> str:
    for key in keys:
        val = os.getenv(key)
        if val is not None and val.strip():
            return val.strip()
    return default


def _get_bool(key: str, default: bool = False) -> bool:
    val = os.getenv(key)
    if val is None or not val.strip():
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None or not val.strip():
        return default
    try:
        return int(val.strip())
    except ValueError:
        return default


# Gemini API config (accepts API_KEY or GEMINI_API_KEY)
GEMINI_API_KEY: str = _get_env(["GEMINI_API_KEY", "API_KEY"], "")
GEMINI_MODEL: str = _get_env(["GEMINI_MODEL"], "gemini-3.5-flash-lite")
GEMINI_MAX_CALLS_PER_RUN: int = _get_int("GEMINI_MAX_CALLS_PER_RUN", 15)

# Student profile
TARGET_BATCH: str = _get_env(["TARGET_BATCH"], "2027")
TARGET_ROLES: list[str] = [
    r.strip()
    for r in _get_env(
        ["TARGET_ROLES"],
        "SDE,Software Engineer,Full Stack,MERN,DevOps,Cloud,Intern,GET,Fresher",
    ).split(",")
    if r.strip()
]

# Telegram config
TELEGRAM_BOT_TOKEN: str = _get_env(["TELEGRAM_BOT_TOKEN"], "")
TELEGRAM_CHAT_ID: str = _get_env(["TELEGRAM_CHAT_ID"], "")
TELEGRAM_DRY_RUN: bool = _get_bool("TELEGRAM_DRY_RUN", default=not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID))

# Dashboard URL
DASHBOARD_URL: str = _get_env(["DASHBOARD_URL"], "")

# HTTP headers for public feeds and ATS APIs
USER_AGENT: str = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)
REQUEST_TIMEOUT: int = _get_int("REQUEST_TIMEOUT", 15)

# Companies CSV (supports either companies.csv or the original exported filename)
DEFAULT_CSV_PATH: Path = (
    BASE_DIR / "companies.csv"
    if (BASE_DIR / "companies.csv").exists()
    else BASE_DIR / "Fresher hiring company tracker - Companies.csv"
)

DATA_DIR.mkdir(parents=True, exist_ok=True)
DASHBOARD_DIR.mkdir(parents=True, exist_ok=True)
