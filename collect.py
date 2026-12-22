#!/usr/bin/env python3

import csv
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://api.sharpapi.io/api/v1/odds"
ROOT = Path(__file__).resolve().parent
LIMIT = os.getenv("SHARPAPI_LIMIT", "5")


def utc_now():
    return datetime.now(timezone.utc)


def flatten(value, prefix=""):
    """Flatten JSON values into path/value pairs for change tracking."""
    items = {}
    if isinstance(value, dict):
        for key in sorted(value):
            path = f"{prefix}.{key}" if prefix else str(key)
            items.update(flatten(value[key], path))
    elif isinstance(value, list):
        if not value:
            items[prefix] = "[]"
        for index, item in enumerate(value):
            path = f"{prefix}[{index}]"
            items.update(flatten(item, path))
    else:
        items[prefix or "$"] = value
    return items


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def get_previous_snapshot():
    path = ROOT / "latest.json"
    if not path.exists():
        return None
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
        return snapshot.get("data", snapshot)
    except (json.JSONDecodeError, OSError):
        return None


def update_history(previous, current, timestamp):
    now = timestamp
    history_dir = ROOT / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    csv_path = history_dir / f"{now.strftime('%Y-%m-%d')}.csv"

    previous_values = flatten(previous) if previous is not None else {}
    current_values = flatten(current)
    changes = []

    for path in sorted(set(previous_values) | set(current_values)):
        old = previous_values.get(path, "")
        new = current_values.get(path, "")
        if old != new:
            changes.append((now.isoformat(timespec="seconds"), path, old, new))

    if not changes:
        return 0

    write_header = not csv_path.exists()
    with csv_path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if write_header:
            writer.writerow(["timestamp", "path", "previous", "current"])
        writer.writerows(changes)
    return len(changes)


def main():
    key = os.getenv("SHARPAPI_KEY")
    if not key:
        status = {
            "ok": False,
            "error": "SHARPAPI_KEY is not set",
            "collected_at": utc_now().isoformat(timespec="seconds"),
        }
        write_json(ROOT / "status.json", status)
        print(status["error"], file=sys.stderr)
        return 1

    timestamp = utc_now()
    query = urlencode({"limit": LIMIT})
    request = Request(
        f"{API_URL}?{query}",
        headers={
            "X-API-Key": key,
            "Accept": "application/json",
            "User-Agent": "unitlab-data/1.0",
        },
        method="GET",
    )

    try:
        with urlopen(request, timeout=30) as response:
            raw_body = response.read()
            content_type = response.headers.get("Content-Type", "")
    except HTTPError as exc:
        status = {
            "ok": False,
            "error": f"SharpAPI returned HTTP {exc.code}",
            "collected_at": timestamp.isoformat(timespec="seconds"),
        }
        write_json(ROOT / "status.json", status)
        print(status["error"], file=sys.stderr)
        return 1
    except (URLError, TimeoutError) as exc:
        status = {
            "ok": False,
            "error": f"Could not reach SharpAPI: {exc}",
            "collected_at": timestamp.isoformat(timespec="seconds"),
        }
        write_json(ROOT / "status.json", status)
        print(status["error"], file=sys.stderr)
        return 1

    try:
        data = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        status = {
            "ok": False,
            "error": f"SharpAPI returned invalid JSON: {exc}",
            "collected_at": timestamp.isoformat(timespec="seconds"),
        }
        write_json(ROOT / "status.json", status)
        print(status["error"], file=sys.stderr)
        return 1

    previous = get_previous_snapshot()
    if isinstance(data, dict) and "data" in data:
        current = data["data"]
    else:
        current = data

    (ROOT / "sharpapi_raw.json").write_bytes(raw_body)
    latest = {
        "collected_at": timestamp.isoformat(timespec="seconds"),
        "data": data,
    }
    write_json(ROOT / "latest.json", latest)

    change_count = update_history(previous, current, timestamp)
    status = {
        "ok": True,
        "error": None,
        "collected_at": timestamp.isoformat(timespec="seconds"),
        "http_content_type": content_type,
        "changes": change_count,
    }
    write_json(ROOT / "status.json", status)
    print(f"Collected odds: {change_count} changed values")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
