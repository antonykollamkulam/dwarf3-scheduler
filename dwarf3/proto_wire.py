"""Zero-dependency Protobuf wire codec for DWARF 3 WsPacket & MODULE_SHOOTING_SCHEDULE (Module 13).

Matches exact field numbers and wire types from base.proto and shooting_schedule.proto
(hardware-verified on DWARF 3 V3 firmware).
"""
from __future__ import annotations

import json
import time
import uuid
from typing import Any

# Protocol constants (DWARF 3 V3 firmware)
WS_MAJOR_VERSION = 1
WS_MINOR_VERSION = 20
WS_ENVELOPE_DEVICE_ID = 4  # V3 envelope device_id for DWARF 3 / Mini
DEFAULT_DWARF3_MODEL_ID = 2  # Device model ID in ShootingScheduleMsg for DWARF 3
MODULE_SHOOTING_SCHEDULE = 13

TYPE_REQUEST = 0
TYPE_REPLY = 1
TYPE_NOTIFY = 2
TYPE_RESPONSE = 3

CMD_SYNC_SHOOTING_SCHEDULE = 16100
CMD_CANCEL_SHOOTING_SCHEDULE = 16101
CMD_GET_ALL_SHOOTING_SCHEDULE = 16102
CMD_GET_SHOOTING_SCHEDULE_BY_ID = 16103
CMD_REPLACE_SHOOTING_SCHEDULE = 16105
CMD_DELETE_SHOOTING_SCHEDULE = 16108

SCHEDULE_STATE_LABELS = {
    0: "Initialized",
    1: "Planned",
    2: "Shooting",
    3: "Completed",
    4: "Expired",
}

TASK_STATE_LABELS = {
    0: "Pending",
    1: "Shooting",
    2: "Success",
    3: "Failed",
    4: "Interrupted",
}


# ---------------------------------------------------------------------------
# Low-level Protobuf wire primitives (proto3)
# ---------------------------------------------------------------------------

def _encode_varint(val: int) -> bytes:
    """Encode signed/unsigned integer as protobuf varint (64-bit two's complement for negatives)."""
    if val < 0:
        val = (1 << 64) + val
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    raise ValueError("Truncated varint in protobuf buffer")


def _to_signed_int32(u: int) -> int:
    u &= 0xFFFFFFFF
    return u - 0x100000000 if u >= 0x80000000 else u


def _to_signed_int64(u: int) -> int:
    u &= 0xFFFFFFFFFFFFFFFF
    return u - 0x10000000000000000 if u >= 0x8000000000000000 else u


def _tag(field_no: int, wire_type: int) -> bytes:
    return _encode_varint((field_no << 3) | wire_type)


def _field_varint(field_no: int, val: int | bool | None, *, force: bool = False) -> bytes:
    if val is None:
        return b""
    ival = int(val)
    if ival == 0 and not force:
        return b""
    return _tag(field_no, 0) + _encode_varint(ival)


def _field_bytes(field_no: int, data: bytes | None, *, force: bool = False) -> bytes:
    if not data and not force:
        return b""
    b = data or b""
    return _tag(field_no, 2) + _encode_varint(len(b)) + b


def _field_str(field_no: int, s: str | None) -> bytes:
    if not s:
        return b""
    return _field_bytes(field_no, s.encode("utf-8"))


def _parse_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    """Parse raw protobuf bytes into list of (field_no, wire_type, value)."""
    fields: list[tuple[int, int, Any]] = []
    pos = 0
    n = len(buf)
    while pos < n:
        key, pos = _decode_varint(buf, pos)
        field_no = key >> 3
        wire_type = key & 0x7
        if wire_type == 0:
            val, pos = _decode_varint(buf, pos)
            fields.append((field_no, 0, val))
        elif wire_type == 1:
            fields.append((field_no, 1, buf[pos:pos + 8]))
            pos += 8
        elif wire_type == 2:
            length, pos = _decode_varint(buf, pos)
            fields.append((field_no, 2, buf[pos:pos + length]))
            pos += length
        elif wire_type == 5:
            fields.append((field_no, 5, buf[pos:pos + 4]))
            pos += 4
        else:
            raise ValueError(f"Unsupported protobuf wire type {wire_type}")
    return fields


