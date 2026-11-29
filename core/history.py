"""Session history, stored as JSON in ~/.artale-tracker/history.json."""

import json
import logging

from config.settings import CONFIG_DIR

logger = logging.getLogger(__name__)
HISTORY_FILE = CONFIG_DIR / "history.json"


def load() -> list[dict]:
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except (OSError, json.JSONDecodeError) as e:
        logger.error("Failed to read history: %s", e)
        return []


def _save(records: list[dict]):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=1)
    tmp.replace(HISTORY_FILE)


def append(record: dict):
    records = load()
    records.append(record)
    _save(records)


def delete(starts: set[float]):
    """Delete the records whose start timestamps are given."""
    _save([r for r in load() if r.get("start") not in starts])


def update_note(start: float, note: str):
    records = load()
    for r in records:
        if r.get("start") == start:
            r["note"] = note
    _save(records)


def upsert(record: dict):
    """Save a session record. A session saved again (存檔 several times, then 停止/重置)
    updates its existing row, matched by start time, instead of adding a duplicate.
    A note typed in the records window is kept."""
    records = load()
    for i, r in enumerate(records):
        if r.get("start") == record.get("start"):
            if r.get("note") and not record.get("note"):
                record = dict(record, note=r["note"])
            records[i] = record
            break
    else:
        records.append(record)
    _save(records)
