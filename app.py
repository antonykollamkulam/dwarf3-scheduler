"""DWARF 3 Smart Scheduler — FastAPI backend & mobile-first PWA server."""
from __future__ import annotations

import asyncio
import socket
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from dwarf3.astronomy import build_tonight_plan, daylight_window_warnings, evaluate_target_window, get_night_window
from dwarf3.catalog import format_dec_dms, format_ra_hms, get_catalog
from dwarf3.client import Dwarf3Client, build_wire_schedule, is_too_early_for_device
from dwarf3.parser import parse_user_request
from dwarf3.storage import LocalStore
from dwarf3.tables import (
    ALLOWED_FILTERS_D3,
    ALLOWED_GAINS_D3,
    ASTRO_SHUTTER_OPTIONS,
    TASK_GAP_MIN,
    estimate_frames,
    normalize_filter,
    normalize_gain,
    normalize_shutter,
    recommend_settings,
)
from dwarf3.weather import fetch_sky_forecast, geocode_city

STATIC_DIR = Path(__file__).resolve().parent / "static"
store = LocalStore()
dwarf_client = Dwarf3Client(store)

# Lightweight in-memory weather cache (15 min TTL per lat/lon)
_weather_cache: dict[str, tuple[float, dict[str, Any]]] = {}


async def _get_weather_cached(lat: float, lon: float, tz_name: str, force: bool = False) -> dict[str, Any]:
    key = f"{round(lat, 2)}:{round(lon, 2)}:{tz_name}"
    now = time.time()
    if not force and key in _weather_cache:
        ts, data = _weather_cache[key]
        if now - ts < 900:
            return data
    data = await fetch_sky_forecast(lat, lon, tz_name)
    _weather_cache[key] = (now, data)
    return data


def _window_epochs_from_hm(
    night_date_str: str,
    start_hm: str,
    end_hm: str,
    tz_name: str,
) -> tuple[int, int]:
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    d = datetime.strptime(night_date_str, "%Y-%m-%d")
    sh, sm = [int(x) for x in start_hm.split(":")[:2]]
    eh, em = [int(x) for x in end_hm.split(":")[:2]]

    start_dt = datetime(d.year, d.month, d.day, sh, sm, tzinfo=tz)
    if sh < 12:
        start_dt += timedelta(days=1)
    end_dt = datetime(start_dt.year, start_dt.month, start_dt.day, eh, em, tzinfo=tz)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return int(start_dt.astimezone(timezone.utc).timestamp()), int(end_dt.astimezone(timezone.utc).timestamp())


async def _pending_sync_background_loop() -> None:
    """Periodically auto-sync deferred (>12h) schedules once they enter the 12h DWARF 3 window."""
    while True:
        await asyncio.sleep(60)
        try:
            items = store.load_queue()
            if not items:
                continue
            now_s = int(time.time())
            changed = False
            remaining = []
            for item in items:
                wire = item.get("wire_schedule")
                if not wire or item.get("status") != "pending":
                    remaining.append(item)
                    continue
                if is_too_early_for_device(int(wire.get("start_time", 0)), now_s):
                    remaining.append(item)
                    continue
                if int(wire.get("end_time", 0)) <= now_s:
                    item["status"] = "expired"
                    item["last_error"] = "Schedule window already ended."
                    remaining.append(item)
                    changed = True
                    continue
                res = await dwarf_client.sync_schedule(wire)
                if res.get("ok"):
                    changed = True
                else:
                    item["last_error"] = res.get("error")
                    remaining.append(item)
                    changed = True
            if changed:
                store.save_queue(remaining)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_pending_sync_background_loop())
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="DWARF 3 Smart Scheduler", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------

class SettingsUpdate(BaseModel):
    dwarf_ip: str | None = None
    ws_port: int | None = None
    http_port: int | None = None
    device_id: int | None = None
    simulator_mode: bool | None = None
    latitude: float | None = None
    longitude: float | None = None
    city_name: str | None = None
    timezone: str | None = None
    mount_mode: str | None = None
    min_alt_deg: float | None = None
    night_vision: bool | None = None