# ---------------------------------------------------------------------------
# WsPacket (base.proto)
# ---------------------------------------------------------------------------

def encode_ws_packet(
    *,
    cmd: int,
    data: bytes,
    module_id: int = MODULE_SHOOTING_SCHEDULE,
    type_id: int = TYPE_REQUEST,
    client_id: str = "0000DAF2-0000-1000-8000-00805F9B34FB",
    device_id: int = WS_ENVELOPE_DEVICE_ID,
    major_version: int = WS_MAJOR_VERSION,
    minor_version: int = WS_MINOR_VERSION,
) -> bytes:
    return b"".join([
        _field_varint(1, major_version),
        _field_varint(2, minor_version),
        _field_varint(3, device_id),
        _field_varint(4, module_id),
        _field_varint(5, cmd),
        _field_varint(6, type_id),
        _field_bytes(7, data),
        _field_str(8, client_id),
    ])


def decode_ws_packet(buf: bytes) -> dict[str, Any]:
    pkt: dict[str, Any] = {
        "major_version": 0,
        "minor_version": 0,
        "device_id": 0,
        "module_id": 0,
        "cmd": 0,
        "type": 0,
        "data": b"",
        "client_id": "",
    }
    for fno, wt, val in _parse_fields(buf):
        if fno == 1 and wt == 0:
            pkt["major_version"] = val
        elif fno == 2 and wt == 0:
            pkt["minor_version"] = val
        elif fno == 3 and wt == 0:
            pkt["device_id"] = val
        elif fno == 4 and wt == 0:
            pkt["module_id"] = val
        elif fno == 5 and wt == 0:
            pkt["cmd"] = val
        elif fno == 6 and wt == 0:
            pkt["type"] = val
        elif fno == 7 and wt == 2:
            pkt["data"] = val
        elif fno == 8 and wt == 2:
            pkt["client_id"] = val.decode("utf-8", errors="replace")
    return pkt


# ---------------------------------------------------------------------------
# ShootingTaskMsg & ShootingScheduleMsg (shooting_schedule.proto)
# ---------------------------------------------------------------------------

def snap_minute_window(start_s: int, end_s: int) -> tuple[int, int]:
    """Snap timestamps to whole :00 minutes (DWARF 3 rejects non-minute windows with -16301)."""
    s = int(start_s) - (int(start_s) % 60)
    e = int(end_s) - (int(end_s) % 60)
    if e <= s:
        e = s + 60
    return s, e


def generate_dwarf_ids(n_tasks: int) -> tuple[str, list[str]]:
    """Official DWARFLAB schedule & task ID format: '<uuid><ms>.Android' and '<uuid><ms+1+i>'."""
    raw = str(uuid.uuid4())
    ts_ms = int(time.time() * 1000)
    schedule_id = f"{raw}{ts_ms}.Android"
    task_ids = [f"{raw}{ts_ms + 1 + i}" for i in range(n_tasks)]
    return schedule_id, task_ids


def encode_shooting_task(task: dict[str, Any]) -> bytes:
    params_str = task["params"] if isinstance(task.get("params"), str) else json.dumps(task.get("params") or {}, ensure_ascii=False)
    return b"".join([
        _field_str(1, task.get("schedule_id", "")),
        _field_str(2, params_str),
        _field_varint(3, task.get("state", 0)),
        _field_varint(4, task.get("code", 0)),
        _field_varint(5, task.get("created_time", 0)),
        _field_varint(6, task.get("updated_time", 0)),
        _field_str(7, task.get("schedule_task_id", "")),
        _field_varint(8, task.get("param_mode", 0)),
        _field_varint(9, task.get("param_version", 1)),
        _field_varint(10, task.get("create_from", 2)),
    ])


