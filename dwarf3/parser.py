"""Intelligent text parser: handles pasted schedule tables (TSV/CSV/Markdown) AND natural-language target requests."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from dwarf3.astronomy import build_tonight_plan, daylight_window_warnings, evaluate_target_window
from dwarf3.catalog import DSOCatalog, format_dec_dms, format_ra_hms, get_catalog, parse_dec_deg, parse_ra_hours
from dwarf3.tables import (
    TASK_GAP_MIN,
    estimate_duration_min,
    estimate_frames,
    normalize_filter,
    normalize_gain,
    normalize_shutter,
    recommend_settings,
)

# Time pattern: e.g. "7:35–8:55 pm", "11:15 pm–12:45 am", "21:30 - 23:00", "9:00 pm to 11:10 pm"
_TIME_TOKEN = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?"
_TIME_RANGE_RE = re.compile(
    rf"{_TIME_TOKEN}\s*(?:–|—|-|\bto\b)\s*{_TIME_TOKEN}",
    re.I,
)
_SINGLE_TIME_RE = re.compile(r"\b(?:at|from|start(?:ing)?)\s+" + _TIME_TOKEN + r"\b", re.I)
_DURATION_RE = re.compile(r"\b(?:for\s+)?(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?|m)\b", re.I)
_SHUTTER_RE = re.compile(r"\b(\d+(?:/\d+|\.\d+)?)\s*(?:sec(?:ond)?s?|s)\b", re.I)
_GAIN_RE = re.compile(r"\bgain\s*[:=]?\s*(\d+)\b", re.I)
_FRAMES_RE = re.compile(r"\b(\d+)\s*(?:frames?|shots?|subs?|exposures?|imgs?)\b", re.I)
_MOSAIC_RE = re.compile(r"\bmosaic\s*(?:(\d+(?:\.\d+)?)\s*%?\s*[x×]\s*(\d+(?:\.\d+)?)\s*%?)?", re.I)
_FILTER_RE = re.compile(r"\b(duo[- ]?band(?:\s+filter)?|dual[- ]?band|astro(?:\s+filter)?|vis(?:ible)?(?:\s+filter)?|ir[- ]?cut)\b", re.I)


def _to_24h(hour: int, minute: int, meridiem: str | None) -> tuple[int, int]:
    if meridiem:
        m = meridiem.lower()
        if m == "pm" and hour != 12:
            hour += 12
        elif m == "am" and hour == 12:
            hour = 0
    return hour % 24, minute % 60


def parse_time_range(text: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Parse a time range like '7:35–8:55 pm' or '11:15 pm–12:45 am' -> ((sh, sm), (eh, em))."""
    m = _TIME_RANGE_RE.search(text)
    if not m:
        return None
    sh_raw, sm_raw, s_ampm, eh_raw, em_raw, e_ampm = m.groups()
    sh = int(sh_raw)
    sm = int(sm_raw or 0)
    eh = int(eh_raw)
    em = int(em_raw or 0)

    # Inherit meridiem when only the end time specifies am/pm (e.g. "7:35–8:55 pm" or "1:10–3:25 am")
    if not s_ampm and e_ampm:
        # If end is pm and start <= end (e.g. 7:35–8:55 pm or 9:00–11:10 pm), start is also pm;
        # If end is am and start <= end (e.g. 1:10–3:25 am), start is also am;
        # If start > end (e.g. 11:15–12:45 am), start is the opposite meridiem (pm)!
        if sh <= eh or (eh == 12 and e_ampm.lower() == "pm"):
            s_ampm = e_ampm
        else:
            s_ampm = "pm" if e_ampm.lower() == "am" else "am"
    elif s_ampm and not e_ampm:
        e_ampm = s_ampm

    return _to_24h(sh, sm, s_ampm), _to_24h(eh, em, e_ampm)


