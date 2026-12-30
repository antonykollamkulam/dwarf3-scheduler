"""End-to-end WebSocket test against a real local binary-protobuf mock DWARF 3 server."""
from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
import websockets

from dwarf3.client import Dwarf3Client, build_wire_schedule
from dwarf3.proto_wire import (
    CMD_DELETE_SHOOTING_SCHEDULE,
    CMD_GET_ALL_SHOOTING_SCHEDULE,
    CMD_REPLACE_SHOOTING_SCHEDULE,
    CMD_SYNC_SHOOTING_SCHEDULE,
    MODULE_SHOOTING_SCHEDULE,
    TYPE_RESPONSE,
    decode_req_id_password,
    decode_shooting_schedule,
    decode_ws_packet,
    encode_res_get_all_schedules,
    encode_res_id_code,
    encode_res_sync_schedule,
    encode_ws_packet,
    _parse_fields,
)
from dwarf3.storage import LocalStore


def _run_e2e(tmp_path: Path):
    stored: list[dict] = []

    async def mock_dwarf3_handler(ws):
        async for raw in ws:
            if isinstance(raw, str):
                continue
            pkt = decode_ws_packet(raw)
            cmd = pkt["cmd"]
            if cmd in (CMD_SYNC_SHOOTING_SCHEDULE, CMD_REPLACE_SHOOTING_SCHEDULE):
                # Field 1 of ReqSyncShootingSchedule is ShootingScheduleMsg
                fields = _parse_fields(pkt["data"])
                sched_bytes = next(val for fno, wt, val in fields if fno == 1 and wt == 2)
                sched = decode_shooting_schedule(sched_bytes)
                conflicts = [
                    s["schedule_id"]
                    for s in stored
                    if s["start_time"] < sched["end_time"] + 300 and sched["start_time"] < s["end_time"] + 300
                ]
                if conflicts and cmd == CMD_SYNC_SHOOTING_SCHEDULE:
                    reply = encode_res_sync_schedule(conflict_ids=conflicts, code=-16302, can_replace=True)
                else:
                    if conflicts:
                        stored[:] = [s for s in stored if s["schedule_id"] not in conflicts]
                    sched["sync_state"] = 1
                    sched["updated_time"] = int(time.time())
                    stored.append(sched)
                    reply = encode_res_sync_schedule(sched=sched, code=0)
                await ws.send(encode_ws_packet(cmd=cmd, data=reply, module_id=MODULE_SHOOTING_SCHEDULE, type_id=TYPE_RESPONSE))

            elif cmd == CMD_GET_ALL_SHOOTING_SCHEDULE:
                reply = encode_res_get_all_schedules(stored, code=0)
                await ws.send(encode_ws_packet(cmd=cmd, data=reply, module_id=MODULE_SHOOTING_SCHEDULE, type_id=TYPE_RESPONSE))

            elif cmd == CMD_DELETE_SHOOTING_SCHEDULE:
                req = decode_req_id_password(pkt["data"])
                stored[:] = [s for s in stored if s["schedule_id"] != req["id"]]
                reply = encode_res_id_code(req["id"], code=0)
                await ws.send(encode_ws_packet(cmd=cmd, data=reply, module_id=MODULE_SHOOTING_SCHEDULE, type_id=TYPE_RESPONSE))

    async def scenario():
        async with websockets.serve(mock_dwarf3_handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            store = LocalStore(state_dir=tmp_path)
            store.save_settings({"dwarf_ip": "127.0.0.1", "ws_port": port, "http_port": 1, "simulator_mode": False})
            client = Dwarf3Client(store)

            start = int(time.time()) + 1800
            wire1 = build_wire_schedule(
                schedule_name="Winter DSO Run",
                tasks=[
                    {
                        "name": "Andromeda (M31)",
                        "ra_hours": 0.7123,
                        "dec_deg": 41.2692,
                        "start_epoch": start,
                        "end_epoch": start + 4800,
                        "filter": "Astro Filter",
                        "shutter": "15",
                        "gain": "60",
                        "frames": 280,
                    }
                ],
                latitude=12.9716,
                longitude=77.5946,
                city_name="Bengaluru",
            )

            # 1. Sync first schedule over live WebSocket
            res1 = await client.sync_schedule(wire1)
            assert res1["ok"] is True
            assert res1["code"] == 0

            # 2. Read back schedules from mock DWARF 3
            all_res = await client.get_all_schedules()
            assert all_res["ok"] is True
            assert len(all_res["schedules"]) == 1
            assert all_res["schedules"][0]["schedule_name"] == "Winter DSO Run"

            # 3. Overlapping schedule triggers -16302 conflict
            wire2 = build_wire_schedule(
                schedule_name="Replacement Run",
                tasks=[
                    {
                        "name": "Rosette Nebula (NGC 2237)",
                        "ra_hours": 6.5319,
                        "dec_deg": 4.9428,
                        "start_epoch": start + 600,
                        "end_epoch": start + 5400,
                        "filter": "Duo-Band Filter",
                        "shutter": "60",
                        "gain": "60",
                        "frames": 85,
                    }
                ],
                latitude=12.9716,
                longitude=77.5946,
            )
            conflict_res = await client.sync_schedule(wire2, replace=False)
            assert conflict_res["ok"] is False
            assert conflict_res["code"] == -16302
            assert conflict_res["can_replace"] is True

            # 4. Replace succeeds
            rep_res = await client.sync_schedule(wire2, replace=True)
            assert rep_res["ok"] is True

            # 5. Delete schedule
            del_res = await client.delete_schedule(wire2["schedule_id"])
            assert del_res["ok"] is True
            final_all = await client.get_all_schedules()
            assert len(final_all["schedules"]) == 0

    asyncio.run(scenario())


def test_websocket_e2e(tmp_path: Path):
    _run_e2e(tmp_path)
