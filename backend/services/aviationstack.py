import os
import threading
import time
import urllib.error
import urllib.parse
from datetime import datetime, timezone

from .http_client import UpstreamError, request_json

BASE = os.getenv("AVIATIONSTACK_BASE_URL", "https://api.aviationstack.com/v1")
CACHE_SECONDS = 900
FAILURE_CACHE_SECONDS = 300
MAX_AGE_SECONDS = 1200
KMH_TO_MS = 1 / 3.6

_lock = threading.Lock()
_cache = {}
_usage = {"month": None, "count": 0}


def _cached(key):
    with _lock:
        item = _cache.get(key)
        if item and item[0] > time.time():
            return item[1]
    return None


def _store(key, value, seconds):
    with _lock:
        _cache[key] = (time.time() + seconds, value)


def _take_request():
    """Count one request against the monthly cap; False when the cap is used up."""
    try:
        limit = int(os.getenv("AVIATIONSTACK_MONTHLY_LIMIT", "90"))
    except ValueError:
        limit = 90
    month = time.strftime("%Y-%m", time.gmtime())
    with _lock:
        if _usage["month"] != month:
            _usage.update(month=month, count=0)
        if _usage["count"] >= limit:
            return False
        _usage["count"] += 1
        return True


def _age_seconds(stamp):
    try:
        then = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return None
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - then).total_seconds()


def _number(value):
    return value if isinstance(value, (int, float)) else None


def _shape(item):
    live = item.get("live")
    if not isinstance(live, dict):
        return None
    lat, lon = _number(live.get("latitude")), _number(live.get("longitude"))
    if lat is None or lon is None:
        return None
    age = _age_seconds(live.get("updated"))
    if age is not None and age > MAX_AGE_SECONDS:
        return None
    speed, rate = _number(live.get("speed_horizontal")), _number(live.get("speed_vertical"))
    return {
        "icao24": ((item.get("aircraft") or {}).get("icao24") or "").lower() or None,
        "callsign": ((item.get("flight") or {}).get("icao") or "").strip().upper() or None,
        "originCountry": None,
        "longitude": lon,
        "latitude": lat,
        "altitude": _number(live.get("altitude")),
        "onGround": bool(live.get("is_ground")),
        "velocity": speed * KMH_TO_MS if speed is not None else None,
        "heading": _number(live.get("direction")),
        "verticalRate": rate * KMH_TO_MS if rate is not None else None,
    }


def _fetch(callsign):
    params = urllib.parse.urlencode({"access_key": os.getenv("AVIATIONSTACK_API_KEY"), "flight_icao": callsign})
    try:
        raw = request_json(f"{BASE}/flights?{params}", headers={"User-Agent": "anga360/1.0"}, timeout=10)
    except urllib.error.HTTPError as e:
        print(f"Aviationstack answered HTTP {e.code}")
        raise UpstreamError(f"Aviationstack answered with an error ({e.code}).", 502) from e
    if not isinstance(raw, dict) or raw.get("error"):
        raise UpstreamError("Aviationstack returned an error.", 502)
    return raw.get("data") or []


def states(callsign):
    """Live position for one callsign in OpenSky's "states" shape. Never raises: [] when
    there is no key, the monthly cap is spent, the call fails, or the flight has no fresh position."""
    if not (callsign and os.getenv("AVIATIONSTACK_API_KEY")):
        return []
    cached = _cached(callsign)
    if cached is not None:
        return cached
    if not _take_request():
        print("Aviationstack monthly cap reached, skipping")
        return []
    try:
        planes = [p for p in map(_shape, _fetch(callsign)) if p]
    except UpstreamError as e:
        print(f"Aviationstack failed: {e.message}")
        _store(callsign, [], FAILURE_CACHE_SECONDS)
        return []
    _store(callsign, planes, CACHE_SECONDS)
    return planes
