"""Tests for zero-dependency DWARF 3 Protobuf wire codec."""
from __future__ import annotations

import json
import time

from dwarf3.client import build_wire_schedule
from dwarf3.proto_wire import (
    CMD_SYNC_SHOOTING_SCHEDULE,
    MODULE_SHOOTING_SCHEDULE,
    decode_res_get_all_schedules,
    decode_res_id_code,
    decode_res_sync_schedule,
    decode_shooting_schedule,
    decode_ws_packet,
    encode_req_sync_schedule,
    encode_res_get_all_schedules,
    encode_res_id_code,
    encode_res_sync_schedule,
    encode_shooting_schedule,
    encode_ws_packet,
    snap_minute_window,
)


def test_snap_minute_window():
    s, e = snap_minute_window(1767100025, 1767103642)
    assert s % 60 == 0
    assert e % 60 == 0
    assert e > s


def test_ws_packet_and_schedule_roundtrip():
    now = int(time.time()) + 3600
    wire = build_wire_schedule(
        schedule_name="Dec 30 EQ",
        tasks=[
            {
                "name": "Rosette Nebula (NGC 2237)",
                "ra_hours": 6.531944,
                "dec_deg": 4.942778,
                "start_epoch": now + 17,
                "end_epoch": now + 5419,
                "filter": "Duo-Band Filter",
                "shutter": "60",
                "gain": "60",
                "frames": 85,
                "mosaic": True,
                "horizontal_scale": 140,
                "vertical_scale": 140,
            }
        ],
        latitude=12.9716,
        longitude=77.5946,
        city_name="Bengaluru",
        device_id=2,
    )

    pkt_bytes = encode_ws_packet(
        cmd=CMD_SYNC_SHOOTING_SCHEDULE,
        data=encode_req_sync_schedule(wire),
        module_id=MODULE_SHOOTING_SCHEDULE,
    )
    decoded_pkt = decode_ws_packet(pkt_bytes)
    assert decoded_pkt["major_version"] == 1
    assert decoded_pkt["minor_version"] == 20
    assert decoded_pkt["device_id"] == 4
    assert decoded_pkt["module_id"] == 13
    assert decoded_pkt["cmd"] == 16100

    # Decode ShootingScheduleMsg directly
    sched_rt = decode_shooting_schedule(encode_shooting_schedule(wire))
    assert sched_rt["schedule_name"] == "Dec 30 EQ"
    assert sched_rt["device_id"] == 2
    assert sched_rt["start_time"] % 60 == 0
    assert sched_rt["end_time"] % 60 == 0
    assert len(sched_rt["shooting_tasks"]) == 1

    tk_params = sched_rt["shooting_tasks"][0]["params"]
    assert tk_params["name"] == "Rosette Nebula (NGC 2237)"
    assert abs(tk_params["ra"] - 6.531944) < 1e-5
    assert abs(tk_params["dec"] - 4.942778) < 1e-5
    assert tk_params["filterModeIndex"] == 2
    assert tk_params["shutterIndex"] == 162  # 60s on DWARF 3
    assert tk_params["gainIndex"] == 60
    assert tk_params["count"] == 85
    assert tk_params["isMosaicMode"] is True
    assert tk_params["horizontalScale"] == 140
    assert tk_params["rotation"] == -1


def test_negative_error_codes_roundtrip():
    # Signed negative proto3 int32 error codes (-16301, -16302, -16308)
    raw = encode_res_sync_schedule(conflict_ids=["sched-old-1"], code=-16302, can_replace=True)
    res = decode_res_sync_schedule(raw)
    assert res["code"] == -16302
    assert res["time_conflict_schedule_ids"] == ["sched-old-1"]
    assert res["can_replace"] is True

    raw_del = encode_res_id_code("sched-old-1", code=-16306)
    res_del = decode_res_id_code(raw_del)
    assert res_del["id"] == "sched-old-1"
    assert res_del["code"] == -16306

    raw_all = encode_res_get_all_schedules([], code=0)
    res_all = decode_res_get_all_schedules(raw_all)
    assert res_all["code"] == 0
    assert res_all["shooting_schedules"] == []