def decode_shooting_task(buf: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schedule_id": "",
        "params": {},
        "params_raw": "",
        "state": 0,
        "state_label": TASK_STATE_LABELS[0],
        "code": 0,
        "created_time": 0,
        "updated_time": 0,
        "schedule_task_id": "",
        "param_mode": 0,
        "param_version": 1,
        "create_from": 0,
    }
    for fno, wt, val in _parse_fields(buf):
        if fno == 1 and wt == 2:
            out["schedule_id"] = val.decode("utf-8", errors="replace")
        elif fno == 2 and wt == 2:
            raw = val.decode("utf-8", errors="replace")
            out["params_raw"] = raw
            try:
                out["params"] = json.loads(raw)
            except Exception:
                out["params"] = {}
        elif fno == 3 and wt == 0:
            st = _to_signed_int32(val)
            out["state"] = st
            out["state_label"] = TASK_STATE_LABELS.get(st, str(st))
        elif fno == 4 and wt == 0:
            out["code"] = _to_signed_int32(val)
        elif fno == 5 and wt == 0:
            out["created_time"] = _to_signed_int64(val)
        elif fno == 6 and wt == 0:
            out["updated_time"] = _to_signed_int64(val)
        elif fno == 7 and wt == 2:
            out["schedule_task_id"] = val.decode("utf-8", errors="replace")
        elif fno == 8 and wt == 0:
            out["param_mode"] = _to_signed_int32(val)
        elif fno == 9 and wt == 0:
            out["param_version"] = _to_signed_int32(val)
        elif fno == 10 and wt == 0:
            out["create_from"] = _to_signed_int32(val)
    return out


def encode_shooting_schedule(sched: dict[str, Any]) -> bytes:
    params_str = sched["params"] if isinstance(sched.get("params"), str) else json.dumps(sched.get("params") or {}, ensure_ascii=False)
    parts = [
        _field_str(1, sched.get("schedule_id", "")),
        _field_str(2, sched.get("schedule_name", "")),
        _field_varint(3, sched.get("device_id", DEFAULT_DWARF3_MODEL_ID)),
        _field_str(4, sched.get("mac_address", "")),
        _field_varint(5, sched.get("start_time", 0)),
        _field_varint(6, sched.get("end_time", 0)),
        _field_varint(7, sched.get("result", 0)),
        _field_varint(8, sched.get("created_time", 0)),
        _field_varint(9, sched.get("updated_time", 0)),
        _field_varint(10, sched.get("state", 1)),
        _field_varint(11, sched.get("lock", 0)),
        _field_str(12, sched.get("password", "")),
    ]
    for tk in sched.get("shooting_tasks", []):
        parts.append(_field_bytes(13, encode_shooting_task(tk)))
    parts.extend([
        _field_varint(14, sched.get("param_mode", 0)),
        _field_varint(15, sched.get("param_version", 1)),
        _field_str(16, params_str),
        _field_varint(17, sched.get("schedule_time", 0)),
        _field_varint(18, sched.get("sync_state", 0)),
    ])
    return b"".join(parts)


