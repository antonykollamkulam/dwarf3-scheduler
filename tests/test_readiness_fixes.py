"""Regression tests for the readiness fixes: shutter suffixes, dawn warnings, cancel route."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from dwarf3.astronomy import daylight_window_warnings
from dwarf3.tables import normalize_shutter

LAT, LON, TZ = 9.571, 76.776, "Asia/Kolkata"


def _ep(y, mo, d, h, mi):
    return int(datetime(y, mo, d, h, mi, tzinfo=ZoneInfo(TZ)).timestamp())


def test_shutter_with_glued_seconds_suffix():
    for raw, name, idx in [("60s", "60", 162), ("60sec", "60", 162), ("30s", "30", 159), ("15s", "15", 156)]:
        got_name, got_idx, _, warn = normalize_shutter(raw)
        assert (got_name, got_idx, warn) == (name, idx, None), raw
    assert normalize_shutter("60 s")[1] == 162
    assert normalize_shutter("1/30")[1] == 75


def test_tonight_slot_has_no_dawn_warning():
    assert daylight_window_warnings(LAT, LON, TZ, _ep(2026, 12, 30, 19, 30), _ep(2026, 12, 31, 2, 0)) == []


def test_slot_past_dawn_warns():
    warns = daylight_window_warnings(LAT, LON, TZ, _ep(2026, 12, 30, 19, 30), _ep(2026, 12, 31, 7, 30))
    assert any("past dawn" in w for w in warns)


def test_evening_twilight_start_warns_once():
    warns = daylight_window_warnings(LAT, LON, TZ, _ep(2026, 12, 30, 17, 30), _ep(2026, 12, 30, 20, 0))
    assert len(warns) == 1 and "before the sky is dark" in warns[0]
