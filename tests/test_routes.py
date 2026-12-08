"""Same-route matching. Routes are made-up lines near (0, 0), not real tracks."""
import json

from app import db, garmin_sync, routes

M = 1 / 111_320  # degrees of latitude per metre, near enough


def line(*legs, step=50):
    """A route from (0, 0) along legs of (north_m, east_m), with a point every `step` metres."""
    pts, lat, lon = [[0.0, 0.0]], 0.0, 0.0
    for north, east in legs:
        n = max(1, int(max(abs(north), abs(east)) / step))
        for _ in range(n):
            lat, lon = lat + north / n * M, lon + east / n * M
            pts.append([lat, lon])
    return pts


LOOP = line((1000, 0), (0, 1000), (-1000, 0), (0, -1000))


def shifted(points, north_m=0, east_m=0):
    return [[lat + north_m * M, lon + east_m * M] for lat, lon in points]


def add(conn, sid, start, track, distance_m=4000, **kw):
    raw = {"hasPolyline": True, "startTimeLocal": start, "movingDuration": kw.pop("moving_s", None)}
    db.upsert_activity(conn, {"source_id": sid, "start_time": start, "sport": kw.pop("sport", "running"),
                              "distance_m": distance_m, "raw_json": json.dumps(raw), **kw})
    if track is not None:
        garmin_sync.TRACK_DIR.mkdir(parents=True, exist_ok=True)
        (garmin_sync.TRACK_DIR / f"{sid}.json").write_text(json.dumps(track))


def offline(sid):
    raise RuntimeError("offline")


def test_same_loop_matches_despite_gps_drift_and_sampling():
    assert routes.same_route(LOOP, shifted(line((1000, 0), (0, 1000), (-1000, 0), (0, -1000), step=20), 15, -10))


def test_loop_run_the_other_way_round_does_not_match():
    reverse = line((0, 1000), (1000, 0), (0, -1000), (-1000, 0))
    assert not routes.same_route(LOOP, reverse)


def test_shared_start_with_a_different_route_does_not_match():
    assert not routes.same_route(LOOP, line((1000, 0), (0, -1000), (-1000, 0), (0, 1000)))


def test_distant_start_does_not_match():
    assert not routes.same_route(LOOP, shifted(LOOP, 1000, 0))


def test_finish_can_differ_when_the_watch_stops_late():
    assert routes.same_route(LOOP, line((1000, 0), (0, 1000), (-1000, 0), (0, -1000), (0, -150)))


def test_efforts_lists_matches_oldest_first(conn):
    add(conn, "garmin-1", "2026-01-05T07:00:00", LOOP, duration_s=1300, avg_hr=150, moving_s=1200)
    add(conn, "garmin-2", "2026-02-05T07:00:00", shifted(LOOP, 10, 10), duration_s=1250, avg_hr=148)
    add(conn, "garmin-3", "2026-03-05T07:00:00", line((0, 1000), (1000, 0), (0, -1000), (-1000, 0)))  # reversed
    add(conn, "garmin-4", "2026-03-06T07:00:00", LOOP, distance_m=9000)          # too long to be a candidate
    add(conn, "garmin-5", "2026-03-07T07:00:00", LOOP, sport="cycling")          # other sport
    db.upsert_row(conn, "activity_weather", {"source_id": "garmin-2", "temp_c": 18.0})
    conn.commit()
    efforts = routes.efforts(conn, "garmin-2", fetch=offline)
    assert [e["source_id"] for e in efforts] == ["garmin-1", "garmin-2"]
    assert [e.get("current", False) for e in efforts] == [False, True]
    assert efforts[0]["speed"] == 4000 / 1200   # moving time where Garmin has it
    assert efforts[1]["speed"] == 4000 / 1250
    assert efforts[1]["temp_c"] == 18.0 and "temp_c" not in efforts[0]


def test_no_repeats_returns_nothing(conn):
    add(conn, "garmin-1", "2026-01-05T07:00:00", LOOP)
    conn.commit()
    assert routes.efforts(conn, "garmin-1", fetch=offline) == []


def test_missing_tracks_are_fetched_up_to_a_limit(conn, monkeypatch):
    monkeypatch.setattr(routes, "FETCH_LIMIT", 2)
    add(conn, "garmin-0", "2026-01-01T07:00:00", LOOP)
    for i in range(1, 5):
        add(conn, f"garmin-{i}", f"2026-01-0{i + 1}T07:00:00", None)
    conn.commit()
    asked = []

    def fetch(sid):
        asked.append(sid)
        return LOOP

    efforts = routes.efforts(conn, "garmin-0", fetch=fetch)
    assert len(asked) == 2 and len(efforts) == 3


def test_activity_without_a_route_has_no_efforts(conn):
    db.upsert_activity(conn, {"source_id": "garmin-1", "start_time": "2026-01-05T07:00:00", "sport": "running",
                              "distance_m": 4000, "raw_json": "{}"})
    conn.commit()
    assert routes.efforts(conn, "garmin-1", fetch=offline) == []
