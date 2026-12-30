"""Pure-Python astronomy engine: Alt/Az, Sun twilight, Moon phase/separation, visibility, and Tonight Auto-Planner."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from dwarf3.catalog import DSOCatalog, get_catalog
from dwarf3.tables import TASK_GAP_MIN, recommend_settings
from dwarf3.weather import cloud_cover_at

DEG2RAD = math.pi / 180.0
RAD2DEG = 180.0 / math.pi


def julian_date(dt_utc: datetime) -> float:
    """Compute Julian Date for a UTC datetime."""
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=timezone.utc)
    else:
        dt_utc = dt_utc.astimezone(timezone.utc)
    return dt_utc.timestamp() / 86400.0 + 2440587.5


def local_sidereal_deg(jd: float, lon_deg: float) -> float:
    """Local Mean Sidereal Time in degrees [0, 360)."""
    d = jd - 2451545.0
    gmst = (280.46061837 + 360.98564736629 * d) % 360.0
    return (gmst + lon_deg) % 360.0


def radec_to_altaz(ra_hours: float, dec_deg: float, lat_deg: float, lon_deg: float, dt_utc: datetime) -> tuple[float, float]:
    """Return (altitude_deg, azimuth_deg) for a celestial target."""
    jd = julian_date(dt_utc)
    lst_deg = local_sidereal_deg(jd, lon_deg)
    ha_rad = ((lst_deg - ra_hours * 15.0) % 360.0) * DEG2RAD
    dec_rad = dec_deg * DEG2RAD
    lat_rad = lat_deg * DEG2RAD

    sin_alt = math.sin(dec_rad) * math.sin(lat_rad) + math.cos(dec_rad) * math.cos(lat_rad) * math.cos(ha_rad)
    sin_alt = max(-1.0, min(1.0, sin_alt))
    alt_rad = math.asin(sin_alt)

    cos_alt = max(1e-9, math.cos(alt_rad))
    cos_az = (math.sin(dec_rad) - math.sin(alt_rad) * math.sin(lat_rad)) / (cos_alt * max(1e-9, math.cos(lat_rad)))
    cos_az = max(-1.0, min(1.0, cos_az))
    az_deg = math.acos(cos_az) * RAD2DEG
    if math.sin(ha_rad) > 0:
        az_deg = 360.0 - az_deg
    return alt_rad * RAD2DEG, az_deg


def sun_radec(dt_utc: datetime) -> tuple[float, float]:
    """Low-precision (~0.01°) solar RA (hours) and Dec (deg)."""
    d = julian_date(dt_utc) - 2451545.0
    g = (357.529 + 0.98560028 * d) % 360.0
    q = (280.459 + 0.98564736 * d) % 360.0
    l_sun = (q + 1.915 * math.sin(g * DEG2RAD) + 0.020 * math.sin(2 * g * DEG2RAD)) % 360.0
    eps = (23.439 - 0.00000036 * d) * DEG2RAD
    l_rad = l_sun * DEG2RAD
    ra_rad = math.atan2(math.cos(eps) * math.sin(l_rad), math.cos(l_rad))
    dec_rad = math.asin(max(-1.0, min(1.0, math.sin(eps) * math.sin(l_rad))))
    return (ra_rad * RAD2DEG / 15.0) % 24.0, dec_rad * RAD2DEG


def moon_position(dt_utc: datetime) -> dict[str, float]:
    """Approximate lunar RA (hours), Dec (deg), and phase illumination %."""
    d = julian_date(dt_utc) - 2451545.0
    L = (218.316 + 13.176396 * d) % 360.0
    M = (134.963 + 13.064993 * d) % 360.0
    F = (93.272 + 13.229350 * d) % 360.0

    lon_ecl = L + 6.289 * math.sin(M * DEG2RAD)
    lat_ecl = 5.128 * math.sin(F * DEG2RAD)
    eps = 23.439 * DEG2RAD

    lon_r = lon_ecl * DEG2RAD
    lat_r = lat_ecl * DEG2RAD

    ra_rad = math.atan2(
        math.sin(lon_r) * math.cos(eps) - math.tan(lat_r) * math.sin(eps),
        math.cos(lon_r),
    )
    dec_rad = math.asin(
        max(-1.0, min(1.0, math.sin(lat_r) * math.cos(eps) + math.cos(lat_r) * math.sin(eps) * math.sin(lon_r)))
    )
    ra_h = (ra_rad * RAD2DEG / 15.0) % 24.0
    dec_d = dec_rad * RAD2DEG

    # Phase illumination via elongation from Sun
    sun_ra, sun_dec = sun_radec(dt_utc)
    elong = angular_separation_deg(ra_h, dec_d, sun_ra, sun_dec)
    illum = (1.0 - math.cos(elong * DEG2RAD)) / 2.0 * 100.0
    return {"ra_hours": ra_h, "dec_deg": dec_d, "illum_pct": round(illum, 1)}


def angular_separation_deg(ra1_h: float, dec1_d: float, ra2_h: float, dec2_d: float) -> float:
    """Great-circle angular distance in degrees between two celestial coordinates."""
    r1, d1 = ra1_h * 15.0 * DEG2RAD, dec1_d * DEG2RAD
    r2, d2 = ra2_h * 15.0 * DEG2RAD, dec2_d * DEG2RAD
    cos_sep = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.acos(max(-1.0, min(1.0, cos_sep))) * RAD2DEG


def get_night_window(
    lat_deg: float,
    lon_deg: float,
    tz_name: str,
    ref_utc: datetime | None = None,
    sun_limit_deg: float = -12.0,
) -> dict[str, Any]:
    """Find tonight's darkness window (nautical/astronomical dusk to dawn) around ref_utc."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    now_utc = (ref_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_local = now_utc.astimezone(tz)

    # Anchor noon of the observing night: if before 6am local, tonight started yesterday noon
    anchor_date = now_local.date() - timedelta(days=1) if now_local.hour < 6 else now_local.date()
    noon_local = datetime(anchor_date.year, anchor_date.month, anchor_date.day, 12, 0, tzinfo=tz)
    noon_utc = noon_local.astimezone(timezone.utc)

    sunset_utc = None
    dusk_utc = None
    astro_dusk_utc = None
    astro_dawn_utc = None
    dawn_utc = None
    sunrise_utc = None

    # Sample every 5 minutes for 24h from local noon
    prev_alt = None
    for step in range(0, 24 * 12 + 1):
        dt = noon_utc + timedelta(minutes=step * 5)
        s_ra, s_dec = sun_radec(dt)
        alt, _ = radec_to_altaz(s_ra, s_dec, lat_deg, lon_deg, dt)
        if prev_alt is not None:
            if prev_alt >= -0.833 > alt and sunset_utc is None:
                sunset_utc = dt
            if prev_alt >= sun_limit_deg > alt and dusk_utc is None:
                dusk_utc = dt
            if prev_alt >= -18.0 > alt and astro_dusk_utc is None:
                astro_dusk_utc = dt
            if prev_alt < -18.0 <= alt and astro_dusk_utc is not None and astro_dawn_utc is None:
                astro_dawn_utc = dt
            if prev_alt < sun_limit_deg <= alt and dusk_utc is not None and dawn_utc is None:
                dawn_utc = dt
            if prev_alt < -0.833 <= alt and sunset_utc is not None and sunrise_utc is None:
                sunrise_utc = dt
        prev_alt = alt

    # Fallbacks for polar summer/winter edge cases
    if dusk_utc is None:
        dusk_utc = noon_utc + timedelta(hours=7)
    if dawn_utc is None:
        dawn_utc = noon_utc + timedelta(hours=17)

    mid_night = dusk_utc + (dawn_utc - dusk_utc) / 2
    moon = moon_position(mid_night)
    moon_alt, _ = radec_to_altaz(moon["ra_hours"], moon["dec_deg"], lat_deg, lon_deg, mid_night)

    def _fmt(dt: datetime | None) -> str | None:
        return dt.astimezone(tz).strftime("%H:%M") if dt else None

    return {
        "night_date": anchor_date.isoformat(),
        "timezone": tz_name,
        "sunset": _fmt(sunset_utc),
        "dusk": _fmt(dusk_utc),
        "astro_dusk": _fmt(astro_dusk_utc),
        "astro_dawn": _fmt(astro_dawn_utc),
        "dawn": _fmt(dawn_utc),
        "sunrise": _fmt(sunrise_utc),
        "dusk_epoch": int(dusk_utc.timestamp()),
        "dawn_epoch": int(dawn_utc.timestamp()),
        "moon_illum_pct": moon["illum_pct"],
        "moon_alt_midnight": round(moon_alt, 1),
    }


