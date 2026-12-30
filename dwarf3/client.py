"""Async DWARF 3 WebSocket (:9900) + HTTP (:8082) client with built-in Simulator Mode."""
from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import httpx
import websockets

from dwarf3.proto_wire import (
    CMD_CANCEL_SHOOTING_SCHEDULE,
    CMD_DELETE_SHOOTING_SCHEDULE,
    CMD_GET_ALL_SHOOTING_SCHEDULE,
    CMD_REPLACE_SHOOTING_SCHEDULE,
    CMD_SYNC_SHOOTING_SCHEDULE,
    DEFAULT_DWARF3_MODEL_ID,
    MODULE_SHOOTING_SCHEDULE,
    TYPE_REQUEST,
    decode_res_get_all_schedules,
    decode_res_id_code,
    decode_res_sync_schedule,
    decode_ws_packet,
    encode_req_get_all_schedules,
    encode_req_id_password,
    encode_req_sync_schedule,
    encode_shooting_schedule,
    encode_ws_packet,
    generate_dwarf_ids,
    snap_minute_window,
)
from dwarf3.storage import LocalStore
from dwarf3.tables import (
    SCHEDULE_ERROR_CODES,
    normalize_filter,
    normalize_gain,
    normalize_shutter,
)

# DWARF 3 firmware rejects native schedules starting more than 12 hours in the future (-16308)
MAX_ADVANCE_SYNC_SECONDS = 12 * 3600


def build_wire_schedule(
    *,
    schedule_name: str,
    tasks: list[dict[str, Any]],
    latitude: float,
    longitude: float,
    city_name: str = "",
    device_id: int = DEFAULT_DWARF3_MODEL_ID,
    mac_address: str = "",
    schedule_id: str | None = None,
) -> dict[str, Any]:
    """Assemble a hardware-verified ShootingScheduleMsg dict ready for protobuf encoding."""
    if not tasks:
        raise ValueError("Schedule must contain at least one target task.")

    gen_sched_id, task_ids = generate_dwarf_ids(len(tasks))
    sched_id = schedule_id or gen_sched_id
    now_s = int(time.time())

    wire_tasks: list[dict[str, Any]] = []
    starts: list[int] = []
    ends: list[int] = []

    for idx, tk in enumerate(tasks):
        ra_h = tk.get("ra_hours")
        dec_d = tk.get("dec_deg")
        if ra_h is None or dec_d is None:
            raise ValueError(f"Task '{tk.get('name')}' is missing RA/Dec coordinates.")

        s_ep, e_ep = snap_minute_window(int(tk["start_epoch"]), int(tk["end_epoch"]))
        starts.append(s_ep)
        ends.append(e_ep)

        s_name, s_idx, _, _ = normalize_shutter(tk.get("shutter", "15"))
        g_name, g_idx, _ = normalize_gain(tk.get("gain", "60"))
        f_name, f_idx, _ = normalize_filter(tk.get("filter", "Astro Filter"))

        is_mosaic = bool(tk.get("mosaic")) and not (
            int(tk.get("horizontal_scale", 100)) == 100 and int(tk.get("vertical_scale", 100)) == 100
        )
        h_scale = max(100, min(180, int(tk.get("horizontal_scale", 100)))) if is_mosaic else 100
        v_scale = max(100, min(180, int(tk.get("vertical_scale", 100)))) if is_mosaic else 100

        # Frame count: DWARF 3 accepts integer count (0 lets time window govern; >0 sets target count)
        frame_count = max(0, int(tk.get("frames") or 0))

        task_params = {
            "name": str(tk.get("name") or tk.get("designation") or f"Target {idx + 1}"),
            "wellknownName": str(tk.get("name") or tk.get("designation") or ""),
            "ra": round(float(ra_h), 6),
            "dec": round(float(dec_d), 6),
            "startTime": s_ep,
            "endTime": e_ep,
            "shutterIndex": s_idx,
            "shutterName": s_name,
            "gainIndex": g_idx,
            "gainName": g_name,
            "count": frame_count,
            "stacked": 0,
            "filterModeIndex": f_idx,
            "filterModeName": f_name,
            "isMosaicMode": is_mosaic,
            "horizontalScale": h_scale,
            "verticalScale": v_scale,
            "rotation": -1,
            "atlasSortTypeValue": 0,
            "cometQueryName": "",
        }

        wire_tasks.append({
            "schedule_id": sched_id,
            "params": json.dumps(task_params, ensure_ascii=False),
            "state": 0,
            "code": 0,
            "created_time": now_s,
            "updated_time": now_s,
            "schedule_task_id": tk.get("schedule_task_id") or task_ids[idx],
            "param_mode": 0,
            "param_version": 1,
            "create_from": 2,
        })

    global_params = {
        "longitude": round(float(longitude), 6),
        "latitude": round(float(latitude), 6),
        "cityName": city_name or "",
        "focusMode": 0,
        "calibrationMode": 0,
    }

    return {
        "schedule_id": sched_id,
        "schedule_name": (schedule_name or "Tonight's Plan").strip(),
        "device_id": int(device_id),
        "mac_address": mac_address or "",
        "start_time": min(starts),
        "end_time": max(ends),
        "result": 0,
        "created_time": now_s,
        "updated_time": now_s,
        "state": 1,  # SHOOTING_SCHEDULE_STATE_PENDING_SHOOT
        "lock": 0,
        "password": "",
        "shooting_tasks": wire_tasks,
        "param_mode": 0,
        "param_version": 1,
        "params": json.dumps(global_params, ensure_ascii=False),
        "schedule_time": now_s,
        "sync_state": 0,
    }


