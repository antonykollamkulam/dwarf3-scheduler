"""Local JSON persistence for settings and offline/deferred pending schedules."""
from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

DEFAULT_STATE_DIR = Path(__file__).resolve().parent.parent / "state"

DEFAULT_SETTINGS: dict[str, Any] = {
    "dwarf_ip": "192.168.88.1",
    "ws_port": 9900,
    "http_port": 8082,
    "client_id": "0000DAF2-0000-1000-8000-00805F9B34FB",
    "device_id": 2,  # DWARF 3 raw model id
    "simulator_mode": False,
    "latitude": 12.9716,
    "longitude": 77.5946,
    "city_name": "Bengaluru",
    "timezone": "Asia/Kolkata",
    "mount_mode": "alt_az",  # alt_az (15s default) or eq (30s default)
    "min_alt_deg": 25.0,
    "night_vision": False,
}


class LocalStore:
    def __init__(self, state_dir: Path | None = None):
        self.state_dir = state_dir or DEFAULT_STATE_DIR
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = self.state_dir / "settings.json"
        self.queue_path = self.state_dir / "pending_queue.json"
        self.sim_path = self.state_dir / "simulator_schedules.json"

    def load_settings(self) -> dict[str, Any]:
        settings = dict(DEFAULT_SETTINGS)
        if self.settings_path.exists():
            try:
                saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
                settings.update(saved)
            except Exception:
                pass
        return settings

    def save_settings(self, updates: dict[str, Any]) -> dict[str, Any]:
        current = self.load_settings()
        current.update({k: v for k, v in updates.items() if k in DEFAULT_SETTINGS})
        self.settings_path.write_text(json.dumps(current, indent=2), encoding="utf-8")
        return current

    # --- Offline / Deferred Sync Queue ---
    def load_queue(self) -> list[dict[str, Any]]:
        if not self.queue_path.exists():
            return []
        try:
            data = json.loads(self.queue_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def save_queue(self, items: list[dict[str, Any]]) -> None:
        self.queue_path.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def enqueue_schedule(self, schedule_payload: dict[str, Any], reason: str = "Queued offline") -> dict[str, Any]:
        items = self.load_queue()
        entry = {
            "queue_id": str(uuid.uuid4())[:8],
            "created_at": int(time.time()),
            "reason": reason,
            "schedule_name": schedule_payload.get("schedule_name") or "Tonight's Plan",
            "start_epoch": schedule_payload.get("start_time", 0),
            "end_epoch": schedule_payload.get("end_time", 0),
            "tasks": schedule_payload.get("tasks") or [],
            "wire_schedule": schedule_payload.get("wire_schedule"),
            "status": "pending",
            "last_error": None,
        }
        items.insert(0, entry)
        self.save_queue(items)
        return entry

    def remove_queued(self, queue_id: str) -> bool:
        items = self.load_queue()
        new_items = [x for x in items if x.get("queue_id") != queue_id]
        if len(new_items) == len(items):
            return False
        self.save_queue(new_items)
        return True

    # --- Simulator Schedule Storage ---
    def load_sim_schedules(self) -> list[dict[str, Any]]:
        if not self.sim_path.exists():
            return []
        try:
            data = json.loads(self.sim_path.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    def save_sim_schedules(self, schedules: list[dict[str, Any]]) -> None:
        self.sim_path.write_text(json.dumps(schedules, indent=2), encoding="utf-8")
