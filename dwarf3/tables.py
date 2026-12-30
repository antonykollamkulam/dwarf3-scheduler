"""Hardware-verified DWARF 3 camera parameter tables, frame math, and smart settings."""
from __future__ import annotations

import math
import re
from typing import Any

# Hardware-verified DWARF 3 Tele exposure table (name -> shutterIndex)
# Source: dwarf_python_api multi_V3 AllowedExposuresD3
ALLOWED_EXPOSURES_D3: list[dict[str, Any]] = [
    {"index": 0, "name": "1/10000", "seconds": 1 / 10000},
    {"index": 3, "name": "1/8000", "seconds": 1 / 8000},
    {"index": 6, "name": "1/6400", "seconds": 1 / 6400},
    {"index": 9, "name": "1/5000", "seconds": 1 / 5000},
    {"index": 12, "name": "1/4000", "seconds": 1 / 4000},
    {"index": 15, "name": "1/3200", "seconds": 1 / 3200},
    {"index": 18, "name": "1/2500", "seconds": 1 / 2500},
    {"index": 21, "name": "1/2000", "seconds": 1 / 2000},
    {"index": 24, "name": "1/1600", "seconds": 1 / 1600},
    {"index": 27, "name": "1/1250", "seconds": 1 / 1250},
    {"index": 30, "name": "1/1000", "seconds": 1 / 1000},
    {"index": 33, "name": "1/800", "seconds": 1 / 800},
    {"index": 36, "name": "1/640", "seconds": 1 / 640},
    {"index": 39, "name": "1/500", "seconds": 1 / 500},
    {"index": 42, "name": "1/400", "seconds": 1 / 400},
    {"index": 45, "name": "1/320", "seconds": 1 / 320},
    {"index": 48, "name": "1/250", "seconds": 1 / 250},
    {"index": 51, "name": "1/200", "seconds": 1 / 200},
    {"index": 54, "name": "1/160", "seconds": 1 / 160},
    {"index": 57, "name": "1/125", "seconds": 1 / 125},
    {"index": 60, "name": "1/100", "seconds": 1 / 100},
    {"index": 63, "name": "1/80", "seconds": 1 / 80},
    {"index": 66, "name": "1/60", "seconds": 1 / 60},
    {"index": 69, "name": "1/50", "seconds": 1 / 50},
    {"index": 72, "name": "1/40", "seconds": 1 / 40},
    {"index": 75, "name": "1/30", "seconds": 1 / 30},
    {"index": 78, "name": "1/25", "seconds": 1 / 25},
    {"index": 81, "name": "1/20", "seconds": 1 / 20},
    {"index": 84, "name": "1/15", "seconds": 1 / 15},
    {"index": 87, "name": "1/13", "seconds": 1 / 13},
    {"index": 90, "name": "1/10", "seconds": 1 / 10},
    {"index": 93, "name": "1/8", "seconds": 1 / 8},
    {"index": 96, "name": "1/6", "seconds": 1 / 6},
    {"index": 99, "name": "1/5", "seconds": 1 / 5},
    {"index": 102, "name": "1/4", "seconds": 1 / 4},
    {"index": 105, "name": "1/3", "seconds": 1 / 3},
    {"index": 108, "name": "0.4", "seconds": 0.4},
    {"index": 111, "name": "0.5", "seconds": 0.5},
    {"index": 114, "name": "0.6", "seconds": 0.6},
    {"index": 117, "name": "0.8", "seconds": 0.8},
    {"index": 120, "name": "1", "seconds": 1.0},
    {"index": 123, "name": "1.3", "seconds": 1.3},
    {"index": 126, "name": "1.6", "seconds": 1.6},
    {"index": 129, "name": "2", "seconds": 2.0},
    {"index": 132, "name": "2.5", "seconds": 2.5},
    {"index": 135, "name": "3.2", "seconds": 3.2},
    {"index": 138, "name": "4", "seconds": 4.0},
    {"index": 141, "name": "5", "seconds": 5.0},
    {"index": 144, "name": "6", "seconds": 6.0},
    {"index": 147, "name": "8", "seconds": 8.0},
    {"index": 150, "name": "10", "seconds": 10.0},
    {"index": 153, "name": "13", "seconds": 13.0},
    {"index": 156, "name": "15", "seconds": 15.0},
    {"index": 159, "name": "30", "seconds": 30.0},
    {"index": 160, "name": "45", "seconds": 45.0},
    {"index": 162, "name": "60", "seconds": 60.0},
    {"index": 163, "name": "90", "seconds": 90.0},
    {"index": 165, "name": "120", "seconds": 120.0},
]

