"""Live clear-sky weather forecast via Open-Meteo (free, no API key required)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"


def _sky_rating(cloud_pct: float, precip_prob: float) -> tuple[str, int]:
    """Return (rating_label, score 0..100) for astrophotography clarity."""
    score = max(0, min(100, int(round(100 - cloud_pct * 0.85 - precip_prob * 0.4))))
    if precip_prob >= 40:
        return "Rain Risk", min(score, 25)
    if cloud_pct <= 20:
        return "Clear", score
    if cloud_pct <= 45:
        return "Mostly Clear", score
    if cloud_pct <= 70:
        return "Partly Cloudy", score
    return "Cloudy", score


async def fetch_sky_forecast(
    lat: float,
    lon: float,
    tz_name: str = "UTC",
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Fetch 48-hour hourly cloud cover and astrophotography weather metrics."""
    params = {
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "hourly": ",".join([
            "cloud_cover",
            "cloud_cover_low",
            "cloud_cover_mid",
            "cloud_cover_high",
            "precipitation_probability",
            "temperature_2m",
            "relative_humidity_2m",
            "wind_speed_10m",
            "visibility",
            "is_day",
        ]),
        "timezone": "UTC",
        "forecast_days": 2,
    }

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(OPEN_METEO_URL, params=params)
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        return {
            "available": False,
            "error": str(exc),
            "hours": [],
            "tonight": {
                "rating": "Unknown (offline)",
                "score": None,
                "avg_cloud_pct": None,
                "clear_hours": 0,
                "summary": "Live cloud forecast unavailable (offline or unreachable). Astronomical visibility still calculated.",
            },
        }

    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    clouds = hourly.get("cloud_cover") or []
    clouds_low = hourly.get("cloud_cover_low") or []
    clouds_mid = hourly.get("cloud_cover_mid") or []
    clouds_high = hourly.get("cloud_cover_high") or []
    precip = hourly.get("precipitation_probability") or []
    temp = hourly.get("temperature_2m") or []
    hum = hourly.get("relative_humidity_2m") or []
    wind = hourly.get("wind_speed_10m") or []
    vis = hourly.get("visibility") or []
    is_day = hourly.get("is_day") or []

    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc

    hours: list[dict[str, Any]] = []
    for i, t_str in enumerate(times):
        dt_utc = datetime.fromisoformat(t_str).replace(tzinfo=timezone.utc)
        dt_local = dt_utc.astimezone(tz)
        c = float(clouds[i]) if i < len(clouds) and clouds[i] is not None else 0.0
        p = float(precip[i]) if i < len(precip) and precip[i] is not None else 0.0
        rating, score = _sky_rating(c, p)
        hours.append({
            "epoch": int(dt_utc.timestamp()),
            "utc": dt_utc.isoformat(),
            "local_label": dt_local.strftime("%H:%M"),
            "local_date": dt_local.strftime("%Y-%m-%d"),
            "cloud_pct": round(c, 1),
            "cloud_low_pct": round(float(clouds_low[i]), 1) if i < len(clouds_low) and clouds_low[i] is not None else 0.0,
            "cloud_mid_pct": round(float(clouds_mid[i]), 1) if i < len(clouds_mid) and clouds_mid[i] is not None else 0.0,
            "cloud_high_pct": round(float(clouds_high[i]), 1) if i < len(clouds_high) and clouds_high[i] is not None else 0.0,
            "precip_prob": round(p, 1),
            "temp_c": round(float(temp[i]), 1) if i < len(temp) and temp[i] is not None else None,
            "humidity_pct": round(float(hum[i]), 1) if i < len(hum) and hum[i] is not None else None,
            "wind_kmh": round(float(wind[i]), 1) if i < len(wind) and wind[i] is not None else None,
            "visibility_km": round(float(vis[i]) / 1000.0, 1) if i < len(vis) and vis[i] is not None else None,
            "is_day": bool(is_day[i]) if i < len(is_day) and is_day[i] is not None else False,
            "rating": rating,
            "score": score,
        })

    # Summarize upcoming dark hours (next 24h where is_day == False)
    now_s = int(datetime.now(timezone.utc).timestamp())
    night_hours = [h for h in hours if not h["is_day"] and h["epoch"] >= now_s - 3600 and h["epoch"] <= now_s + 24 * 3600][:12]
    if night_hours:
        avg_c = sum(h["cloud_pct"] for h in night_hours) / len(night_hours)
        max_p = max(h["precip_prob"] for h in night_hours)
        rating, score = _sky_rating(avg_c, max_p)
        clear_hours = sum(1 for h in night_hours if h["cloud_pct"] <= 35 and h["precip_prob"] < 30)
        best_h = min(night_hours, key=lambda h: h["cloud_pct"])
        summary = (
            f"{rating} tonight (~{avg_c:.0f}% avg cloud cover, {clear_hours}/{len(night_hours)} clear dark hours). "
            f"Clearest around {best_h['local_label']} ({best_h['cloud_pct']:.0f}% clouds)."
        )
    else:
        avg_c, rating, score, clear_hours = 0.0, "Unknown", 50, 0
        summary = "Nighttime hourly weather data not yet available."

    return {
        "available": True,
        "error": None,
        "hours": hours,
        "tonight": {
            "rating": rating,
            "score": score,
            "avg_cloud_pct": round(avg_c, 1),
            "clear_hours": clear_hours,
            "total_dark_hours": len(night_hours),
            "summary": summary,
            "night_hours": night_hours,
        },
    }


def cloud_cover_at(weather: dict[str, Any] | None, epoch_s: int) -> float | None:
    """Lookup nearest hourly cloud cover percentage for a UTC epoch timestamp."""
    if not weather or not weather.get("available"):
        return None
    hours = weather.get("hours") or []
    if not hours:
        return None
    best = min(hours, key=lambda h: abs(h["epoch"] - epoch_s))
    if abs(best["epoch"] - epoch_s) > 7200:
        return None
    return float(best["cloud_pct"])


async def geocode_city(query: str, timeout: float = 6.0) -> list[dict[str, Any]]:
    """Resolve a city name to lat/lon/timezone via Open-Meteo Geocoding API."""
    if not query.strip():
        return []
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(
                GEOCODE_URL,
                params={"name": query.strip(), "count": 5, "language": "en", "format": "json"},
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception:
        return []

    out = []
    for r in data.get("results") or []:
        parts = [r.get("name"), r.get("admin1"), r.get("country")]
        label = ", ".join(p for p in parts if p)
        out.append({
            "name": label,
            "city": r.get("name") or "",
            "latitude": float(r["latitude"]),
            "longitude": float(r["longitude"]),
            "timezone": r.get("timezone") or "UTC",
        })
    return out