class ParseRequest(BaseModel):
    text: str
    night_date: str | None = None
    start_time: str | None = None
    end_time: str | None = None
    mount_mode: str | None = None


class AutoPlanRequest(BaseModel):
    night_date: str | None = None
    start_time: str
    end_time: str
    max_targets: int = Field(default=4, ge=1, le=8)
    mount_mode: str | None = None


class EvaluateTaskRequest(BaseModel):
    name: str = ""
    designation: str = ""
    ra_hours: float | None = None
    dec_deg: float | None = None
    date: str
    start_time: str
    end_time: str
    filter: str = ""
    shutter: str = ""
    gain: str = ""
    frames: int | None = None
    mosaic: bool = False
    horizontal_scale: int = 100
    vertical_scale: int = 100
    push_blocked: bool = False
    auto_recommend: bool = False
    mount_mode: str | None = None


class SyncTaskInput(BaseModel):
    name: str
    designation: str = ""
    ra_hours: float
    dec_deg: float
    start_epoch: int
    end_epoch: int
    filter: str
    shutter: str
    gain: str
    frames: int = 0
    mosaic: bool = False
    horizontal_scale: int = 100
    vertical_scale: int = 100


class SyncRequest(BaseModel):
    schedule_name: str = "Tonight's Plan"
    tasks: list[SyncTaskInput]
    replace: bool = False
    queue_if_offline: bool = True
    force_queue: bool = False


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/manifest.json")
async def manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/api/bootstrap")
async def bootstrap(refresh_weather: bool = False) -> dict[str, Any]:
    cfg = store.load_settings()
    lat = float(cfg["latitude"])
    lon = float(cfg["longitude"])
    tz_name = str(cfg["timezone"])

    night = get_night_window(lat, lon, tz_name)
    weather, dev_status = await asyncio.gather(
        _get_weather_cached(lat, lon, tz_name, force=refresh_weather),
        dwarf_client.get_device_info(timeout=2.0),
    )

    return {
        "settings": cfg,
        "night": night,
        "weather": weather,
        "device": dev_status,
        "queue": store.load_queue(),
        "options": {
            "shutters": ASTRO_SHUTTER_OPTIONS,
            "gains": [str(g) for g in ALLOWED_GAINS_D3],
            "filters": ALLOWED_FILTERS_D3,
            "task_gap_min": TASK_GAP_MIN,
        },
    }


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return store.load_settings()


@app.post("/api/settings")
async def update_settings(body: SettingsUpdate) -> dict[str, Any]:
    updates = {k: v for k, v in body.model_dump().items() if v is not None}
    saved = store.save_settings(updates)
    return {"ok": True, "settings": saved}


@app.get("/api/geocode")
async def api_geocode(q: str = Query(..., min_length=2)) -> dict[str, Any]:
    results = await geocode_city(q)
    return {"results": results}


@app.get("/api/catalog/search")
async def api_catalog_search(q: str = "", limit: int = 15) -> dict[str, Any]:
    cat = get_catalog()
    hits = cat.search(q, limit=min(50, max(1, limit)))
    return {"results": hits}


@app.post("/api/parse")
async def api_parse(req: ParseRequest) -> dict[str, Any]:
    cfg = store.load_settings()
    lat = float(cfg["latitude"])
    lon = float(cfg["longitude"])
    tz_name = str(cfg["timezone"])
    mount_mode = req.mount_mode or str(cfg.get("mount_mode", "alt_az"))
    min_alt = float(cfg.get("min_alt_deg", 25.0))

    night = get_night_window(lat, lon, tz_name)
    night_date = req.night_date or night["night_date"]
    if req.start_time and req.end_time:
        win_s, win_e = _window_epochs_from_hm(night_date, req.start_time, req.end_time, tz_name)
    else:
        win_s, win_e = night["dusk_epoch"], night["dawn_epoch"]

    weather = await _get_weather_cached(lat, lon, tz_name)
    result = parse_user_request(
        req.text,
        night_date_str=night_date,
        tz_name=tz_name,
        lat_deg=lat,
        lon_deg=lon,
        window_start_s=win_s,
        window_end_s=win_e,
        min_alt_deg=min_alt,
        weather=weather,
        mount_mode=mount_mode,
    )
    result["night"] = night
    result["mount_mode"] = mount_mode
    return result


