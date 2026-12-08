"""Find earlier efforts on the same route, by comparing GPS tracks.

Tracks stay in data/tracks/ (see garmin_sync.track). Matching runs here in app code and returns only
activity ids and their stored stats, so neither the database nor Claude's tools ever hold a route.
"""
import json
import math
import sqlite3
from typing import Callable

from . import garmin_sync, metrics

DISTANCE_TOLERANCE = 0.2    # candidates must be within 20% of the activity's distance
START_M = 300               # starts must be this close; finishes needn't be, since watches stop at different places
MEAN_GAP_M = 40             # average distance from each route to the nearest point of the other
FAR_GAP_M = 100             # and 90% of points within this, so a shared start with a detour doesn't count
FETCH_LIMIT = 10            # tracks fetched from Garmin per request; the rest are cached by sync


def _haversine(a: list[float], b: list[float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(h))


def _resample(points: list[list[float]], n: int, origin: list[float]) -> list[tuple[float, float]]:
    """n points evenly spaced along the route, in metres from origin (flat-earth is fine at route scale),
    so routes recorded at different rates line up."""
    lat0 = math.radians(origin[0])
    xy = [(math.radians(lon - origin[1]) * 6_371_000 * math.cos(lat0), math.radians(lat - origin[0]) * 6_371_000)
          for lat, lon in points]
    cum = [0.0]
    for (x1, y1), (x2, y2) in zip(xy, xy[1:]):
        cum.append(cum[-1] + math.hypot(x2 - x1, y2 - y1))
    total, out, j = cum[-1], [], 0
    for i in range(n):
        target = total * i / (n - 1)
        while j < len(cum) - 2 and cum[j + 1] < target:
            j += 1
        span = cum[j + 1] - cum[j]
        t = (target - cum[j]) / span if span else 0
        (x1, y1), (x2, y2) = xy[j], xy[j + 1]
        out.append((x1 + (x2 - x1) * t, y1 + (y2 - y1) * t))
    return out


def _gaps(a: list[tuple], b: list[tuple]) -> list[float]:
    """For each point of a, the distance to the nearest point of b."""
    return [min(math.hypot(x - bx, y - by) for bx, by in b) for x, y in a]


def _aligned_gap(a: list[tuple], b: list[tuple]) -> float:
    """Average gap when b is walked in order alongside a (dynamic time warping), so direction counts."""
    prev = [0.0] + [math.inf] * len(b)
    for ax, ay in a:
        cur = [math.inf] * (len(b) + 1)
        for j, (bx, by) in enumerate(b, 1):
            cur[j] = math.hypot(ax - bx, ay - by) + min(prev[j], prev[j - 1], cur[j - 1])
        prev = cur
    return prev[-1] / len(a)


def same_route(a: list[list[float]], b: list[list[float]]) -> bool:
    """Same start, the same roads all the way, and the same way round. A loop run in reverse doesn't count."""
    if len(a) < 2 or len(b) < 2 or _haversine(a[0], b[0]) > START_M:
        return False
    ra, rb = _resample(a, 60, a[0]), _resample(b, 300, a[0])  # both in metres from a's start
    for gaps in (_gaps(ra, rb), _gaps(rb[::5], ra)):
        if sum(gaps) / len(gaps) > MEAN_GAP_M or sorted(gaps)[int(len(gaps) * 0.9)] > FAR_GAP_M:
            return False
    # Shape alone can't tell direction, and out-and-back stretches confuse nearest points, so compare
    # walking b forwards against walking it backwards.
    coarse = rb[::5]
    return _aligned_gap(ra, coarse) <= _aligned_gap(ra, coarse[::-1])


class _Tracks:
    """Cached tracks, plus up to FETCH_LIMIT fetched from Garmin with one shared login."""

    def __init__(self, fetch: Callable | None):
        self.fetch, self.budget, self.client = fetch, FETCH_LIMIT, None

    def get(self, source_id: str) -> list | None:
        path = garmin_sync.TRACK_DIR / f"{source_id}.json"
        if path.exists():
            return json.loads(path.read_text())
        if self.budget <= 0:
            return None
        self.budget -= 1
        try:
            if self.fetch:
                return self.fetch(source_id)
            self.client = self.client or garmin_sync.client()
            return garmin_sync.track(source_id, self.client)
        except Exception:
            self.budget = 0  # offline or not logged in: match against what's cached
            return None


def efforts(conn: sqlite3.Connection, source_id: str, fetch: Callable | None = None) -> list[dict]:
    """Every effort on this activity's route, oldest first, including this one. Empty when it has no repeats.

    `fetch(source_id)` stands in for Garmin in tests."""
    target = metrics.activity_detail(conn, source_id)
    if not target or not target["has_route"] or not target["distance_m"]:
        return []
    tracks = _Tracks(fetch)
    track = tracks.get(source_id)
    if not track:
        return []
    lo, hi = target["distance_m"] * (1 - DISTANCE_TOLERANCE), target["distance_m"] * (1 + DISTANCE_TOLERANCE)
    candidates = [r[0] for r in conn.execute(
        "SELECT source_id FROM activities WHERE sport = ? AND source_id != ? AND source_id LIKE 'garmin-%' "
        "AND distance_m BETWEEN ? AND ? ORDER BY start_time DESC", (target["sport"], source_id, lo, hi))]
    matches = [source_id]
    for sid in candidates:
        detail = metrics.activity_detail(conn, sid)
        if not detail["has_route"]:
            continue
        other = tracks.get(sid)
        if other and same_route(track, other):
            matches.append(sid)
    if len(matches) < 2:
        return []
    temps = dict(conn.execute(
        f"SELECT source_id, temp_c FROM activity_weather WHERE source_id IN ({','.join('?' * len(matches))})",
        matches).fetchall())
    rows = []
    for sid in matches:
        d = metrics.activity_detail(conn, sid)
        seconds = d["moving_s"] or d["duration_s"]
        rows.append(metrics._present({
            "source_id": sid, "start_time": d["start_time"], "name": d["name"], "current": sid == source_id,
            "distance_m": d["distance_m"], "duration_s": d["duration_s"], "moving_s": d["moving_s"],
            "speed": d["distance_m"] / seconds if seconds else None,
            "avg_hr": d["avg_hr"], "avg_power": d["avg_power"], "temp_c": temps.get(sid),
        }))
    return sorted(rows, key=lambda r: r["start_time"])