ASTRO_SHUTTER_OPTIONS = ["5", "8", "10", "13", "15", "30", "45", "60", "90", "120"]

# Hardware-verified DWARF 3 Tele gain values.
# In V3 ShootingTaskMsg.params, gainIndex equals the numeric gain value itself.
ALLOWED_GAINS_D3: list[int] = [0, 2, 5] + list(range(10, 250, 10))

# Hardware-verified DWARF 3 IR / Astro filters (exact names expected by DWARF 3 firmware)
ALLOWED_FILTERS_D3: list[dict[str, Any]] = [
    {"index": 0, "name": "VIS Filter", "short": "VIS"},
    {"index": 1, "name": "Astro Filter", "short": "Astro"},
    {"index": 2, "name": "Duo-Band Filter", "short": "Duo-Band"},
]

# Effective per-frame cadence overhead on DWARF 3 (readout + stacking + dithering)
DWARF3_FRAME_OVERHEAD_S = 2.1

# Minimum gap between consecutive native schedule tasks (DWARF 3 merges overlapping tasks)
TASK_GAP_MIN = 5

# DWARF 3 Tele FOV in arcminutes (~2.4° x 1.35°)
DWARF3_TELE_FOV_W_ARCMIN = 144.0
DWARF3_TELE_FOV_H_ARCMIN = 81.0

# Protocol error codes for MODULE_SHOOTING_SCHEDULE (13)
SCHEDULE_ERROR_CODES: dict[int, str] = {
    0: "OK",
    -16300: "Device ID mismatch (verify DWARF 3 model ID)",
    -16301: "Invalid shooting duration (window must be whole minutes in the future)",
    -16302: "Time conflict with an existing schedule on the DWARF 3",
    -16305: "DWARF 3 database error while saving schedule",
    -16306: "Schedule password error",
    -16307: "DWARF 3 is currently shooting a scheduled session",
    -16308: "Start time is more than 12 hours away (queued for automatic sync later)",
    -16309: "DWARF 3 is busy with another task",
    -16310: "Scheduled session was interrupted",
    -16311: "Schedule not synced",
}

_EXPOSURE_BY_NAME = {e["name"]: e for e in ALLOWED_EXPOSURES_D3}
_FILTER_BY_NAME = {f["name"].lower(): f for f in ALLOWED_FILTERS_D3}


def normalize_shutter(raw: str | int | float | None, default: str = "15") -> tuple[str, int, float, str | None]:
    """Normalize a shutter string like '15 s', '15s', '30 sec', '1/30' to (name, index, seconds, warning)."""
    if raw is None or str(raw).strip() == "":
        entry = _EXPOSURE_BY_NAME[default]
        return entry["name"], entry["index"], entry["seconds"], None

    text = str(raw).strip().lower()
    # Strip a seconds suffix even when glued to the number ("60s", "60sec").
    # \b never matches between a digit and "s", so "60s" used to fall through
    # as unrecognized and silently default to 15 s.
    text = re.sub(r"(?<=\d)\s*(?:seconds|second|secs|sec|s)\b", "", text).strip()
    text = re.sub(r"^(?:seconds|second|secs|sec|s)\b", "", text).strip()
    text = text.replace("″", "").replace('"', "").strip()

    if text in _EXPOSURE_BY_NAME:
        entry = _EXPOSURE_BY_NAME[text]
        return entry["name"], entry["index"], entry["seconds"], None

    # Parse numeric or fraction value
    val: float | None = None
    if "/" in text:
        parts = text.split("/", 1)
        try:
            num, den = float(parts[0]), float(parts[1])
            if den != 0:
                val = num / den
        except ValueError:
            val = None
    else:
        try:
            val = float(text)
        except ValueError:
            val = None

    if val is None or val <= 0:
        entry = _EXPOSURE_BY_NAME[default]
        return entry["name"], entry["index"], entry["seconds"], f"Unrecognized shutter '{raw}', defaulted to {default}s"

    # Find nearest valid DWARF 3 shutter step
    nearest = min(ALLOWED_EXPOSURES_D3, key=lambda e: abs(e["seconds"] - val))
    warning = None
    if abs(nearest["seconds"] - val) / max(val, 1e-6) > 0.02:
        warning = f"Snapped shutter {raw} to nearest DWARF 3 step ({nearest['name']}s)"
    return nearest["name"], nearest["index"], nearest["seconds"], warning


