"""Open-Meteo weather fetching, 15-minute DB caching, and theme mapping."""
from datetime import datetime, timedelta, timezone
import threading
from typing import Any, Dict, List, Optional
import requests
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.config import WEATHER_CACHE_TTL_MINUTES
from backend.models import District, WeatherCache, utcnow

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
MY_TZ = timezone(timedelta(hours=8))

_BATCH_LOCK = threading.Lock()
_LAST_BATCH_FAIL_AT: Optional[datetime] = None


def wmo_code_to_info(code: Optional[int], is_day: bool) -> Dict[str, str]:
    """Map Open-Meteo WMO weather interpretation code to condition, theme, and icon."""
    c = int(code) if code is not None else 2
    if c in (0, 1):
        group = "sunny"
        label = "Clear" if not is_day else ("Sunny" if c == 0 else "Mostly Sunny")
        icon = "clear-night" if not is_day else "sunny"
    elif c in (2, 3, 45, 48):
        group = "cloudy"
        label = "Partly Cloudy" if c == 2 else ("Foggy" if c in (45, 48) else "Cloudy")
        icon = "cloudy-night" if not is_day else "cloudy"
    elif c in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        group = "rain"
        if c in (51, 53, 55, 56, 57):
            label = "Drizzle"
        elif c in (65, 82):
            label = "Heavy Rain"
        else:
            label = "Rain"
        icon = "rain"
    elif c in (95, 96, 99):
        group = "thunderstorm"
        label = "Thunderstorm"
        icon = "thunderstorm"
    else:
        group = "cloudy"
        label = "Cloudy"
        icon = "cloudy-night" if not is_day else "cloudy"

    theme = f"{group}-{'day' if is_day else 'night'}"
    return {"group": group, "condition": label, "theme": theme, "icon": icon}


def _compute_is_day(
    api_is_day: Any,
    sunrise_str: Optional[str],
    sunset_str: Optional[str],
) -> bool:
    """Determine day/night using local Malaysia sunrise/sunset when available."""
    if sunrise_str and sunset_str:
        try:
            now_my = datetime.now(MY_TZ).replace(tzinfo=None)
            sr = datetime.fromisoformat(sunrise_str)
            ss = datetime.fromisoformat(sunset_str)
            return sr <= now_my < ss
        except ValueError:
            pass
    if api_is_day is not None:
        return bool(int(api_is_day))
    hour = datetime.now(MY_TZ).hour
    return 7 <= hour < 19


def _serialize_weather(
    district_id: Optional[int],
    condition: str,
    temperature: Optional[float],
    weather_code: Optional[int],
    is_day: bool,
    sunrise: Optional[str],
    sunset: Optional[str],
    fetched_at: Optional[datetime],
    unavailable: bool = False,
) -> Dict[str, Any]:
    if unavailable or temperature is None:
        return {
            "district_id": district_id,
            "condition": "Unavailable",
            "temperature": None,
            "weather_code": None,
            "is_day": True,
            "sunrise": None,
            "sunset": None,
            "group": "default",
            "theme": "default",
            "icon": "unavailable",
            "fetched_at": None,
            "unavailable": True,
        }

    info = wmo_code_to_info(weather_code, is_day)
    return {
        "district_id": district_id,
        "condition": condition or info["condition"],
        "temperature": round(float(temperature), 1),
        "weather_code": weather_code,
        "is_day": bool(is_day),
        "sunrise": sunrise,
        "sunset": sunset,
        "group": info["group"],
        "theme": info["theme"],
        "icon": info["icon"],
        "fetched_at": fetched_at.isoformat() + "Z" if fetched_at else None,
        "unavailable": False,
    }


def _is_fresh(fetched_at: Optional[datetime]) -> bool:
    if not fetched_at:
        return False
    return (utcnow() - fetched_at) < timedelta(minutes=WEATHER_CACHE_TTL_MINUTES)