def daylight_window_warnings(
    lat_deg: float,
    lon_deg: float,
    tz_name: str,
    start_s: int,
    end_s: int,
) -> list[str]:
    """Warn when a scheduled slot starts before dusk or runs on past dawn (Sun above -12 deg).

    The DWARF 3 follows the schedule as given, so a slot that runs into daylight can
    leave the telescope pointing near the Sun. This only warns; it never changes times.
    """
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    def sun_alt(ep: int) -> float:
        dt = datetime.fromtimestamp(int(ep), tz=timezone.utc)
        s_ra, s_dec = sun_radec(dt)
        return radec_to_altaz(s_ra, s_dec, lat_deg, lon_deg, dt)[0]

    def label(ep: int) -> str:
        return datetime.fromtimestamp(int(ep), tz=timezone.utc).astimezone(tz).strftime("%H:%M")

    warns: list[str] = []
    start_alt = sun_alt(start_s)
    if start_alt > -12.0:
        warns.append(
            f"Starts at {label(start_s)} before the sky is dark (Sun {start_alt:.0f} deg). Check this is intended."
        )

    # Walk the slot (plus the end point). "Past dawn" means the sky was dark and then
    # brightened again before the slot ended.
    points = list(range(int(start_s), int(end_s), 5 * 60)) + [int(end_s)]
    seen_dark = False
    for t in points:
        dark = sun_alt(t) <= -12.0
        if dark:
            seen_dark = True
        elif seen_dark:
            warns.append(
                f"Runs past dawn: the sky brightens (Sun above -12 deg) from about {label(t)}, "
                f"before the slot ends at {label(end_s)}. End the slot before dawn."
            )
            break
    return warns