def normalize_gain(raw: str | int | float | None, default: int = 60) -> tuple[str, int, str | None]:
    """Normalize gain to a valid DWARF 3 gain (name, index, warning)."""
    if raw is None or str(raw).strip() == "":
        return str(default), default, None
    text = re.sub(r"[^0-9.]", "", str(raw))
    try:
        val = int(round(float(text)))
    except ValueError:
        return str(default), default, f"Unrecognized gain '{raw}', defaulted to {default}"

    val_clamped = max(0, min(240, val))
    nearest = min(ALLOWED_GAINS_D3, key=lambda g: abs(g - val_clamped))
    warning = None
    if nearest != val:
        warning = f"Snapped gain {raw} to nearest DWARF 3 step ({nearest})"
    return str(nearest), nearest, warning


def normalize_filter(raw: str | None, default: str = "Astro Filter") -> tuple[str, int, str | None]:
    """Normalize filter name to official DWARF 3 filter name & index."""
    if raw is None or str(raw).strip() == "":
        f = _FILTER_BY_NAME[default.lower()]
        return f["name"], f["index"], None

    text = str(raw).strip().lower()
    if text in _FILTER_BY_NAME:
        f = _FILTER_BY_NAME[text]
        return f["name"], f["index"], None

    if text.strip() == "ho" or any(k in text for k in ("duo", "dual", "narrow", "nb", "ha", "oiii", "o3")):
        f = ALLOWED_FILTERS_D3[2]
        return f["name"], f["index"], None
    if any(k in text for k in ("vis", "visible", "ir cut", "ir-cut", "ircut", "uv/ir")):
        f = ALLOWED_FILTERS_D3[0]
        return f["name"], f["index"], None
    if any(k in text for k in ("astro", "broad", "ir pass", "ir-pass", "irpass", "rgb", "osc")):
        f = ALLOWED_FILTERS_D3[1]
        return f["name"], f["index"], None

    f = _FILTER_BY_NAME[default.lower()]
    return f["name"], f["index"], f"Unrecognized filter '{raw}', defaulted to {f['name']}"


def estimate_frames(duration_min: int, shutter_seconds: float) -> int:
    """Estimate realistic stacked frame count for DWARF 3 over duration_min."""
    if duration_min <= 0 or shutter_seconds <= 0:
        return 0
    cadence = shutter_seconds + DWARF3_FRAME_OVERHEAD_S
    raw = int(round((duration_min * 60.0) / cadence))
    # Round to nearest 5 for clean planning numbers when >= 20
    if raw >= 20:
        return max(5, int(round(raw / 5.0)) * 5)
    return max(1, raw)


def estimate_duration_min(frames: int, shutter_seconds: float) -> int:
    """Estimate whole minutes needed to capture `frames` at `shutter_seconds`."""
    if frames <= 0 or shutter_seconds <= 0:
        return 60
    cadence = shutter_seconds + DWARF3_FRAME_OVERHEAD_S
    mins = math.ceil((frames * cadence) / 60.0)
    return max(5, mins)


# Special per-target tuning overrides for iconic DSOs on DWARF 3
_SPECIAL_TARGET_PROFILES: dict[str, dict[str, Any]] = {
    "M 42": {
        "filter": "Duo-Band Filter",
        "gain_alt_az": 60,
        "gain_eq": 60,
        "shutter_alt_az": "15",
        "shutter_eq": "15",
        "note": "Very bright Trapezium core — 15s at Gain 60 avoids blowing out the core even in EQ mode.",
    },
    "M 45": {
        "filter": "Astro Filter",
        "gain_alt_az": 60,
        "gain_eq": 60,
        "shutter_alt_az": "15",
        "shutter_eq": "30",
        "note": "Blue reflection nebula — Astro Filter preserves broadband blue dust (avoid Duo-Band).",
    },
    "M 31": {
        "filter": "Astro Filter",
        "gain_alt_az": 60,
        "gain_eq": 60,
        "shutter_alt_az": "15",
        "shutter_eq": "30",
        "note": "Broadband galaxy — Astro Filter at Gain 60 keeps core detail; mosaic 140%×140% frames outer dust lanes.",
    },
    "NGC 2237": {
        "filter": "Duo-Band Filter",
        "gain_alt_az": 80,
        "gain_eq": 60,
        "shutter_alt_az": "15",
        "shutter_eq": "60",
        "note": "Rosette is an H-alpha/OIII emission nebula — Duo-Band dramatically boosts contrast even under moonlight.",
    },
    "NGC 2264": {
        "filter": "Duo-Band Filter",
        "gain_alt_az": 80,
        "gain_eq": 60,
        "shutter_alt_az": "15",
        "shutter_eq": "60",
        "note": "Christmas Tree & Cone Nebula is emission-rich — Duo-Band brings out faint H-alpha filaments.",
    },
    "IC 434": {
        "filter": "Duo-Band Filter",
        "gain_alt_az": 80,
        "gain_eq": 60,
        "shutter_alt_az": "15",
        "shutter_eq": "60",
        "note": "Horsehead & Flame Nebula — Duo-Band suppresses Alnitak glare and isolates the red emission curtain.",
    },
}