def _is_header_row(cells: list[str]) -> bool:
    joined = " ".join(c.lower().strip() for c in cells)
    header_words = sum(
        1 for w in ("time", "target", "object", "filter", "shutter", "exposure", "gain", "frames", "count", "mode")
        if re.search(rf"\b{w}\b", joined)
    )
    return header_words >= 2 and not _TIME_RANGE_RE.search(joined)


def _split_table_row(line: str) -> list[str] | None:
    """Split a TSV, Markdown pipe, CSV, or multi-space row into columns."""
    s = line.strip()
    if not s:
        return None
    # Skip markdown separator rows like |---|---|
    if re.match(r"^[\|\-\s:]+$", s):
        return []
    if "\t" in s:
        return [c.strip() for c in s.split("\t") if c.strip() != ""]
    if "|" in s and s.count("|") >= 2:
        return [c.strip() for c in s.strip("|").split("|")]
    if s.count(",") >= 3:
        return [c.strip() for c in s.split(",")]
    # Multi-space separated table (2+ spaces between columns)
    parts = [p.strip() for p in re.split(r"\s{2,}", s) if p.strip()]
    if len(parts) >= 3:
        return parts
    return None


def _resolve_night_datetimes(
    start_hm: tuple[int, int],
    end_hm: tuple[int, int],
    night_date: datetime,
    tz: Any,
    prev_end_dt: datetime | None,
) -> tuple[datetime, datetime]:
    """Place (start_hm, end_hm) onto the correct evening/next-morning date for a single observing night."""
    base = datetime(night_date.year, night_date.month, night_date.day, start_hm[0], start_hm[1], tzinfo=tz)
    # Observing night convention: hours 00:00..11:59 belong to the morning after night_date
    if start_hm[0] < 12:
        base += timedelta(days=1)

    # If sequential task appears earlier than previous task end by >6h, bump a day
    if prev_end_dt is not None and base < prev_end_dt - timedelta(hours=6):
        base += timedelta(days=1)

    end_dt = datetime(base.year, base.month, base.day, end_hm[0], end_hm[1], tzinfo=tz)
    if end_dt <= base:
        end_dt += timedelta(days=1)
    return base, end_dt


