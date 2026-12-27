"""Simple JSON file storage helpers with atomic writes."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from src.config import DATA_DIR

DRIVES_FILE = DATA_DIR / "drives.json"
NEWS_FILE = DATA_DIR / "news.json"
JOBS_FILE = DATA_DIR / "jobs.json"
JOBS_CACHE_FILE = DATA_DIR / "jobs_llm_cache.json"
ALERTS_SENT_FILE = DATA_DIR / "alerts_sent.json"
RUN_LOG_FILE = DATA_DIR / "run_log.json"
UNCONFIRMED_FILE = DATA_DIR / "unconfirmed_companies.json"
VERIFIED_COMPANIES_FILE = DATA_DIR / "verified_companies.json"


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return default


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def append_run_log(entry: dict[str, Any], max_entries: int = 50) -> None:
    logs = load_json(RUN_LOG_FILE, [])
    if not isinstance(logs, list):
        logs = []
    logs.append(entry)
    logs = logs[-max_entries:]
    save_json(RUN_LOG_FILE, logs)
