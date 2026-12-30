"""Tests for schedule table parsing, natural-language requests, EQ vs Alt-Az mode, and visibility warnings."""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from dwarf3.astronomy import build_tonight_plan, get_night_window
from dwarf3.parser import parse_user_request


USER_TABLE = """Time \tTarget \tFilter \tShutter \tGain \tFrames
7:35–8:55 pm \tAndromeda (M31) \tAstro \t15 s \t60 \t280
9:00–11:10 pm \tChristmas Tree (NGC 2264) \tDuo-Band \t15 s \t80 \t455
11:15 pm–12:45 am \tPleiades (M45) \tAstro \t15 s \t60 \t315
1:10–3:25 am \tChristmas Tree again \tDuo-Band \t15 s \t80 \t475"""


def _clear_weather_for(night_date: str, tz_name: str, cloud_pct: float = 5.0):
    tz = ZoneInfo(tz_name)
    base = datetime.strptime(night_date, "%Y-%m-%d").replace(hour=18, tzinfo=tz)
    hours = []
    for i in range(16):
        ep = int((base.timestamp()) + i * 3600)
        hours.append({"epoch": ep, "cloud_pct": cloud_pct, "precip_prob": 0.0})
    return {"available": True, "hours": hours, "tonight": {"rating": "Clear", "avg_cloud_pct": cloud_pct}}


def test_parse_exact_user_table():
    night_date = "2026-12-30"
    tz = "Asia/Kolkata"
    night = get_night_window(12.9716, 77.5946, tz, ref_utc=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc))
    res = parse_user_request(
        USER_TABLE,
        night_date_str=night_date,
        tz_name=tz,
        lat_deg=12.9716,
        lon_deg=77.5946,
        window_start_s=night["dusk_epoch"],
        window_end_s=night["dawn_epoch"],
        weather=_clear_weather_for(night_date, tz, 5.0),
        mount_mode="alt_az",
    )

    assert res["mode"] == "table_schedule"
    tasks = res["tasks"]
    assert len(tasks) == 4

    # Row 1: Andromeda (M31)
    assert tasks[0]["designation"] == "M 31"
    assert tasks[0]["start_time"] == "19:35"
    assert tasks[0]["end_time"] == "20:55"
    assert tasks[0]["duration_min"] == 80
    assert tasks[0]["filter"] == "Astro Filter"
    assert tasks[0]["filter_index"] == 1
    assert tasks[0]["shutter"] == "15"
    assert tasks[0]["shutter_index"] == 156
    assert tasks[0]["gain"] == "60"
    assert tasks[0]["frames"] == 280
    assert 0.5 < tasks[0]["ra_hours"] < 1.0
    assert 40.0 < tasks[0]["dec_deg"] < 42.0

    # Row 2: Christmas Tree (NGC 2264)
    assert tasks[1]["designation"] == "NGC 2264"
    assert tasks[1]["start_time"] == "21:00"
    assert tasks[1]["end_time"] == "23:10"
    assert tasks[1]["filter"] == "Duo-Band Filter"
    assert tasks[1]["filter_index"] == 2
    assert tasks[1]["gain"] == "80"
    assert tasks[1]["frames"] == 455

    # Row 3: Pleiades (M45) crossing midnight
    assert tasks[2]["designation"] == "M 45"
    assert tasks[2]["start_time"] == "23:15"
    assert tasks[2]["end_time"] == "00:45"
    assert tasks[2]["duration_min"] == 90
    assert tasks[2]["end_epoch"] > tasks[2]["start_epoch"]
    assert tasks[2]["frames"] == 315

    # Row 4: "Christmas Tree again" resolves to NGC 2264 on next morning!
    assert tasks[3]["designation"] == "NGC 2264"
    assert tasks[3]["start_time"] == "01:10"
    assert tasks[3]["end_time"] == "03:25"
    assert tasks[3]["start_epoch"] > tasks[2]["end_epoch"]
    assert tasks[3]["frames"] == 475


def test_natural_language_rosetta_alt_az_vs_eq():
    night_date = "2026-12-30"
    tz = "Asia/Kolkata"
    night = get_night_window(12.9716, 77.5946, tz, ref_utc=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc))
    weather = _clear_weather_for(night_date, tz, 8.0)

    # Normal (Alt-Az) mode -> 15s, Gain 80, Duo-Band Filter
    res_altaz = parse_user_request(
        "I need to shoot Rosetta today",
        night_date_str=night_date,
        tz_name=tz,
        lat_deg=12.9716,
        lon_deg=77.5946,
        window_start_s=night["dusk_epoch"],
        window_end_s=night["dawn_epoch"],
        weather=weather,
        mount_mode="alt_az",
    )
    assert res_altaz["mode"] == "smart_request"
    assert len(res_altaz["tasks"]) == 1
    t_az = res_altaz["tasks"][0]
    assert t_az["designation"] == "NGC 2237"
    assert t_az["filter"] == "Duo-Band Filter"
    assert t_az["shutter"] == "15"
    assert t_az["gain"] == "80"
    assert t_az["frames"] > 100

    # EQ Mode -> 60s, Gain 60, Duo-Band Filter
    res_eq = parse_user_request(
        "I need to shoot Rosetta today",
        night_date_str=night_date,
        tz_name=tz,
        lat_deg=12.9716,
        lon_deg=77.5946,
        window_start_s=night["dusk_epoch"],
        window_end_s=night["dawn_epoch"],
        weather=weather,
        mount_mode="eq",
    )
    assert len(res_eq["tasks"]) == 1
    t_eq = res_eq["tasks"][0]
    assert t_eq["designation"] == "NGC 2237"
    assert t_eq["filter"] == "Duo-Band Filter"
    assert t_eq["shutter"] == "60"
    assert t_eq["gain"] == "60"
    assert t_eq["frames"] < t_az["frames"]


def test_unviable_target_gives_warning_and_alternatives():
    # Carina Nebula (Dec -59.8°) is never visible from London (51.5°N)
    night_date = "2026-12-30"
    tz = "Europe/London"
    night = get_night_window(51.5074, -0.1278, tz, ref_utc=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc))
    weather = _clear_weather_for(night_date, tz, 10.0)

    res = parse_user_request(
        "Shoot Carina Nebula tonight",
        night_date_str=night_date,
        tz_name=tz,
        lat_deg=51.5074,
        lon_deg=-0.1278,
        window_start_s=night["dusk_epoch"],
        window_end_s=night["dawn_epoch"],
        weather=weather,
        mount_mode="eq",
    )
    assert res["tasks"] == []
    assert len(res["requested_reports"]) == 1
    assert res["requested_reports"][0]["viable"] is False
    assert "not work well tonight" in res["summary"].lower()
    assert len(res["recommendations"]) >= 3


def test_auto_plan_tonight_respects_5min_gap():
    night_date = "2026-12-30"
    tz = "Asia/Kolkata"
    night = get_night_window(12.9716, 77.5946, tz, ref_utc=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc))
    weather = _clear_weather_for(night_date, tz, 5.0)
    plan = build_tonight_plan(
        12.9716,
        77.5946,
        tz,
        night["dusk_epoch"],
        night["dawn_epoch"],
        weather=weather,
        mount_mode="eq",
        max_targets=4,
    )
    tasks = plan["tasks"]
    assert len(tasks) >= 2
    for i in range(1, len(tasks)):
        assert tasks[i]["start_epoch"] - tasks[i - 1]["end_epoch"] >= 300