def is_too_early_for_device(start_epoch: int, now_s: int | None = None) -> bool:
    """True when schedule starts > 12h from now (DWARF 3 returns -16308)."""
    now = int(now_s if now_s is not None else time.time())
    return (start_epoch - now) > MAX_ADVANCE_SYNC_SECONDS


class Dwarf3Client:
    """Talks directly to a real DWARF 3 over Wi-Fi (WS :9900 + HTTP :8082) or runs in Simulator Mode."""

    def __init__(self, store: LocalStore):
        self.store = store

    def _cfg(self) -> dict[str, Any]:
        return self.store.load_settings()

    async def get_device_info(self, ip: str | None = None, http_port: int | None = None, timeout: float = 3.5) -> dict[str, Any]:
        cfg = self._cfg()
        if cfg.get("simulator_mode"):
            return {
                "connected": True,
                "simulator": True,
                "deviceId": 2,
                "deviceName": "DWARF3_SIMULATOR",
                "macAddress": "D3:00:51:00:1A:2B",
                "wifiSsid": "Home-WiFi-5G",
                "sdCardAvailable": True,
                "ip": cfg["dwarf_ip"],
            }

        target_ip = ip or cfg["dwarf_ip"]
        port = int(http_port or cfg.get("http_port", 8082))
        url = f"http://{target_ip}:{port}/deviceInfo"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, json={})
                resp.raise_for_status()
                body = resp.json()
                data = body.get("data") if isinstance(body, dict) else {}
                if isinstance(data, str):
                    try:
                        data = json.loads(data)
                    except Exception:
                        data = {}
                data = data or {}
                dev_id = data.get("deviceId")
                try:
                    dev_id_int = int(dev_id) if dev_id is not None else cfg.get("device_id", DEFAULT_DWARF3_MODEL_ID)
                except (TypeError, ValueError):
                    dev_id_int = cfg.get("device_id", DEFAULT_DWARF3_MODEL_ID)
                return {
                    "connected": True,
                    "simulator": False,
                    "deviceId": dev_id_int,
                    "deviceName": data.get("deviceName") or "DWARF 3",
                    "macAddress": data.get("macAddress") or "",
                    "wifiSsid": data.get("wifiSsid") or "",
                    "sdCardAvailable": bool(data.get("sdCardAvailable", True)),
                    "ip": target_ip,
                }
        except Exception as exc:
            return {
                "connected": False,
                "simulator": False,
                "error": f"Could not reach DWARF 3 at {target_ip}:{port} ({exc})",
                "ip": target_ip,
            }

    async def _ws_exchange(
        self,
        cmd: int,
        payload_bytes: bytes,
        timeout: float = 8.0,
        ip: str | None = None,
        ws_port: int | None = None,
    ) -> dict[str, Any]:
        """Open a clean WebSocket request-response exchange on port 9900 and match reply by `cmd`."""
        cfg = self._cfg()
        target_ip = ip or cfg["dwarf_ip"]
        port = int(ws_port or cfg.get("ws_port", 9900))
        uri = f"ws://{target_ip}:{port}"
        client_id = cfg.get("client_id") or "0000DAF2-0000-1000-8000-00805F9B34FB"

        wire_pkt = encode_ws_packet(
            cmd=cmd,
            data=payload_bytes,
            module_id=MODULE_SHOOTING_SCHEDULE,
            type_id=TYPE_REQUEST,
            client_id=client_id,
        )

        async with websockets.connect(uri, open_timeout=timeout, close_timeout=2.0) as ws:
            await ws.send(wire_pkt)
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timed out waiting for DWARF 3 reply to cmd {cmd}")
                raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
                if isinstance(raw, str):
                    # Ignore text heartbeats ("pong")
                    continue
                pkt = decode_ws_packet(raw)
                if pkt["cmd"] == cmd:
                    return pkt

    async def get_all_schedules(self) -> dict[str, Any]:
        cfg = self._cfg()
        if cfg.get("simulator_mode"):
            return {
                "ok": True,
                "simulator": True,
                "code": 0,
                "schedules": self.store.load_sim_schedules(),
            }
        try:
            pkt = await self._ws_exchange(CMD_GET_ALL_SHOOTING_SCHEDULE, encode_req_get_all_schedules())
            decoded = decode_res_get_all_schedules(pkt["data"])
            return {
                "ok": decoded["code"] == 0,
                "simulator": False,
                "code": decoded["code"],
                "message": SCHEDULE_ERROR_CODES.get(decoded["code"], f"Code {decoded['code']}"),
                "schedules": decoded["shooting_schedules"],
            }
        except Exception as exc:
            return {
                "ok": False,
                "simulator": False,
                "code": -1,
                "error": str(exc),
                "schedules": [],
            }

    async def sync_schedule(self, wire_schedule: dict[str, Any], replace: bool = False) -> dict[str, Any]:
        cfg = self._cfg()

        # Simulator path — exercises real protobuf round-trip & firmware constraints!
        if cfg.get("simulator_mode"):
            # Round-trip through protobuf wire encoder/decoder to verify exact binary serialization
            raw_bytes = encode_shooting_schedule(wire_schedule)
            from dwarf3.proto_wire import decode_shooting_schedule
            rt = decode_shooting_schedule(raw_bytes)
            now_s = int(time.time())

            if rt["end_time"] <= now_s:
                return {
                    "ok": False,
                    "simulator": True,
                    "code": -16301,
                    "error": SCHEDULE_ERROR_CODES[-16301],
                }
            if is_too_early_for_device(rt["start_time"], now_s):
                return {
                    "ok": False,
                    "simulator": True,
                    "code": -16308,
                    "too_early": True,
                    "error": SCHEDULE_ERROR_CODES[-16308],
                }

            existing = self.store.load_sim_schedules()
            conflicts = [
                s["schedule_id"]
                for s in existing
                if s["schedule_id"] != rt["schedule_id"]
                and s["start_time"] < rt["end_time"] + 300
                and rt["start_time"] < s["end_time"] + 300
            ]
            if conflicts and not replace:
                return {
                    "ok": False,
                    "simulator": True,
                    "code": -16302,
                    "conflict_ids": conflicts,
                    "can_replace": True,
                    "error": SCHEDULE_ERROR_CODES[-16302],
                }
            if conflicts and replace:
                existing = [s for s in existing if s["schedule_id"] not in conflicts]

            rt["sync_state"] = 1
            rt["updated_time"] = now_s
            existing = [s for s in existing if s["schedule_id"] != rt["schedule_id"]]
            existing.insert(0, rt)
            self.store.save_sim_schedules(existing)
            return {
                "ok": True,
                "simulator": True,
                "code": 0,
                "message": "Synced to DWARF 3 Simulator (verified protobuf wire encoding).",
                "schedule": rt,
            }

        # Real hardware path: fetch deviceId/MAC if reachable so device_id matches physical telescope
        info = await self.get_device_info(timeout=2.5)
        if info.get("connected"):
            wire_schedule = dict(wire_schedule)
            wire_schedule["device_id"] = int(info.get("deviceId", cfg.get("device_id", DEFAULT_DWARF3_MODEL_ID)))
            if info.get("macAddress"):
                wire_schedule["mac_address"] = info["macAddress"]

        cmd = CMD_REPLACE_SHOOTING_SCHEDULE if replace else CMD_SYNC_SHOOTING_SCHEDULE
        try:
            pkt = await self._ws_exchange(cmd, encode_req_sync_schedule(wire_schedule))
            res = decode_res_sync_schedule(pkt["data"])
            code = res["code"]
            clock_warning = None
            if res.get("shooting_schedule") and res["shooting_schedule"].get("updated_time"):
                offset = int(res["shooting_schedule"]["updated_time"]) - int(time.time())
                if abs(offset) > 120:
                    clock_warning = f"DWARF 3 clock differs from this device by {offset:+d}s — open the DWARFLAB app to sync device time."
            return {
                "ok": code == 0,
                "simulator": False,
                "code": code,
                "too_early": code == -16308,
                "conflict_ids": res.get("time_conflict_schedule_ids") or [],
                "can_replace": bool(res.get("can_replace")),
                "error": None if code == 0 else SCHEDULE_ERROR_CODES.get(code, f"DWARF 3 error code {code}"),
                "message": "Synced directly to DWARF 3! It will appear in the official DWARFLAB app." if code == 0 else None,
                "clock_warning": clock_warning,
                "schedule": res.get("shooting_schedule"),
            }
        except Exception as exc:
            return {
                "ok": False,
                "simulator": False,
                "code": -1,
                "unreachable": True,
                "error": f"Could not reach DWARF 3 over Wi-Fi ({exc})",
            }

    async def delete_schedule(self, schedule_id: str, password: str = "") -> dict[str, Any]:
        cfg = self._cfg()
        if cfg.get("simulator_mode"):
            existing = self.store.load_sim_schedules()
            new_list = [s for s in existing if s.get("schedule_id") != schedule_id]
            self.store.save_sim_schedules(new_list)
            return {"ok": True, "simulator": True, "code": 0, "id": schedule_id}

        try:
            pkt = await self._ws_exchange(
                CMD_DELETE_SHOOTING_SCHEDULE,
                encode_req_id_password(schedule_id, password),
            )
            res = decode_res_id_code(pkt["data"])
            return {
                "ok": res["code"] == 0,
                "simulator": False,
                "code": res["code"],
                "id": res["id"] or schedule_id,
                "error": None if res["code"] == 0 else SCHEDULE_ERROR_CODES.get(res["code"], f"Error {res['code']}"),
            }
        except Exception as exc:
            return {"ok": False, "simulator": False, "code": -1, "error": str(exc)}

    async def cancel_schedule(self, schedule_id: str, password: str = "") -> dict[str, Any]:
        cfg = self._cfg()
        if cfg.get("simulator_mode"):
            return await self.delete_schedule(schedule_id, password)
        try:
            pkt = await self._ws_exchange(
                CMD_CANCEL_SHOOTING_SCHEDULE,
                encode_req_id_password(schedule_id, password),
            )
            res = decode_res_id_code(pkt["data"])
            return {
                "ok": res["code"] == 0,
                "simulator": False,
                "code": res["code"],
                "id": res["id"] or schedule_id,
                "error": None if res["code"] == 0 else SCHEDULE_ERROR_CODES.get(res["code"], f"Error {res['code']}"),
            }
        except Exception as exc:
            return {"ok": False, "simulator": False, "code": -1, "error": str(exc)}