def decode_shooting_schedule(buf: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {
        "schedule_id": "",
        "schedule_name": "",
        "device_id": 0,
        "mac_address": "",
        "start_time": 0,
        "end_time": 0,
        "result": 0,
        "created_time": 0,
        "updated_time": 0,
        "state": 0,
        "state_label": SCHEDULE_STATE_LABELS[0],
        "lock": 0,
        "password": "",
        "shooting_tasks": [],
        "param_mode": 0,
        "param_version": 1,
        "params": {},
        "schedule_time": 0,
        "sync_state": 0,
    }
    for fno, wt, val in _parse_fields(buf):
        if fno == 1 and wt == 2:
            out["schedule_id"] = val.decode("utf-8", errors="replace")
        elif fno == 2 and wt == 2:
            out["schedule_name"] = val.decode("utf-8", errors="replace")
        elif fno == 3 and wt == 0:
            out["device_id"] = _to_signed_int32(val)
        elif fno == 4 and wt == 2:
            out["mac_address"] = val.decode("utf-8", errors="replace")
        elif fno == 5 and wt == 0:
            out["start_time"] = _to_signed_int64(val)
        elif fno == 6 and wt == 0:
            out["end_time"] = _to_signed_int64(val)
        elif fno == 7 and wt == 0:
            out["result"] = _to_signed_int32(val)
        elif fno == 8 and wt == 0:
            out["created_time"] = _to_signed_int64(val)
        elif fno == 9 and wt == 0:
            out["updated_time"] = _to_signed_int64(val)
        elif fno == 10 and wt == 0:
            st = _to_signed_int32(val)
            out["state"] = st
            out["state_label"] = SCHEDULE_STATE_LABELS.get(st, str(st))
        elif fno == 11 and wt == 0:
            out["lock"] = _to_signed_int32(val)
        elif fno == 12 and wt == 2:
            out["password"] = val.decode("utf-8", errors="replace")
        elif fno == 13 and wt == 2:
            out["shooting_tasks"].append(decode_shooting_task(val))
        elif fno == 14 and wt == 0:
            out["param_mode"] = _to_signed_int32(val)
        elif fno == 15 and wt == 0:
            out["param_version"] = _to_signed_int32(val)
        elif fno == 16 and wt == 2:
            raw = val.decode("utf-8", errors="replace")
            try:
                out["params"] = json.loads(raw)
            except Exception:
                out["params"] = {}
        elif fno == 17 and wt == 0:
            out["schedule_time"] = _to_signed_int64(val)
        elif fno == 18 and wt == 0:
            out["sync_state"] = _to_signed_int32(val)
    return out


# ---------------------------------------------------------------------------
# Request / Response wrappers
# ---------------------------------------------------------------------------

def encode_req_sync_schedule(sched: dict[str, Any]) -> bytes:
    return _field_bytes(1, encode_shooting_schedule(sched), force=True)


def decode_res_sync_schedule(buf: bytes) -> dict[str, Any]:
    res: dict[str, Any] = {
        "shooting_schedule": None,
        "time_conflict_schedule_ids": [],
        "code": 0,
        "can_replace": False,
    }
    for fno, wt, val in _parse_fields(buf):
        if fno == 1 and wt == 2:
            res["shooting_schedule"] = decode_shooting_schedule(val)
        elif fno == 2 and wt == 2:
            res["time_conflict_schedule_ids"].append(val.decode("utf-8", errors="replace"))
        elif fno == 3 and wt == 0:
            res["code"] = _to_signed_int32(val)
        elif fno == 4 and wt == 0:
            res["can_replace"] = bool(val)
    return res


def encode_res_sync_schedule(
    sched: dict[str, Any] | None = None,
    conflict_ids: list[str] | None = None,
    code: int = 0,
    can_replace: bool = False,
) -> bytes:
    parts = []
    if sched is not None:
        parts.append(_field_bytes(1, encode_shooting_schedule(sched)))
    for cid in conflict_ids or []:
        parts.append(_field_str(2, cid))
    parts.append(_field_varint(3, code))
    parts.append(_field_varint(4, 1 if can_replace else 0))
    return b"".join(parts)


def encode_req_get_all_schedules() -> bytes:
    return b""


def decode_res_get_all_schedules(buf: bytes) -> dict[str, Any]:
    res: dict[str, Any] = {"shooting_schedules": [], "code": 0}
    for fno, wt, val in _parse_fields(buf):
        if fno == 1 and wt == 2:
            res["shooting_schedules"].append(decode_shooting_schedule(val))
        elif fno == 2 and wt == 0:
            res["code"] = _to_signed_int32(val)
    return res


def encode_res_get_all_schedules(schedules: list[dict[str, Any]], code: int = 0) -> bytes:
    parts = [_field_bytes(1, encode_shooting_schedule(s)) for s in schedules]
    parts.append(_field_varint(2, code))
    return b"".join(parts)


def encode_req_id_password(schedule_id: str, password: str = "") -> bytes:
    return _field_str(1, schedule_id) + _field_str(2, password)


def decode_req_id_password(buf: bytes) -> dict[str, str]:
    out = {"id": "", "password": ""}
    for fno, wt, val in _parse_fields(buf):
        if fno == 1 and wt == 2:
            out["id"] = val.decode("utf-8", errors="replace")
        elif fno == 2 and wt == 2:
            out["password"] = val.decode("utf-8", errors="replace")
    return out


def decode_res_id_code(buf: bytes) -> dict[str, Any]:
    out: dict[str, Any] = {"id": "", "code": 0}
    for fno, wt, val in _parse_fields(buf):
        if fno == 1 and wt == 2:
            out["id"] = val.decode("utf-8", errors="replace")
        elif fno == 2 and wt == 0:
            out["code"] = _to_signed_int32(val)
    return out


def encode_res_id_code(schedule_id: str, code: int = 0) -> bytes:
    return _field_str(1, schedule_id) + _field_varint(2, code)