def fetch_open_meteo_single(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    """Fetch current weather & sunrise/sunset for one lat/lon from Open-Meteo."""
    params = {
        "latitude": round(lat, 4),
        "longitude": round(lon, 4),
        "current": "temperature_2m,weather_code,is_day",
        "daily": "sunrise,sunset",
        "timezone": "Asia/Kuala_Lumpur",
        "forecast_days": 1,
    }
    try:
        resp = requests.get(OPEN_METEO_URL, params=params, timeout=6)
        resp.raise_for_status()
        payload = resp.json()
        current = payload.get("current") or {}
        daily = payload.get("daily") or {}
        temp = current.get("temperature_2m")
        code = current.get("weather_code")
        if temp is None or code is None:
            return None
        sunrise = (daily.get("sunrise") or [None])[0]
        sunset = (daily.get("sunset") or [None])[0]
        is_day = _compute_is_day(current.get("is_day"), sunrise, sunset)
        info = wmo_code_to_info(code, is_day)
        return {
            "condition": info["condition"],
            "temperature": float(temp),
            "weather_code": int(code),
            "is_day": is_day,
            "sunrise": sunrise,
            "sunset": sunset,
        }
    except Exception:
        return None


def get_weather_for_coords(lat: float, lon: float) -> Dict[str, Any]:
    """Fetch uncached live weather for arbitrary coordinates (user location)."""
    data = fetch_open_meteo_single(lat, lon)
    if not data:
        return _serialize_weather(None, "Unavailable", None, None, True, None, None, None, unavailable=True)
    return _serialize_weather(
        None,
        data["condition"],
        data["temperature"],
        data["weather_code"],
        data["is_day"],
        data["sunrise"],
        data["sunset"],
        utcnow(),
        unavailable=False,
    )


def get_weather_for_district(session: Session, district: District) -> Dict[str, Any]:
    """Return cached district weather (<= 15 min old) or refresh via Open-Meteo."""
    cached = session.get(WeatherCache, district.id)
    if cached and _is_fresh(cached.fetched_at):
        is_day = _compute_is_day(cached.is_day, cached.sunrise, cached.sunset)
        return _serialize_weather(
            district.id,
            cached.condition,
            cached.temperature,
            cached.weather_code,
            is_day,
            cached.sunrise,
            cached.sunset,
            cached.fetched_at,
            unavailable=False,
        )

    fresh = fetch_open_meteo_single(district.latitude, district.longitude)
    if not fresh:
        return _serialize_weather(
            district.id, "Unavailable", None, None, True, None, None, None, unavailable=True
        )

    now = utcnow()
    if cached:
        cached.condition = fresh["condition"]
        cached.temperature = fresh["temperature"]
        cached.weather_code = fresh["weather_code"]
        cached.is_day = fresh["is_day"]
        cached.sunrise = fresh["sunrise"]
        cached.sunset = fresh["sunset"]
        cached.fetched_at = now
    else:
        cached = WeatherCache(
            district_id=district.id,
            condition=fresh["condition"],
            temperature=fresh["temperature"],
            weather_code=fresh["weather_code"],
            is_day=fresh["is_day"],
            sunrise=fresh["sunrise"],
            sunset=fresh["sunset"],
            fetched_at=now,
        )
        session.add(cached)
    session.flush()

    return _serialize_weather(
        district.id,
        cached.condition,
        cached.temperature,
        cached.weather_code,
        cached.is_day,
        cached.sunrise,
        cached.sunset,
        cached.fetched_at,
        unavailable=False,
    )


def get_batch_weather(session: Session, force_refresh_stale: bool = True) -> Dict[int, Dict[str, Any]]:
    """
    Return weather for all districts, batch-refreshing stale entries via Open-Meteo
    multi-coordinate requests (50 districts per call, cached for 15 minutes).
    """
    global _LAST_BATCH_FAIL_AT

    districts = session.execute(select(District).order_by(District.id)).scalars().all()
    existing = {
        row.district_id: row
        for row in session.execute(select(WeatherCache)).scalars().all()
    }

    stale_districts = [
        d for d in districts
        if d.id not in existing or not _is_fresh(existing[d.id].fetched_at)
    ]

    # Avoid hammering Open-Meteo when offline (cool down 60s after a failed batch)
    recently_failed = (
        _LAST_BATCH_FAIL_AT is not None
        and (utcnow() - _LAST_BATCH_FAIL_AT) < timedelta(seconds=60)
    )

    if force_refresh_stale and stale_districts and not recently_failed:
        with _BATCH_LOCK:
            now = utcnow()
            chunk_size = 50
            any_success = False
            for idx in range(0, len(stale_districts), chunk_size):
                chunk = stale_districts[idx : idx + chunk_size]
                lats = ",".join(f"{d.latitude:.4f}" for d in chunk)
                lons = ",".join(f"{d.longitude:.4f}" for d in chunk)
                params = {
                    "latitude": lats,
                    "longitude": lons,
                    "current": "temperature_2m,weather_code,is_day",
                    "daily": "sunrise,sunset",
                    "timezone": "Asia/Kuala_Lumpur",
                    "forecast_days": 1,
                }
                try:
                    resp = requests.get(OPEN_METEO_URL, params=params, timeout=8)
                    resp.raise_for_status()
                    payload = resp.json()
                    items: List[Dict[str, Any]] = payload if isinstance(payload, list) else [payload]
                    for d, item in zip(chunk, items):
                        cur = item.get("current") or {}
                        daily = item.get("daily") or {}
                        temp = cur.get("temperature_2m")
                        code = cur.get("weather_code")
                        if temp is None or code is None:
                            continue
                        sr = (daily.get("sunrise") or [None])[0]
                        ss = (daily.get("sunset") or [None])[0]
                        is_day = _compute_is_day(cur.get("is_day"), sr, ss)
                        info = wmo_code_to_info(code, is_day)
                        row = existing.get(d.id)
                        if row:
                            row.condition = info["condition"]
                            row.temperature = float(temp)
                            row.weather_code = int(code)
                            row.is_day = is_day
                            row.sunrise = sr
                            row.sunset = ss
                            row.fetched_at = now
                        else:
                            row = WeatherCache(
                                district_id=d.id,
                                condition=info["condition"],
                                temperature=float(temp),
                                weather_code=int(code),
                                is_day=is_day,
                                sunrise=sr,
                                sunset=ss,
                                fetched_at=now,
                            )
                            session.add(row)
                            existing[d.id] = row
                        any_success = True
                except Exception:
                    if not any_success:
                        _LAST_BATCH_FAIL_AT = utcnow()
                    break
            if any_success:
                _LAST_BATCH_FAIL_AT = None
                session.flush()

    result: Dict[int, Dict[str, Any]] = {}
    for d in districts:
        row = existing.get(d.id)
        if row and _is_fresh(row.fetched_at):
            is_day = _compute_is_day(row.is_day, row.sunrise, row.sunset)
            result[d.id] = _serialize_weather(
                d.id,
                row.condition,
                row.temperature,
                row.weather_code,
                is_day,
                row.sunrise,
                row.sunset,
                row.fetched_at,
                unavailable=False,
            )
        else:
            result[d.id] = _serialize_weather(
                d.id, "Unavailable", None, None, True, None, None, None, unavailable=True
            )
    return result
