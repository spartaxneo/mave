"""Live Calendar Integration & Real Geospatial Traffic/Route Estimator.

1. Syncs upcoming events from macOS Calendar.app (`osascript`, cached with TCC backoff)
   merged with SQLite calendar events.
2. Resolves any real city/neighborhood/venue address via OpenStreetMap Nominatim + SQLite/memory geo cache.
3. Computes real driving distance and duration via OSRM (`router.project-osrm.org`) with Haversine
   fallback, route caching, and rush-hour traffic multiplier.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import subprocess
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Optional

from .store import Os1Store

log = logging.getLogger("os1.calendar_traffic")

KNOWN_LANDMARKS: dict[str, tuple[float, float]] = {
    "north beach": (37.7993, -122.4074),
    "ocean beach": (37.7594, -122.5107),
    "mission": (37.7599, -122.4148),
    "financial district": (37.7946, -122.3999),
    "soma": (37.7785, -122.4056),
    "sausalito": (37.8591, -122.4853),
    "palo alto": (37.4419, -122.1430),
    "brooklyn": (40.6782, -73.9442),
    "manhattan": (40.7831, -73.9712),
}

_CALENDAR_CACHE: tuple[float, list[dict[str, Any]]] | None = None
_CALENDAR_BACKOFF_UNTIL: float = 0.0
_GEO_MEM_CACHE: dict[str, tuple[float, float]] = {}
_ROUTE_MEM_CACHE: dict[tuple[str, str, bool], tuple[float, RouteEstimate]] = {}


@dataclass
class RouteEstimate:
    distance_km: float
    base_duration_min: int
    traffic_adjusted_min: int
    traffic_level: str  # "light", "moderate", "heavy"
    source: str  # "osrm_live", "haversine_fallback"


def read_macos_calendar_events(days_ahead: int = 7) -> list[dict[str, Any]]:
    """Query upcoming events directly from macOS Calendar.app via AppleScript (cached 60s)."""
    global _CALENDAR_CACHE, _CALENDAR_BACKOFF_UNTIL

    if os.environ.get("PYTEST_CURRENT_TEST"):
        return []
    if not shutil.which("osascript"):
        return []

    now = time.monotonic()
    if now < _CALENDAR_BACKOFF_UNTIL:
        return []
    if _CALENDAR_CACHE and (now - _CALENDAR_CACHE[0]) < 60.0:
        return list(_CALENDAR_CACHE[1])

    safe_days = max(1, min(30, int(days_ahead)))
    script = f"""
    set nowDate to current date
    set endDate to nowDate + ({safe_days} * days)
    set outList to ""
    tell application "Calendar"
        repeat with cal in calendars
            try
                set evs to (every event of cal whose start date >= nowDate and start date <= endDate)
                repeat with ev in evs
                    set evTitle to summary of ev
                    if evTitle is missing value then set evTitle to "Event"
                    set evLoc to ""
                    try
                        set rawLoc to location of ev
                        if rawLoc is not missing value then set evLoc to rawLoc
                    end try
                    set sd to start date of ev
                    set ed to end date of ev
                    set dayStr to weekday of sd as string
                    set sh to hours of sd
                    set sm to minutes of sd
                    set eh to hours of ed
                    set em to minutes of ed
                    set outList to outList & evTitle & "||" & dayStr & "||" & sh & ":" & sm & "||" & eh & ":" & em & "||" & evLoc & "\n"
                end repeat
            end try
        end repeat
    end tell
    return outList
    """
    events: list[dict[str, Any]] = []
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=3.5)
        if res.returncode == 0:
            if res.stdout.strip():
                for idx, line in enumerate(res.stdout.strip().splitlines()):
                    parts = line.split("||")
                    if len(parts) >= 5:
                        sh, sm = parts[2].split(":")
                        eh, em = parts[3].split(":")
                        loc = parts[4].strip()
                        if loc.lower() == "missing value":
                            loc = ""
                        events.append(
                            {
                                "id": f"mac_cal_{idx}",
                                "title": parts[0].strip(),
                                "day": parts[1].strip(),
                                "start_time": f"{int(sh):02d}:{int(sm):02d}",
                                "end_time": f"{int(eh):02d}:{int(em):02d}",
                                "location": loc or "Local",
                                "source": "macos_calendar",
                            }
                        )
            _CALENDAR_CACHE = (now, events)
        else:
            # Back off on TCC / Automation permission errors so we don't spam prompts
            _CALENDAR_BACKOFF_UNTIL = now + 300.0
            log.debug("macOS Calendar access paused for 300s: %s", res.stderr.strip())
    except Exception as err:
        _CALENDAR_BACKOFF_UNTIL = now + 120.0
        log.debug("macOS Calendar query note: %s", err)
    return list(events)


def get_merged_calendar_events(store: Os1Store, day: str | None = None) -> list[dict[str, Any]]:
    """Merge SQLite events with live macOS Calendar events."""
    events = store.list_calendar_events(day=day)
    seen = {(e["title"].lower(), e["day"].lower(), e["start_time"]) for e in events}
    for mac_ev in read_macos_calendar_events():
        if day and mac_ev["day"].lower() != day.lower():
            continue
        key = (mac_ev["title"].lower(), mac_ev["day"].lower(), mac_ev["start_time"])
        if key not in seen:
            events.append(mac_ev)
            seen.add(key)
    return events


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    val = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    val = min(1.0, max(0.0, val))
    return r * 2 * math.atan2(math.sqrt(val), math.sqrt(1 - val))


def geocode_place(place: str, store: Optional[Os1Store] = None, allow_network: bool = True) -> Optional[tuple[float, float]]:
    """Resolve a place name to (lat, lon) via landmarks, memory/SQLite cache, or Nominatim."""
    key = place.lower().strip()
    if not key:
        return None
    if key in KNOWN_LANDMARKS:
        return KNOWN_LANDMARKS[key]
    if key in _GEO_MEM_CACHE:
        return _GEO_MEM_CACHE[key]
    if store is not None:
        cached = store.get_geo_cache(key)
        if cached:
            coords = (float(cached["lat"]), float(cached["lon"]))
            _GEO_MEM_CACHE[key] = coords
            return coords

    if not allow_network:
        return None

    try:
        url = f"https://nominatim.openstreetmap.org/search?format=json&limit=1&q={urllib.parse.quote(place)}"
        req = urllib.request.Request(url, headers={"User-Agent": "MAVE-PersonalOS"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            items = json.loads(resp.read().decode("utf-8"))
            if items:
                lat = float(items[0]["lat"])
                lon = float(items[0]["lon"])
                coords = (lat, lon)
                _GEO_MEM_CACHE[key] = coords
                if store is not None:
                    store.set_geo_cache(key, lat, lon, items[0].get("display_name", place))
                return coords
    except Exception as err:
        log.debug("Nominatim geocode fallback for '%s': %s", place, err)
    return None


def estimate_route_travel(
    origin: str,
    destination: str,
    *,
    day: str = "Sunday",
    hour: int = 18,
    store: Optional[Os1Store] = None,
    allow_network: bool = True,
) -> RouteEstimate:
    """Compute road distance, base drive time, and traffic-adjusted ETA."""
    is_peak = (day.lower() in ("friday", "sunday") and hour >= 16) or (8 <= hour <= 10) or (17 <= hour <= 19)
    cache_key = (origin.lower().strip(), destination.lower().strip(), is_peak)
    now = time.monotonic()
    cached_route = _ROUTE_MEM_CACHE.get(cache_key)
    if cached_route and (now - cached_route[0]) < 300.0:
        return cached_route[1]

    traffic_mult = 1.45 if is_peak else 1.12
    traffic_level = "heavy" if is_peak else "moderate"

    coords_a = geocode_place(origin, store=store, allow_network=allow_network)
    coords_b = geocode_place(destination, store=store, allow_network=allow_network)

    if coords_a and coords_b and allow_network:
        try:
            url = (
                f"https://router.project-osrm.org/route/v1/driving/"
                f"{coords_a[1]},{coords_a[0]};{coords_b[1]},{coords_b[0]}?overview=false"
            )
            req = urllib.request.Request(url, headers={"User-Agent": "MAVE-PersonalOS"})
            with urllib.request.urlopen(req, timeout=2.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                routes = data.get("routes") or []
                if routes:
                    dist_km = round(routes[0]["distance"] / 1000.0, 2)
                    base_min = max(5, math.ceil(routes[0]["duration"] / 60.0))
                    adj_min = math.ceil(base_min * traffic_mult) + 8
                    est = RouteEstimate(
                        distance_km=dist_km,
                        base_duration_min=base_min,
                        traffic_adjusted_min=adj_min,
                        traffic_level=traffic_level,
                        source="osrm_live",
                    )
                    _ROUTE_MEM_CACHE[cache_key] = (now, est)
                    return est
        except Exception as err:
            log.debug("OSRM route fallback: %s", err)

    dist_km = round(_haversine_km(*coords_a, *coords_b), 2) if (coords_a and coords_b) else 8.5
    speed_kmh = 18.0 if is_peak else 28.0
    base_min = max(8, math.ceil((dist_km / speed_kmh) * 60))
    adj_min = base_min + 10
    est = RouteEstimate(
        distance_km=dist_km,
        base_duration_min=base_min,
        traffic_adjusted_min=adj_min,
        traffic_level=traffic_level,
        source="haversine_fallback",
    )
    _ROUTE_MEM_CACHE[cache_key] = (now, est)
    return est
