"""Tests for parser improvements beyond v1.0.1: mosaic preservation, bare minutes duration vs shutter, full catalog prefixes, Part 2 protection, wrapped continuations, cropped-header Frames/Gain swap, fuzzy warnings, and 0 am/pm rejection."""
from __future__ import annotations

from datetime import datetime, timezone

from dwarf3.astronomy import get_night_window
from dwarf3.parser import parse_user_request


def _parse(text: str):
    ref_utc = datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    night = get_night_window(9.571, 76.776, "Asia/Kolkata", ref_utc=ref_utc)
    return parse_user_request(
        text=text,
        night_date_str="2026-12-30",
        tz_name="Asia/Kolkata",
        lat_deg=9.571,
        lon_deg=76.776,
        window_start_s=night["dusk_epoch"],
        window_end_s=night["dawn_epoch"],
        mount_mode="eq",
    )


def test_mosaic_settings_preserved():
    res = _parse("7:35–8:55 pm Andromeda (M31) Astro 15 s 60 280 mosaic 140%x120%")
    t = res["tasks"][0]
    assert t["designation"] == "M 31"
    assert t["mosaic"] is True
    assert t["horizontal_scale"] == 140
    assert t["vertical_scale"] == 120

    res2 = _parse("9:00–11:00 pm Rosette Duo-Band 60s 60 110 mosaic 1.3x1.5")
    t2 = res2["tasks"][0]
    assert t2["mosaic"] is True
    assert t2["horizontal_scale"] == 130
    assert t2["vertical_scale"] == 150


def test_bare_minutes_duration_not_stolen_as_shutter():
    res = _parse("9:00 pm Orion 90 min Astro 15s 60")
    t = res["tasks"][0]
    assert t["designation"] == "M 42"
    assert t["start_time"] == "21:00"
    assert t["end_time"] == "22:30"
    assert t["duration_min"] == 90
    assert t["shutter"] == "15"
    assert t["shutter_index"] == 156

    # Short minute values (<= 2 min) still work as shutter (e.g. 1 min -> 60s)
    res_sh = _parse("9:00–10:30 pm Rosette Duo-Band 1 min 60 85")
    assert res_sh["tasks"][0]["shutter"] == "60"
    assert res_sh["tasks"][0]["shutter_index"] == 162


def test_long_catalog_prefixes_and_part2_not_stolen_as_gain():
    res = _parse("9:00–10:30 pm Caldwell 49 Duo-Band 15s 80 300")
    t = res["tasks"][0]
    assert t["designation"] == "NGC 2237"
    assert t["gain"] == "80"
    assert t["frames"] == 300

    res2 = _parse("1:10–3:25 am Christmas Tree Part 2 Duo-Band 15s 80 475")
    t2 = res2["tasks"][0]
    assert t2["designation"] == "NGC 2264"
    assert t2["gain"] == "80"
    assert t2["frames"] == 475


def test_wrapped_parenthetical_and_mosaic_continuation():
    res = _parse(
        "7:35–8:55 pm Andromeda\n"
        "(M31) Astro 15 s 60 280\n"
        "9:00–11:00 pm Rosette Duo-Band\n"
        "60 s 60 110 mosaic 130x130"
    )
    assert len(res["tasks"]) == 2
    assert res["tasks"][0]["designation"] == "M 31"
    assert res["tasks"][0]["frames"] == 280
    assert res["tasks"][1]["designation"] == "NGC 2237"
    assert res["tasks"][1]["mosaic"] is True
    assert res["tasks"][1]["horizontal_scale"] == 130


def test_cropped_header_with_frames_before_gain():
    # Header is missing 'Time' AND puts Frames before Gain
    txt = (
        "Target\tFilter\tShutter\tFrames\tGain\n"
        "8:35–9:10 pm\tOrion\tAstro\t15 s\t120\t60"
    )
    res = _parse(txt)
    t = res["tasks"][0]
    assert t["designation"] == "M 42"
    assert t["gain"] == "60"
    assert t["frames"] == 120


def test_fuzzy_typo_warning_and_zero_ampm_blocked():
    typo = _parse("9:15–11:10 pm Rosete Duo-Band 15s 80 400")["tasks"][0]
    assert typo["designation"] == "NGC 2237"
    assert any("fuzzy match" in w for w in typo["warnings"])

    zero_pm = _parse("0:30 pm–2:00 pm Orion Astro 15s 60 120")["tasks"][0]
    assert zero_pm["push_blocked"] is True
    assert any("cannot be combined with pm" in w for w in zero_pm["warnings"])