def evaluate_target_window(
    dso: dict[str, Any],
    lat_deg: float,
    lon_deg: float,
    tz_name: str,
    window_start_s: int,
    window_end_s: int,
    min_alt_deg: float = 25.0,
    weather: dict[str, Any] | None = None,
    mount_mode: str = "alt_az",
) -> dict[str, Any]:
    """Evaluate a single DSO across [window_start_s, window_end_s]."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    ra_h = float(dso["ra_hours"])
    dec_d = float(dso["dec_deg"])
    step_s = 10 * 60  # 10-minute grid

    samples: list[dict[str, Any]] = []
    t = window_start_s - (window_start_s % 60)
    end_clean = window_end_s - (window_end_s % 60)
    if end_clean <= t:
        end_clean = t + 3600

    while t <= end_clean:
        dt_utc = datetime.fromtimestamp(t, tz=timezone.utc)
        alt, az = radec_to_altaz(ra_h, dec_d, lat_deg, lon_deg, dt_utc)
        s_ra, s_dec = sun_radec(dt_utc)
        sun_alt, _ = radec_to_altaz(s_ra, s_dec, lat_deg, lon_deg, dt_utc)
        moon = moon_position(dt_utc)
        m_alt, _ = radec_to_altaz(moon["ra_hours"], moon["dec_deg"], lat_deg, lon_deg, dt_utc)
        m_sep = angular_separation_deg(ra_h, dec_d, moon["ra_hours"], moon["dec_deg"])
        cloud = cloud_cover_at(weather, t)
        samples.append({
            "epoch": t,
            "local_label": dt_utc.astimezone(tz).strftime("%H:%M"),
            "alt": round(alt, 1),
            "az": round(az, 1),
            "sun_alt": round(sun_alt, 1),
            "dark": sun_alt <= -10.0,
            "moon_alt": round(m_alt, 1),
            "moon_illum": moon["illum_pct"],
            "moon_sep": round(m_sep, 1),
            "cloud_pct": cloud,
        })
        t += step_s

    max_alt = max((s["alt"] for s in samples), default=-90.0)
    peak_sample = max(samples, key=lambda s: s["alt"]) if samples else None

    # Find longest contiguous visible (dark & alt >= min_alt) segment
    best_seg: list[dict[str, Any]] = []
    cur_seg: list[dict[str, Any]] = []
    for s in samples:
        if s["dark"] and s["alt"] >= min_alt_deg:
            cur_seg.append(s)
        else:
            if len(cur_seg) > len(best_seg):
                best_seg = cur_seg
            cur_seg = []
    if len(cur_seg) > len(best_seg):
        best_seg = cur_seg

    visible_minutes = max(0, (len(best_seg) - 1) * 10) if len(best_seg) >= 2 else (10 if len(best_seg) == 1 else 0)
    best_start_s = best_seg[0]["epoch"] if best_seg else window_start_s
    best_end_s = best_seg[-1]["epoch"] if best_seg else window_start_s

    # Trim best slot to highest-quality / clearest 60-180 min sub-window if very long
    avg_cloud = None
    if best_seg:
        cloud_vals = [s["cloud_pct"] for s in best_seg if s["cloud_pct"] is not None]
        if cloud_vals:
            avg_cloud = round(sum(cloud_vals) / len(cloud_vals), 1)
    else:
        cloud_vals = [s["cloud_pct"] for s in samples if s["cloud_pct"] is not None]
        if cloud_vals:
            avg_cloud = round(sum(cloud_vals) / len(cloud_vals), 1)

    mid_s = best_seg[len(best_seg) // 2] if best_seg else (peak_sample or samples[0])
    moon_illum = mid_s["moon_illum"]
    moon_sep = mid_s["moon_sep"]
    moon_up = mid_s["moon_alt"] > 0

    # Determine settings & verdict
    rec = recommend_settings(
        dso,
        duration_min=max(30, min(150, visible_minutes or 90)),
        mount_mode=mount_mode,
        moon_illum_pct=moon_illum if moon_up else 0.0,
        moon_sep_deg=moon_sep,
    )

    issues: list[str] = []
    highlights: list[str] = []
    viable = True
    verdict = "great"

    if max_alt < min_alt_deg:
        viable = False
        verdict = "not_recommended"
        if max_alt <= 0:
            issues.append(f"Never rises above the horizon during your window (peak {max_alt:.0f}°).")
        else:
            issues.append(f"Stays too low for clean astrophotography (peaks at {max_alt:.0f}°, below your {min_alt_deg:.0f}° minimum).")
    elif visible_minutes < 30:
        viable = False
        verdict = "not_recommended"
        issues.append(f"Only above {min_alt_deg:.0f}° in dark skies for ~{visible_minutes} min during your window.")
    else:
        b_start_lbl = datetime.fromtimestamp(best_start_s, tz=timezone.utc).astimezone(tz).strftime("%I:%M %p").lstrip("0")
        b_end_lbl = datetime.fromtimestamp(best_end_s, tz=timezone.utc).astimezone(tz).strftime("%I:%M %p").lstrip("0")
        highlights.append(f"Reaches {max_alt:.0f}° altitude; prime window {b_start_lbl}–{b_end_lbl} ({visible_minutes} min).")

    if avg_cloud is not None:
        if avg_cloud >= 75:
            verdict = "not_recommended"
            viable = False
            issues.append(f"Heavy cloud cover forecast (~{avg_cloud:.0f}% clouds) during its window.")
        elif avg_cloud >= 45:
            if verdict == "great":
                verdict = "fair"
            issues.append(f"Partly cloudy forecast (~{avg_cloud:.0f}% clouds) — some frames may be rejected.")
        else:
            highlights.append(f"Clear sky forecast (~{avg_cloud:.0f}% clouds).")

    is_broadband = rec["filter"] != "Duo-Band Filter"
    if moon_up and moon_illum >= 65 and moon_sep < 35 and is_broadband:
        if verdict == "great":
            verdict = "fair"
        issues.append(f"Bright Moon ({moon_illum:.0f}%) is only {moon_sep:.0f}° away — tough for a broadband target.")
    elif moon_up and moon_illum >= 70 and not is_broadband:
        highlights.append(f"Duo-Band filter handles tonight's {moon_illum:.0f}% Moon well.")

    # Composite quality score for ranking recommendations
    score = 0.0
    if viable:
        score += min(50.0, max_alt * 0.7)
        score += min(30.0, visible_minutes / 6.0)
        if avg_cloud is not None:
            score += max(0.0, (100.0 - avg_cloud) * 0.35)
        else:
            score += 20.0
        if moon_up and is_broadband and moon_illum > 60:
            score -= (moon_illum - 50) * 0.3
        if dso.get("showcase"):
            score += 12.0
        mag = dso.get("magnitude")
        if isinstance(mag, (int, float)) and mag < 9.0:
            score += max(0.0, (9.0 - mag) * 1.5)

    return {
        "dso": dso,
        "viable": viable,
        "verdict": verdict,
        "score": round(score, 1),
        "max_alt_deg": round(max_alt, 1),
        "peak_time": peak_sample["local_label"] if peak_sample else None,
        "visible_minutes": visible_minutes,
        "best_start_epoch": best_start_s,
        "best_end_epoch": best_end_s,
        "avg_cloud_pct": avg_cloud,
        "moon_illum_pct": moon_illum,
        "moon_sep_deg": moon_sep,
        "recommended_settings": rec,
        "highlights": highlights,
        "issues": issues,
        "curve": [{"t": s["local_label"], "epoch": s["epoch"], "alt": s["alt"], "cloud": s["cloud_pct"], "dark": s["dark"]} for s in samples],
    }


def _snap_minute(epoch_s: int) -> int:
    return int(epoch_s - (epoch_s % 60))


def build_tonight_plan(
    lat_deg: float,
    lon_deg: float,
    tz_name: str,
    window_start_s: int,
    window_end_s: int,
    weather: dict[str, Any] | None = None,
    mount_mode: str = "alt_az",
    min_alt_deg: float = 25.0,
    max_targets: int = 4,
    requested_dsos: list[dict[str, Any]] | None = None,
    catalog: DSOCatalog | None = None,
) -> dict[str, Any]:
    """Build a conflict-free, 5-min-gapped tonight plan + target verdicts & alternatives."""
    cat = catalog or get_catalog()
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    win_start = _snap_minute(window_start_s)
    win_end = _snap_minute(window_end_s)
    if win_end <= win_start:
        win_end = win_start + 4 * 3600

    # Evaluate showcase candidates for tonight (used both for auto-plan and fallback alternatives)
    showcase = [e for e in cat.entries if e.get("showcase")]
    evaluated_all: list[dict[str, Any]] = []
    for dso in showcase:
        ev = evaluate_target_window(
            dso, lat_deg, lon_deg, tz_name, win_start, win_end,
            min_alt_deg=min_alt_deg, weather=weather, mount_mode=mount_mode,
        )
        evaluated_all.append(ev)
    evaluated_all.sort(key=lambda x: x["score"], reverse=True)

    # If specific target(s) were requested (e.g. "shoot Rosetta today"), evaluate them explicitly
    requested_reports: list[dict[str, Any]] = []
    chosen_pool: list[dict[str, Any]] = []
    if requested_dsos:
        for dso in requested_dsos:
            ev = evaluate_target_window(
                dso, lat_deg, lon_deg, tz_name, win_start, win_end,
                min_alt_deg=min_alt_deg, weather=weather, mount_mode=mount_mode,
            )
            requested_reports.append(ev)
            if ev["viable"]:
                chosen_pool.append(ev)
    else:
        chosen_pool = [ev for ev in evaluated_all if ev["viable"]]

    # Greedily pack non-overlapping slots across [win_start, win_end] with TASK_GAP_MIN gap
    gap_s = TASK_GAP_MIN * 60
    planned_tasks: list[dict[str, Any]] = []
    occupied: list[tuple[int, int]] = []

    def _find_best_slot(ev: dict[str, Any], target_dur_s: int) -> tuple[int, int] | None:
        # Visible interval clamped to user window
        vis_s = max(win_start, _snap_minute(ev["best_start_epoch"]))
        vis_e = min(win_end, _snap_minute(ev["best_end_epoch"]))
        if vis_e - vis_s < 30 * 60:
            return None

        # Carve out already-occupied intervals (+ 5 min gap on both sides)
        free_segs = [(vis_s, vis_e)]
        for occ_s, occ_e in sorted(occupied):
            next_free = []
            for fs, fe in free_segs:
                if occ_e + gap_s <= fs or occ_s - gap_s >= fe:
                    next_free.append((fs, fe))
                else:
                    if occ_s - gap_s - fs >= 30 * 60:
                        next_free.append((fs, occ_s - gap_s))
                    if fe - (occ_e + gap_s) >= 30 * 60:
                        next_free.append((occ_e + gap_s, fe))
            free_segs = next_free

        if not free_segs:
            return None

        # Pick segment closest to peak altitude with enough duration
        peak_epoch = max(ev["curve"], key=lambda p: p["alt"])["epoch"] if ev["curve"] else (vis_s + vis_e) // 2
        best_choice = None
        best_dist = float("inf")
        for fs, fe in free_segs:
            dur = min(target_dur_s, fe - fs)
            if dur < 30 * 60:
                continue
            # Center around peak_epoch inside [fs, fe]
            s = max(fs, min(fe - dur, _snap_minute(peak_epoch - dur // 2)))
            e = _snap_minute(s + dur)
            dist = abs((s + e) // 2 - peak_epoch)
            if dist < best_dist:
                best_dist = dist
                best_choice = (s, e)
        return best_choice

    total_win_min = max(60, (win_end - win_start) // 60)
    if requested_dsos:
        # Allocate generous time to specifically requested target(s)
        per_target_min = max(45, min(180, total_win_min // max(1, len(chosen_pool))))
    else:
        # Split night nicely into 2-4 targets of 75-120 min each
        n_want = max(1, min(max_targets, total_win_min // 75 or 1))
        per_target_min = max(60, min(130, (total_win_min - (n_want - 1) * TASK_GAP_MIN) // n_want))

    used_desigs: set[str] = set()
    limit = len(chosen_pool) if requested_dsos else max_targets
    for ev in chosen_pool:
        if len(planned_tasks) >= limit:
            break
        desig = ev["dso"]["designation"]
        if desig in used_desigs:
            continue
        slot = _find_best_slot(ev, per_target_min * 60)
        if not slot:
            continue
        s_ep, e_ep = slot
        occupied.append((s_ep, e_ep))
        used_desigs.add(desig)

        dur_min = (e_ep - s_ep) // 60
        rec = recommend_settings(
            ev["dso"],
            duration_min=dur_min,
            mount_mode=mount_mode,
            moon_illum_pct=ev["moon_illum_pct"],
            moon_sep_deg=ev["moon_sep_deg"],
        )
        start_local = datetime.fromtimestamp(s_ep, tz=timezone.utc).astimezone(tz)
        end_local = datetime.fromtimestamp(e_ep, tz=timezone.utc).astimezone(tz)

        planned_tasks.append({
            "name": ev["dso"]["friendlyName"],
            "designation": desig,
            "ra_hours": ev["dso"]["ra_hours"],
            "dec_deg": ev["dso"]["dec_deg"],
            "ra_hms": ev["dso"]["ra_hms"],
            "dec_dms": ev["dso"]["dec_dms"],
            "type": ev["dso"]["type"],
            "date": start_local.strftime("%Y-%m-%d"),
            "start_time": start_local.strftime("%H:%M"),
            "end_time": end_local.strftime("%H:%M"),
            "start_epoch": s_ep,
            "end_epoch": e_ep,
            "duration_min": dur_min,
            "filter": rec["filter"],
            "filter_index": rec["filterModeIndex"],
            "shutter": rec["shutter"],
            "shutter_index": rec["shutterIndex"],
            "gain": rec["gain"],
            "gain_index": rec["gainIndex"],
            "frames": rec["frames"],
            "mosaic": rec["mosaic"],
            "horizontal_scale": rec["horizontalScale"],
            "vertical_scale": rec["verticalScale"],
            "max_alt_deg": ev["max_alt_deg"],
            "avg_cloud_pct": ev["avg_cloud_pct"],
            "verdict": ev["verdict"],
            "reasoning": rec["reasoning"],
            "highlights": ev["highlights"],
            "issues": ev["issues"],
            "curve": ev["curve"],
            "warnings": [],
        })

    planned_tasks.sort(key=lambda x: x["start_epoch"])

    # Build top recommendations list (for when requested target isn't great tonight, or as extras)
    requested_desigs = {r["dso"]["designation"] for r in requested_reports}
    recommendations = []
    for ev in evaluated_all:
        if not ev["viable"] or ev["dso"]["designation"] in requested_desigs:
            continue
        b_start = datetime.fromtimestamp(ev["best_start_epoch"], tz=timezone.utc).astimezone(tz)
        b_end = datetime.fromtimestamp(ev["best_end_epoch"], tz=timezone.utc).astimezone(tz)
        recommendations.append({
            "name": ev["dso"]["friendlyName"],
            "designation": ev["dso"]["designation"],
            "type": ev["dso"]["type"],
            "constellation": ev["dso"]["constellation"],
            "max_alt_deg": ev["max_alt_deg"],
            "visible_minutes": ev["visible_minutes"],
            "best_window": f"{b_start.strftime('%H:%M')}–{b_end.strftime('%H:%M')}",
            "avg_cloud_pct": ev["avg_cloud_pct"],
            "verdict": ev["verdict"],
            "score": ev["score"],
            "filter": ev["recommended_settings"]["filter"],
            "shutter": ev["recommended_settings"]["shutter"],
            "gain": ev["recommended_settings"]["gain"],
            "frames": ev["recommended_settings"]["frames"],
            "reasoning": ev["recommended_settings"]["reasoning"],
        })
        if len(recommendations) >= 6:
            break

    return {
        "tasks": planned_tasks,
        "requested_reports": requested_reports,
        "recommendations": recommendations,
        "window_start_epoch": win_start,
        "window_end_epoch": win_end,
    }