@app.post("/api/auto-plan")
async def api_auto_plan(req: AutoPlanRequest) -> dict[str, Any]:
    cfg = store.load_settings()
    lat = float(cfg["latitude"])
    lon = float(cfg["longitude"])
    tz_name = str(cfg["timezone"])
    mount_mode = req.mount_mode or str(cfg.get("mount_mode", "alt_az"))
    min_alt = float(cfg.get("min_alt_deg", 25.0))

    night = get_night_window(lat, lon, tz_name)
    night_date = req.night_date or night["night_date"]
    win_s, win_e = _window_epochs_from_hm(night_date, req.start_time, req.end_time, tz_name)
    weather = await _get_weather_cached(lat, lon, tz_name)

    plan = build_tonight_plan(
        lat,
        lon,
        tz_name,
        win_s,
        win_e,
        weather=weather,
        mount_mode=mount_mode,
        min_alt_deg=min_alt,
        max_targets=req.max_targets,
    )

    mode_label = "EQ Mode" if mount_mode == "eq" else "Normal (Alt-Az) Mode"
    tonight_w = weather.get("tonight") or {}
    if not plan["tasks"]:
        summary = (
            f"No clear-sky showcase targets fit well between {req.start_time} and {req.end_time} "
            f"({tonight_w.get('summary', 'check sky conditions or widen your window')})."
        )
    else:
        summary = (
            f"Built a {len(plan['tasks'])}-target {mode_label} plan for {req.start_time}–{req.end_time} "
            f"with 5-min gaps. {tonight_w.get('summary', '')}"
        ).strip()

    return {
        "mode": "auto_plan",
        "mount_mode": mount_mode,
        "summary": summary,
        "tasks": plan["tasks"],
        "recommendations": plan["recommendations"],
        "night": night,
        "weather_tonight": tonight_w,
    }


