"""Location-aware daily weather from NWS (US) and Open-Meteo (global); zero API keys."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from . import config

_cache: dict = {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _get(url: str, **kwargs):
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.hostname
        not in {"api.weather.gov", "api.open-meteo.com", "geocoding-api.open-meteo.com"}
        or parts.username
        or parts.password
        or parts.port not in (None, 443)
    ):
        raise ValueError("Unexpected weather service URL")
    response = httpx.get(
        url,
        headers={
            "User-Agent": "MayaKeepsWeather/1.0",
            "Accept": "application/geo+json, application/json",
        },
        timeout=10,
        follow_redirects=False,
        **kwargs,
    )
    response.raise_for_status()
    return response.json()


def _stamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else None
    except (ValueError, AttributeError, TypeError):
        return None


def _label(place: dict) -> str:
    return ", ".join(str(place[k]) for k in ("name", "admin1", "country") if place.get(k))


def _resolve(location: str):
    data = _get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": location.strip(), "count": 10, "language": "en", "format": "json"},
    )
    candidates = data.get("results", [])
    parts = [p.strip().casefold() for p in location.split(",") if p.strip()]
    name = parts[0]
    exact = [p for p in candidates if str(p.get("name", "")).casefold() == name]
    candidates = exact or candidates
    if len(parts) > 1:
        region = parts[1]
        narrowed = [
            p
            for p in candidates
            if region in str(p.get("admin1", "")).casefold()
            or region == str(p.get("country_code", "")).casefold()
            or region in str(p.get("country", "")).casefold()
        ]
        if narrowed:
            candidates = narrowed
    unique = {}
    for p in candidates:
        unique.setdefault((p.get("name"), p.get("admin1"), p.get("country_code")), p)
    candidates = list(unique.values())
    if not candidates:
        raise ValueError("Location not found; ask for a city and country or state")
    if len(candidates) > 1:
        return None, [_label(p) for p in candidates[:5]]
    return candidates[0], []


def _nws(place: dict, units: str, now: datetime) -> dict:
    lat, lon = place["latitude"], place["longitude"]
    point = _get(f"https://api.weather.gov/points/{lat},{lon}")["properties"]
    forecast = _get(
        point["forecast"], params={"units": "si" if units == "celsius" else "us"}
    )["properties"]
    updated = _stamp(forecast.get("updated") or forecast.get("updateTime"))
    if updated is None or not timedelta(minutes=-10) <= now - updated <= timedelta(hours=24):
        raise ValueError("NWS forecast update time is missing or stale")
    periods = [
        p
        for p in forecast.get("periods", [])
        if _stamp(p.get("endTime"))
        and _stamp(p.get("startTime"))
        and _stamp(p["endTime"]) > now
        and _stamp(p["startTime"]) < now + timedelta(hours=36)
    ]
    if not periods:
        raise ValueError("NWS has no current forecast periods")
    result: dict = {
        "provider": "National Weather Service",
        "source_url": f"https://forecast.weather.gov/MapClick.php?lat={lat}&lon={lon}",
        "forecast": {
            "updated": updated.isoformat(),
            "periods": [
                {
                    k: p.get(k)
                    for k in (
                        "name",
                        "startTime",
                        "endTime",
                        "temperature",
                        "temperatureUnit",
                        "windSpeed",
                        "windDirection",
                        "probabilityOfPrecipitation",
                        "shortForecast",
                        "detailedForecast",
                    )
                }
                for p in periods[:4]
            ],
        },
        "current": None,
        "alerts": None,
        "warnings": [],
    }
    try:
        stations = _get(point["observationStations"]).get("features", [])
        for station in stations[:3]:
            try:
                url = station.get("id") or station["properties"]["@id"]
                obs = _get(url.rstrip("/") + "/observations/latest")["properties"]
                timestamp = _stamp(obs.get("timestamp"))
                temperature = (obs.get("temperature") or {}).get("value")
                unit = (obs.get("temperature") or {}).get("unitCode")
                if (
                    timestamp is None
                    or not timedelta(minutes=-10) <= now - timestamp <= timedelta(hours=2)
                    or temperature is None
                    or unit not in {"wmoUnit:degC", "wmoUnit:degF"}
                ):
                    continue
                celsius = temperature if unit.endswith("degC") else (temperature - 32) * 5 / 9
                result["current"] = {
                    "kind": "station observation",
                    "observed_at": timestamp.isoformat(),
                    "station": url,
                    "description": obs.get("textDescription"),
                    "temperature": round(
                        celsius if units == "celsius" else celsius * 9 / 5 + 32, 1
                    ),
                    "unit": units,
                }
                break
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                continue
        if result["current"] is None:
            result["warnings"].append(
                "No recent station observation available; do not describe forecast temperature as measured now."
            )
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        result["warnings"].append("Station observations unavailable.")
    try:
        alerts = _get("https://api.weather.gov/alerts/active", params={"point": f"{lat},{lon}"})
        if not isinstance(alerts.get("features"), list):
            raise ValueError("Invalid alerts response")
        result["alerts"] = [
            {
                k: f["properties"].get(k)
                for k in ("event", "headline", "severity", "effective", "expires", "instruction")
            }
            for f in alerts["features"][:5]
        ]
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        result["warnings"].append("Active alerts could not be checked; do not claim there are no alerts.")
    return result


def _open_meteo(place: dict, units: str, now: datetime) -> dict:
    zone = ZoneInfo(place["timezone"])
    today = now.astimezone(zone).date().isoformat()
    data = _get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "timezone": place["timezone"],
            "temperature_unit": units,
            "wind_speed_unit": "mph" if units == "fahrenheit" else "kmh",
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,wind_speed_10m_max",
            "forecast_days": 2,
        },
    )
    daily = data.get("daily", {})
    if today not in daily.get("time", []):
        raise ValueError("Weather response has no forecast for today in the destination timezone")
    index = daily["time"].index(today)
    forecast = {k: v[index] for k, v in daily.items() if isinstance(v, list) and len(v) > index}
    current = data.get("current") or {}
    try:
        observed = datetime.fromisoformat(current["time"]).replace(tzinfo=zone)
        if not timedelta(minutes=-15) <= now - observed <= timedelta(hours=2):
            current = {}
    except (KeyError, ValueError, TypeError):
        current = {}
    return {
        "provider": "Open-Meteo",
        "source_url": "https://open-meteo.com/",
        "attribution": "Weather data by Open-Meteo; location data by GeoNames.",
        "forecast": forecast,
        "forecast_units": data.get("daily_units", {}),
        "current": dict(current, kind="model estimate") if current else None,
        "current_units": data.get("current_units", {}),
        "alerts": None,
        "weather_codes": "WMO: 0 clear; 1-3 partly cloudy/overcast; 45/48 fog; 51-57 drizzle; 61-67 rain; 71-77 snow; 80-82 rain showers; 85/86 snow showers; 95-99 thunderstorms.",
        "warnings": ["Severe-weather alerts are not provided by this source."]
        + ([] if current else ["Current conditions are unavailable or stale."]),
    }


def weather_today(location: str = "", units: str = "fahrenheit") -> dict:
    resolved_loc = (location or config.HOME_LOCATION or "").strip()
    if not resolved_loc:
        return {
            "status": "needs_location",
            "instruction": "No home location is configured (MAYAKEEPS_HOME_LOCATION). Ask the user what city they want weather for, then call weather_today with it.",
        }
    if len(resolved_loc) > 200:
        raise ValueError("Provide a city and country or state")
    if units not in {"fahrenheit", "celsius"}:
        raise ValueError("units must be fahrenheit or celsius")
    now = _now()
    key = (resolved_loc.casefold(), units)
    cached = _cache.get(key)
    age = (now - cached[0]).total_seconds() if cached else float("inf")
    if (
        0 <= age < 600
        and cached[1]["local_date"]
        == now.astimezone(ZoneInfo(cached[1]["timezone"])).date().isoformat()
    ):
        return dict(deepcopy(cached[1]), status="cached", cache_age_minutes=round(age / 60, 1))
    try:
        place, choices = _resolve(resolved_loc)
        if choices:
            return {
                "status": "ambiguous",
                "choices": choices,
                "instruction": "Ask which location; then call again with city and state/country.",
            }
        if place["country_code"] == "US":
            try:
                result = _nws(place, units, now)
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                result = _open_meteo(place, units, now)
                result["warnings"].append("NWS unavailable; using Open-Meteo forecast estimates.")
        else:
            result = _open_meteo(place, units, now)
        result.update(
            status="fresh",
            location=_label(place),
            timezone=place["timezone"],
            units=units,
            local_date=now.astimezone(ZoneInfo(place["timezone"])).date().isoformat(),
            fetched_at=now.isoformat(),
            cache_age_minutes=0,
        )
        if len(_cache) >= 64:
            _cache.pop(next(iter(_cache)))
        _cache[key] = (now, deepcopy(result))
        return result
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        if (
            cached
            and 0 <= age <= 3600
            and cached[1]["local_date"]
            == now.astimezone(ZoneInfo(cached[1]["timezone"])).date().isoformat()
        ):
            result = deepcopy(cached[1])
            result.update(status="cached_fallback", cache_age_minutes=round(age / 60, 1))
            result["warnings"].append(
                "Live refresh failed. Explicitly disclose cached age; current conditions and alerts may have changed."
            )
            return result
        raise