def _parse_tabular_schedule(
    text: str,
    night_date_str: str,
    tz_name: str,
    lat_deg: float,
    lon_deg: float,
    min_alt_deg: float,
    weather: dict[str, Any] | None,
    mount_mode: str,
    catalog: DSOCatalog,
) -> dict[str, Any] | None:
    """Try parsing text as a schedule table or line-by-line timed schedule."""
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    night_dt = datetime.strptime(night_date_str, "%Y-%m-%d")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return None

    col_map: dict[str, int] = {}
    tasks: list[dict[str, Any]] = []
    global_warnings: list[str] = []
    prev_end_dt: datetime | None = None
    last_resolved_dso: dict[str, Any] | None = None
    seen_named_dsos: dict[str, dict[str, Any]] = {}

    timed_rows_found = 0
    for line in lines:
        cells = _split_table_row(line)
        if cells == []:
            continue  # markdown separator
        if cells and _is_header_row(cells):
            # Map header column indices dynamically
            col_map = {}
            for idx, h in enumerate(cells):
                hl = h.lower()
                if "time" in hl or "window" in hl:
                    col_map["time"] = idx
                elif "target" in hl or "object" in hl or "dso" in hl or "name" in hl:
                    col_map["target"] = idx
                elif "filter" in hl or "mode" in hl:
                    col_map["filter"] = idx
                elif "shutter" in hl or "exp" in hl:
                    col_map["shutter"] = idx
                elif "gain" in hl:
                    col_map["gain"] = idx
                elif "frame" in hl or "count" in hl or "shot" in hl or "sub" in hl:
                    col_map["frames"] = idx
                elif "mosaic" in hl:
                    col_map["mosaic"] = idx
                elif hl == "ra":
                    col_map["ra"] = idx
                elif hl == "dec":
                    col_map["dec"] = idx
            continue

        # Check whether this line carries a time range or structured columns
        time_range = parse_time_range(line)
        if not time_range and not (cells and col_map):
            continue

        timed_rows_found += 1
        row_warnings: list[str] = []

        raw_target = ""
        raw_filter = None
        raw_shutter = None
        raw_gain = None
        raw_frames = None
        raw_mosaic = None
        raw_ra = None
        raw_dec = None

        if cells and len(cells) >= 2:
            if col_map:
                def _get(k: str) -> str | None:
                    i = col_map.get(k)
                    return cells[i] if i is not None and i < len(cells) else None

                time_cell = _get("time") or line
                time_range = parse_time_range(time_cell) or time_range
                raw_target = _get("target") or ""
                raw_filter = _get("filter")
                raw_shutter = _get("shutter")
                raw_gain = _get("gain")
                raw_frames = _get("frames")
                raw_mosaic = _get("mosaic")
                raw_ra = _get("ra")
                raw_dec = _get("dec")
            else:
                # Infer columns from positional order: Time | Target | [Filter] | [Shutter] | [Gain] | [Frames]
                # Find which cell holds the time range
                time_idx = next((i for i, c in enumerate(cells) if parse_time_range(c)), 0)
                other_cells = [c for i, c in enumerate(cells) if i != time_idx]
                if other_cells:
                    raw_target = other_cells[0]
                for c in other_cells[1:]:
                    if _FILTER_RE.search(c) and raw_filter is None:
                        raw_filter = c
                    elif (_SHUTTER_RE.search(c) or "/" in c) and raw_shutter is None:
                        raw_shutter = c
                    elif _MOSAIC_RE.search(c) and raw_mosaic is None:
                        raw_mosaic = c
                    elif re.fullmatch(r"\d+", c.strip()):
                        num = int(c.strip())
                        # Heuristic: gain comes before frames and is typically <= 240
                        if raw_gain is None and num <= 240:
                            raw_gain = c
                        elif raw_frames is None:
                            raw_frames = c
                    elif _GAIN_RE.search(c):
                        raw_gain = _GAIN_RE.search(c).group(1)
                    elif _FRAMES_RE.search(c):
                        raw_frames = _FRAMES_RE.search(c).group(1)
        else:
            # Free-form single line with a time range, e.g.:
            # "M42 Orion Nebula, 21:30 to 23:00, 15s, gain 60, Duo-Band, 180 frames"
            rem = _TIME_RANGE_RE.sub(" ", line)
            fm = _FILTER_RE.search(rem)
            if fm:
                raw_filter = fm.group(1)
                rem = rem[:fm.start()] + " " + rem[fm.end():]
            gm = _GAIN_RE.search(rem)
            if gm:
                raw_gain = gm.group(1)
                rem = rem[:gm.start()] + " " + rem[gm.end():]
            frm = _FRAMES_RE.search(rem)
            if frm:
                raw_frames = frm.group(1)
                rem = rem[:frm.start()] + " " + rem[frm.end():]
            sm = _SHUTTER_RE.search(rem)
            if sm:
                raw_shutter = sm.group(1)
                rem = rem[:sm.start()] + " " + rem[sm.end():]
            mm = _MOSAIC_RE.search(rem)
            if mm:
                raw_mosaic = mm.group(0)
                rem = rem[:mm.start()] + " " + rem[mm.end():]
            raw_target = re.sub(r"[,;|]+", " ", rem).strip(" -–—,:;")

        if not time_range:
            row_warnings.append("Could not parse time range for this line.")
            continue

        start_dt, end_dt = _resolve_night_datetimes(time_range[0], time_range[1], night_dt, tz, prev_end_dt)
        start_ep = int(start_dt.astimezone(timezone.utc).timestamp())
        end_ep = int(end_dt.astimezone(timezone.utc).timestamp())
        start_ep -= start_ep % 60
        end_ep -= end_ep % 60
        dur_min = max(1, (end_ep - start_ep) // 60)

        # Check 5-min gap vs previous task
        if prev_end_dt is not None:
            gap_min = int((start_dt - prev_end_dt).total_seconds() // 60)
            if gap_min < 0:
                row_warnings.append(f"Overlaps previous target by {-gap_min} min — DWARF 3 requires at least {TASK_GAP_MIN} min gap.")
            elif gap_min < TASK_GAP_MIN:
                row_warnings.append(f"Only {gap_min} min gap after previous target (DWARF 3 recommends ≥ {TASK_GAP_MIN} min).")
        prev_end_dt = end_dt

        # Resolve target DSO (also handles "Christmas Tree again" / back-references)
        dso, conf = catalog.resolve(raw_target)
        if dso is None:
            cleaned_ref = re.sub(r"\b(again|same|repeat|cont\.?|part\s*\d+)\b", "", raw_target, flags=re.I).strip().lower()
            if not cleaned_ref and last_resolved_dso:
                dso, conf = last_resolved_dso, 0.95
            else:
                for prev_label, prev_dso in seen_named_dsos.items():
                    if cleaned_ref and (cleaned_ref in prev_label or prev_label in cleaned_ref):
                        dso, conf = prev_dso, 0.95
                        break

        ra_h = parse_ra_hours(raw_ra) if raw_ra else (dso["ra_hours"] if dso else None)
        dec_d = parse_dec_deg(raw_dec) if raw_dec else (dso["dec_deg"] if dso else None)

        if dso:
            last_resolved_dso = dso
            seen_named_dsos[raw_target.lower()] = dso
            seen_named_dsos[dso["friendlyName"].lower()] = dso
        else:
            row_warnings.append(f"Could not find '{raw_target}' in DSO catalog — please pick target or enter RA/Dec.")

        # Normalize or auto-recommend Filter / Shutter / Gain / Frames
        rec = recommend_settings(dso, duration_min=dur_min, mount_mode=mount_mode) if dso else None

        if raw_filter:
            f_name, f_idx, f_warn = normalize_filter(raw_filter)
            if f_warn:
                row_warnings.append(f_warn)
        elif rec:
            f_name, f_idx = rec["filter"], rec["filterModeIndex"]
        else:
            f_name, f_idx, _ = normalize_filter("Astro Filter")

        if raw_shutter:
            s_name, s_idx, s_sec, s_warn = normalize_shutter(raw_shutter)
            if s_warn:
                row_warnings.append(s_warn)
        elif rec:
            s_name, s_idx, s_sec = rec["shutter"], rec["shutterIndex"], rec["shutterSeconds"]
        else:
            s_name, s_idx, s_sec, _ = normalize_shutter("15")

        if raw_gain is not None and str(raw_gain).strip() != "":
            g_name, g_idx, g_warn = normalize_gain(raw_gain)
            if g_warn:
                row_warnings.append(g_warn)
        elif rec:
            g_name, g_idx = rec["gain"], rec["gainIndex"]
        else:
            g_name, g_idx, _ = normalize_gain(60)

        if raw_frames is not None and re.search(r"\d+", str(raw_frames)):
            frames = int(re.search(r"\d+", str(raw_frames)).group(0))
        else:
            frames = estimate_frames(dur_min, s_sec)

        mosaic = False
        h_scale = 100
        v_scale = 100
        if raw_mosaic:
            mm = _MOSAIC_RE.search(str(raw_mosaic))
            if mm:
                mosaic = True
                if mm.group(1) and mm.group(2):
                    hv, vv = float(mm.group(1)), float(mm.group(2))
                    h_scale = int(round(hv * 100 if hv <= 3.0 else hv))
                    v_scale = int(round(vv * 100 if vv <= 3.0 else vv))
                    h_scale = max(100, min(180, h_scale))
                    v_scale = max(100, min(180, v_scale))
                else:
                    h_scale, v_scale = 130, 130

        # Warn if this slot starts before dusk or runs past dawn.
        row_warnings.extend(daylight_window_warnings(lat_deg, lon_deg, tz_name, start_ep, end_ep))

        # Evaluate astronomical visibility & cloud cover for this exact scheduled slot!
        ev = None
        if dso:
            ev = evaluate_target_window(
                dso, lat_deg, lon_deg, tz_name, start_ep, end_ep,
                min_alt_deg=min_alt_deg, weather=weather, mount_mode=mount_mode,
            )
            if not ev["viable"]:
                row_warnings.extend(ev["issues"])

        # Preserve a clean display name (if user wrote "Christmas Tree again", show "Christmas Tree (NGC 2264)")
        clean_name = dso["friendlyName"] if dso else raw_target
        if re.search(r"\bagain\b", raw_target, re.I) and dso:
            clean_name = f"{dso['friendlyName']} (Part 2)"

        tasks.append({
            "name": clean_name,
            "raw_target": raw_target,
            "designation": dso["designation"] if dso else "",
            "ra_hours": ra_h,
            "dec_deg": dec_d,
            "ra_hms": format_ra_hms(ra_h) if ra_h is not None else "",
            "dec_dms": format_dec_dms(dec_d) if dec_d is not None else "",
            "type": dso["type"] if dso else "",
            "date": start_dt.strftime("%Y-%m-%d"),
            "start_time": start_dt.strftime("%H:%M"),
            "end_time": end_dt.strftime("%H:%M"),
            "start_epoch": start_ep,
            "end_epoch": end_ep,
            "duration_min": dur_min,
            "filter": f_name,
            "filter_index": f_idx,
            "shutter": s_name,
            "shutter_index": s_idx,
            "gain": g_name,
            "gain_index": g_idx,
            "frames": frames,
            "mosaic": mosaic,
            "horizontal_scale": h_scale,
            "vertical_scale": v_scale,
            "max_alt_deg": ev["max_alt_deg"] if ev else None,
            "avg_cloud_pct": ev["avg_cloud_pct"] if ev else None,
            "verdict": ev["verdict"] if ev else "fair",
            "reasoning": rec["reasoning"] if rec else "",
            "highlights": ev["highlights"] if ev else [],
            "issues": ev["issues"] if ev else [],
            "curve": ev["curve"] if ev else [],
            "warnings": row_warnings,
        })

    if timed_rows_found == 0 or not tasks:
        return None

    return {
        "mode": "table_schedule",
        "summary": f"Parsed {len(tasks)} scheduled target(s) from your text. Review & confirm before syncing to DWARF 3.",
        "tasks": tasks,
        "requested_reports": [],
        "recommendations": [],
        "warnings": global_warnings,
    }


def _extract_nl_targets(text: str, catalog: DSOCatalog) -> list[dict[str, Any]]:
    """Extract one or more DSO targets from a natural-language sentence like 'I need to shoot Rosetta today'."""
    found: list[dict[str, Any]] = []
    seen: set[str] = set()

    # 1. Explicit catalog codes anywhere (M31, NGC 2237, IC 434, etc.)
    for cat_code, num in re.findall(r"\b(M|NGC|IC|C|SH2)\s*[- ]?\s*(\d+[A-Z]?)\b", text, re.I):
        dso = catalog.get_by_designation(f"{cat_code} {num}")
        if dso and dso["designation"] not in seen:
            found.append(dso)
            seen.add(dso["designation"])

    # 2. Strip command boilerplate and split by "and", "+", ",", "then"
    cleaned = re.sub(
        r"\b(i\s+want\s+to|i\s+need\s+to|please|can\s+you|let'?s|shoot|capture|image|photograph|schedule|plan|observe|target|point\s+to|today|tonight|this\s+evening|for\s+me|the|a|an|with|using|filter|shutter|gain|frames?|shots?|hours?|hrs?|mins?|minutes?|at|from|to|until)\b",
        " ",
        text,
        flags=re.I,
    )
    cleaned = _TIME_RANGE_RE.sub(" ", cleaned)
    cleaned = _SHUTTER_RE.sub(" ", cleaned)
    cleaned = _GAIN_RE.sub(" ", cleaned)
    cleaned = _FRAMES_RE.sub(" ", cleaned)
    cleaned = _FILTER_RE.sub(" ", cleaned)
    cleaned = _DURATION_RE.sub(" ", cleaned)
    cleaned = re.sub(r"\b\d+\b", " ", cleaned)

    chunks = [c.strip(" .!?,;:-") for c in re.split(r"\b(?:and|then|plus)\b|[,+&;/]", cleaned, flags=re.I) if c.strip(" .!?,;:-")]
    for chunk in chunks:
        if len(chunk) < 3:
            continue
        dso, conf = catalog.resolve(chunk)
        if dso and conf >= 0.72 and dso["designation"] not in seen:
            found.append(dso)
            seen.add(dso["designation"])
        else:
            # Try individual 1-2 word n-grams inside chunk (handles "rosetta nebula tonight")
            words = chunk.split()
            for n in (3, 2, 1):
                for i in range(0, len(words) - n + 1):
                    gram = " ".join(words[i:i + n])
                    if len(gram) < 4:
                        continue
                    dso2, conf2 = catalog.resolve(gram)
                    if dso2 and conf2 >= 0.76 and dso2["designation"] not in seen:
                        found.append(dso2)
                        seen.add(dso2["designation"])

    return found


def parse_user_request(
    text: str,
    night_date_str: str,
    tz_name: str,
    lat_deg: float,
    lon_deg: float,
    window_start_s: int,
    window_end_s: int,
    min_alt_deg: float = 25.0,
    weather: dict[str, Any] | None = None,
    mount_mode: str = "alt_az",
    catalog: DSOCatalog | None = None,
) -> dict[str, Any]:
    """Unified entry point: parses pasted tables OR natural-language requests like 'shoot Rosetta today'."""
    cat = catalog or get_catalog()
    raw = (text or "").strip()
    if not raw:
        return {
            "mode": "empty",
            "summary": "Enter a schedule table or type what you want to shoot (e.g. 'Shoot Rosetta tonight').",
            "tasks": [],
            "requested_reports": [],
            "recommendations": [],
            "warnings": [],
        }

    # 1. Content-based parser first (v1.0.1): recognises every value by content, not column position
    from dwarf3.content_parser import parse_content_schedule
    content_result = parse_content_schedule(
        raw, night_date_str, tz_name, lat_deg, lon_deg, min_alt_deg, weather, mount_mode, cat
    )
    if content_result is not None:
        return content_result

    # 1b. Legacy structured/timed table parser
    table_result = _parse_tabular_schedule(
        raw, night_date_str, tz_name, lat_deg, lon_deg, min_alt_deg, weather, mount_mode, cat
    )
    if table_result is not None:
        return table_result

    # 2. Natural-language target request ("I need to shoot Rosetta today", "Orion and Andromeda")
    targets = _extract_nl_targets(raw, cat)
    if not targets:
        # Still offer tonight's recommendations!
        plan = build_tonight_plan(
            lat_deg, lon_deg, tz_name, window_start_s, window_end_s,
            weather=weather, mount_mode=mount_mode, min_alt_deg=min_alt_deg, catalog=cat,
        )
        return {
            "mode": "unrecognized",
            "summary": f"Couldn't match a deep-sky object in \"{raw}\". Try a catalog name (like M31, NGC 2237, Rosette, Orion, Pleiades) or pick from tonight's top targets below.",
            "tasks": [],
            "requested_reports": [],
            "recommendations": plan["recommendations"],
            "warnings": ["No matching deep-sky target recognized."],
        }

    # Extract any explicit overrides mentioned in the sentence (e.g. "gain 80", "30s", "duo-band", "for 2 hours")
    override_filter = _FILTER_RE.search(raw)
    override_shutter = _SHUTTER_RE.search(raw)
    override_gain = _GAIN_RE.search(raw)
    override_frames = _FRAMES_RE.search(raw)
    override_dur = _DURATION_RE.search(raw)

    plan = build_tonight_plan(
        lat_deg, lon_deg, tz_name, window_start_s, window_end_s,
        weather=weather, mount_mode=mount_mode, min_alt_deg=min_alt_deg,
        requested_dsos=targets, catalog=cat,
    )

    # Apply explicit user overrides onto generated tasks
    for tk in plan["tasks"]:
        if override_filter:
            f_n, f_i, _ = normalize_filter(override_filter.group(1))
            tk["filter"], tk["filter_index"] = f_n, f_i
        if override_shutter:
            s_n, s_i, s_s, _ = normalize_shutter(override_shutter.group(1))
            tk["shutter"], tk["shutter_index"] = s_n, s_i
            tk["frames"] = estimate_frames(tk["duration_min"], s_s)
        if override_gain:
            g_n, g_i, _ = normalize_gain(override_gain.group(1))
            tk["gain"], tk["gain_index"] = g_n, g_i
        if override_dur:
            val = float(override_dur.group(1))
            unit = override_dur.group(2).lower()
            dur_m = int(round(val * 60 if unit.startswith("h") else val))
            dur_m = max(15, min(360, dur_m))
            tk["duration_min"] = dur_m
            tk["end_epoch"] = tk["start_epoch"] + dur_m * 60
            tz = ZoneInfo(tz_name)
            tk["end_time"] = datetime.fromtimestamp(tk["end_epoch"], tz=timezone.utc).astimezone(tz).strftime("%H:%M")
            _, _, s_s, _ = normalize_shutter(tk["shutter"])
            tk["frames"] = estimate_frames(dur_m, s_s)
        if override_frames:
            tk["frames"] = int(override_frames.group(1))
            _, _, s_s, _ = normalize_shutter(tk["shutter"])
            if not override_dur:
                dur_m = estimate_duration_min(tk["frames"], s_s)
                tk["duration_min"] = dur_m
                tk["end_epoch"] = tk["start_epoch"] + dur_m * 60
                tz = ZoneInfo(tz_name)
                tk["end_time"] = datetime.fromtimestamp(tk["end_epoch"], tz=timezone.utc).astimezone(tz).strftime("%H:%M")

    # Build a clear conversational summary explaining whether tonight works!
    reports = plan["requested_reports"]
    not_viable = [r for r in reports if not r["viable"]]
    viable = [r for r in reports if r["viable"]]

    summary_parts: list[str] = []
    for r in viable:
        name = r["dso"]["friendlyName"]
        rec = r["recommended_settings"]
        hl = " ".join(r["highlights"])
        summary_parts.append(
            f"{name} works tonight! Recommended: {rec['filter']}, {rec['shutter']}s, Gain {rec['gain']}. {hl}"
        )
    for r in not_viable:
        name = r["dso"]["friendlyName"]
        iss = " ".join(r["issues"])
        summary_parts.append(
            f"{name} may not work well tonight: {iss} See recommended alternatives below."
        )

    return {
        "mode": "smart_request",
        "summary": " ".join(summary_parts),
        "tasks": plan["tasks"],
        "requested_reports": [
            {
                "name": r["dso"]["friendlyName"],
                "designation": r["dso"]["designation"],
                "type": r["dso"]["type"],
                "viable": r["viable"],
                "verdict": r["verdict"],
                "max_alt_deg": r["max_alt_deg"],
                "visible_minutes": r["visible_minutes"],
                "avg_cloud_pct": r["avg_cloud_pct"],
                "highlights": r["highlights"],
                "issues": r["issues"],
                "recommended_settings": r["recommended_settings"],
            }
            for r in reports
        ],
        "recommendations": plan["recommendations"],
        "warnings": [i for r in not_viable for i in r["issues"]],
    }