@app.post("/api/evaluate-task")
async def api_evaluate_task(req: EvaluateTaskRequest) -> dict[str, Any]:
    cfg = store.load_settings()
    lat = float(cfg["latitude"])
    lon = float(cfg["longitude"])
    tz_name = str(cfg["timezone"])
    mount_mode = req.mount_mode or str(cfg.get("mount_mode", "alt_az"))
    min_alt = float(cfg.get("min_alt_deg", 25.0))

    cat = get_catalog()
    dso = None
    if req.designation:
        dso = cat.get_by_designation(req.designation)
    if dso is None and req.name:
        dso, _ = cat.resolve(req.name)

    ra_h = req.ra_hours if req.ra_hours is not None else (dso["ra_hours"] if dso else None)
    dec_d = req.dec_deg if req.dec_deg is not None else (dso["dec_deg"] if dso else None)

    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    start_dt = datetime.strptime(f"{req.date} {req.start_time}", "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    eh, em = [int(x) for x in req.end_time.split(":")[:2]]
    end_dt = datetime(start_dt.year, start_dt.month, start_dt.day, eh, em, tzinfo=tz)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)

    start_ep = int(start_dt.astimezone(timezone.utc).timestamp())
    end_ep = int(end_dt.astimezone(timezone.utc).timestamp())
    dur_min = max(1, (end_ep - start_ep) // 60)

    weather = await _get_weather_cached(lat, lon, tz_name)

    ev = None
    if ra_h is not None and dec_d is not None:
        pseudo_dso = dso or {
            "designation": req.designation or req.name,
            "friendlyName": req.name or "Custom Target",
            "ra_hours": ra_h,
            "dec_deg": dec_d,
            "ra_hms": format_ra_hms(ra_h),
            "dec_dms": format_dec_dms(dec_d),
            "type": "",
            "typeCategory": "",
            "size_max_arcmin": 0,
        }
        ev = evaluate_target_window(
            pseudo_dso, lat, lon, tz_name, start_ep, end_ep,
            min_alt_deg=min_alt, weather=weather, mount_mode=mount_mode,
        )

    if req.auto_recommend and dso:
        rec = recommend_settings(dso, duration_min=dur_min, mount_mode=mount_mode)
        f_name, f_idx = rec["filter"], rec["filterModeIndex"]
        s_name, s_idx, s_sec = rec["shutter"], rec["shutterIndex"], rec["shutterSeconds"]
        g_name, g_idx = rec["gain"], rec["gainIndex"]
        frames = rec["frames"]
        reasoning = rec["reasoning"]
    else:
        f_name, f_idx, _ = normalize_filter(req.filter or "Astro Filter")
        s_name, s_idx, s_sec, _ = normalize_shutter(req.shutter or "15")
        g_name, g_idx, _ = normalize_gain(req.gain or "60")
        frames = req.frames if (req.frames is not None and req.frames > 0) else estimate_frames(dur_min, s_sec)
        reasoning = ev["recommended_settings"]["reasoning"] if ev else ""

    return {
        "name": req.name or (dso["friendlyName"] if dso else "Target"),
        "designation": dso["designation"] if dso else req.designation,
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
        "mosaic": req.mosaic,
        "horizontal_scale": req.horizontal_scale,
        "vertical_scale": req.vertical_scale,
        "max_alt_deg": ev["max_alt_deg"] if ev else None,
        "avg_cloud_pct": ev["avg_cloud_pct"] if ev else None,
        "verdict": ev["verdict"] if ev else "fair",
        "reasoning": reasoning,
        "highlights": ev["highlights"] if ev else [],
        "issues": ev["issues"] if ev else [],
        "curve": ev["curve"] if ev else [],
        "warnings": (ev["issues"] if (ev and not ev["viable"]) else [])
        + daylight_window_warnings(lat, lon, tz_name, start_ep, end_ep),
    }


@app.post("/api/sync")
async def api_sync(req: SyncRequest) -> dict[str, Any]:
    if not req.tasks:
        raise HTTPException(status_code=400, detail="Add at least one target before syncing.")
    blocked = next((t for t in req.tasks if t.push_blocked), None)
    if blocked is not None:
        raise HTTPException(status_code=400, detail=f"'{blocked.name}' has a time problem — edit that row before syncing.")

    cfg = store.load_settings()
    sorted_tasks = sorted([t.model_dump() for t in req.tasks], key=lambda x: x["start_epoch"])

    # Validate 5-minute gap between tasks
    for i in range(1, len(sorted_tasks)):
        gap_s = sorted_tasks[i]["start_epoch"] - sorted_tasks[i - 1]["end_epoch"]
        if gap_s < TASK_GAP_MIN * 60:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Tasks '{sorted_tasks[i - 1]['name']}' and '{sorted_tasks[i]['name']}' "
                    f"need at least a {TASK_GAP_MIN}-minute gap so DWARF 3 doesn't merge them."
                ),
            )

    wire_sched = build_wire_schedule(
        schedule_name=req.schedule_name,
        tasks=sorted_tasks,
        latitude=float(cfg["latitude"]),
        longitude=float(cfg["longitude"]),
        city_name=str(cfg.get("city_name") or ""),
        device_id=int(cfg.get("device_id", 2)),
    )

    now_s = int(time.time())
    if wire_sched["end_time"] <= now_s:
        raise HTTPException(status_code=400, detail="This schedule window has already ended. Please adjust the times.")

    # Queue explicitly OR if >12h before start (DWARF 3 firmware rejects >12h with -16308)
    if req.force_queue or is_too_early_for_device(wire_sched["start_time"], now_s):
        reason = (
            "Saved to offline queue."
            if req.force_queue
            else "Starts more than 12 hours away (DWARF 3 accepts schedules within 12h) — queued for auto-sync."
        )
        queued = store.enqueue_schedule(
            {
                "schedule_name": wire_sched["schedule_name"],
                "start_time": wire_sched["start_time"],
                "end_time": wire_sched["end_time"],
                "tasks": sorted_tasks,
                "wire_schedule": wire_sched,
            },
            reason=reason,
        )
        return {"ok": True, "queued": True, "message": reason, "queue_entry": queued}

    result = await dwarf_client.sync_schedule(wire_sched, replace=req.replace)
    if result.get("ok"):
        return {**result, "queued": False}

    # If DWARF 3 is offline/unreachable and queue_if_offline is enabled, preserve it in offline queue
    if (result.get("unreachable") or result.get("too_early")) and req.queue_if_offline:
        reason = result.get("error") or "DWARF 3 offline — saved to Pending Sync Queue."
        queued = store.enqueue_schedule(
            {
                "schedule_name": wire_sched["schedule_name"],
                "start_time": wire_sched["start_time"],
                "end_time": wire_sched["end_time"],
                "tasks": sorted_tasks,
                "wire_schedule": wire_sched,
            },
            reason=reason,
        )
        return {
            "ok": True,
            "queued": True,
            "message": f"DWARF 3 wasn't reachable right now, so your schedule was saved to the Pending Queue. Sync it in 1 tap once connected!",
            "sync_error": result.get("error"),
            "queue_entry": queued,
        }

    return {**result, "queued": False}