def recommend_settings(
    dso: dict[str, Any],
    duration_min: int = 90,
    mount_mode: str = "alt_az",
    moon_illum_pct: float = 0.0,
    moon_sep_deg: float = 90.0,
) -> dict[str, Any]:
    """Recommend optimal DWARF 3 filter, shutter, gain, frames, and mosaic for a DSO."""
    designation = (dso.get("designation") or "").strip().upper()
    obj_type = (dso.get("type") or "").lower()
    type_cat = (dso.get("typeCategory") or "").lower()
    size_max = float(dso.get("size_max_arcmin") or 0.0)
    is_eq = mount_mode.lower() == "eq"

    reasons: list[str] = []

    if designation in _SPECIAL_TARGET_PROFILES:
        prof = _SPECIAL_TARGET_PROFILES[designation]
        filter_name = prof["filter"]
        gain_val = prof["gain_eq"] if is_eq else prof["gain_alt_az"]
        shutter_name = prof["shutter_eq"] if is_eq else prof["shutter_alt_az"]
        reasons.append(prof["note"])
    else:
        is_emission = any(
            k in obj_type
            for k in (
                "hii",
                "emission",
                "planetary",
                "supernova",
                "snr",
                "nebula",
            )
        ) and not any(k in obj_type for k in ("reflection", "dark", "galaxy"))

        if type_cat == "nebulae" and not any(k in obj_type for k in ("reflection", "dark")):
            is_emission = True

        if is_emission:
            filter_name = "Duo-Band Filter"
            gain_val = 60 if is_eq else 80
            shutter_name = "60" if is_eq else "15"
            reasons.append(
                f"{dso.get('type') or 'Emission nebula'} responds strongly to Duo-Band (Ha/OIII)."
            )
        elif "cluster" in obj_type or type_cat == "clusters":
            filter_name = "Astro Filter"
            gain_val = 60
            shutter_name = "30" if is_eq else "15"
            reasons.append("Star cluster — Astro Filter and Gain 60 preserve natural star colors and prevent saturation.")
        else:
            # Galaxies, reflection nebulae, dark nebulae
            filter_name = "Astro Filter"
            gain_val = 60
            shutter_name = "30" if is_eq else "15"
            reasons.append(
                f"{dso.get('type') or 'Broadband target'} needs full-spectrum light — use Astro Filter (not Duo-Band)."
            )

    if is_eq:
        reasons.append(f"EQ Mode: {shutter_name}s subs at Gain {gain_val} maximize signal with zero field rotation.")
    else:
        reasons.append(f"Normal (Alt-Az) Mode: {shutter_name}s subs at Gain {gain_val} keep stars round without field rotation.")

    if moon_illum_pct >= 55:
        if filter_name == "Duo-Band Filter":
            reasons.append(f"Moon is {moon_illum_pct:.0f}% illuminated — Duo-Band helps cut lunar skyglow.")
        else:
            reasons.append(
                f"Moon is {moon_illum_pct:.0f}% illuminated ({moon_sep_deg:.0f}° away) — broadband contrast will be slightly reduced."
            )

    # Mosaic suggestion if object is larger than ~85% of Tele FOV
    mosaic = False
    h_scale = 100
    v_scale = 100
    if size_max >= 120:
        mosaic = True
        h_scale = 140
        v_scale = 140
        reasons.append(f"Large target ({size_max:.0f}′) — 140%×140% mosaic recommended for comfortable framing.")

    s_name, s_idx, s_sec, _ = normalize_shutter(shutter_name)
    g_name, g_idx, _ = normalize_gain(gain_val)
    f_name, f_idx, _ = normalize_filter(filter_name)
    frames = estimate_frames(duration_min, s_sec)

    return {
        "filter": f_name,
        "filterModeIndex": f_idx,
        "shutter": s_name,
        "shutterIndex": s_idx,
        "shutterSeconds": s_sec,
        "gain": g_name,
        "gainIndex": g_idx,
        "frames": frames,
        "mosaic": mosaic,
        "horizontalScale": h_scale,
        "verticalScale": v_scale,
        "mountMode": "eq" if is_eq else "alt_az",
        "reasoning": " ".join(reasons),
    }