@app.get("/api/device/status")
async def api_device_status() -> dict[str, Any]:
    return await dwarf_client.get_device_info()


@app.get("/api/device/schedules")
async def api_device_schedules() -> dict[str, Any]:
    return await dwarf_client.get_all_schedules()


@app.delete("/api/device/schedules/{schedule_id}")
async def api_device_delete_schedule(schedule_id: str) -> dict[str, Any]:
    return await dwarf_client.delete_schedule(schedule_id)


@app.post("/api/device/schedules/{schedule_id}/cancel")
async def api_device_cancel_schedule(schedule_id: str) -> dict[str, Any]:
    """Cancel a schedule on the DWARF 3 (CMD_CANCEL_SHOOTING_SCHEDULE, 16101).

    Use this to stop a scheduled session that is waiting or running. Whether the
    firmware stops a session that is already shooting must be confirmed on the device.
    """
    return await dwarf_client.cancel_schedule(schedule_id)


@app.get("/api/queue")
async def api_get_queue() -> dict[str, Any]:
    return {"queue": store.load_queue()}


@app.post("/api/queue/{queue_id}/retry")
async def api_retry_queue(queue_id: str, replace: bool = False) -> dict[str, Any]:
    items = store.load_queue()
    target = next((x for x in items if x.get("queue_id") == queue_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Queued schedule not found.")
    wire = target.get("wire_schedule")
    if not wire:
        raise HTTPException(status_code=400, detail="Missing schedule payload.")

    res = await dwarf_client.sync_schedule(wire, replace=replace)
    if res.get("ok"):
        store.remove_queued(queue_id)
        return {**res, "removed_from_queue": True}

    target["last_error"] = res.get("error")
    store.save_queue(items)
    return {**res, "removed_from_queue": False}


@app.delete("/api/queue/{queue_id}")
async def api_delete_queue(queue_id: str) -> dict[str, Any]:
    ok = store.remove_queued(queue_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Queued schedule not found.")
    return {"ok": True}


def _lan_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


if __name__ == "__main__":
    import os
    import uvicorn

    port = int(os.environ.get("PORT", "8080"))
    host = os.environ.get("HOST", "0.0.0.0")
    lan = _lan_ip()
    print(f"\n  DWARF 3 Smart Scheduler running!")
    print(f"  Desktop: http://localhost:{port}")
    print(f"  Phone (same Wi-Fi): http://{lan}:{port}\n")
    uvicorn.run("app:app", host=host, port=port, reload=False)
