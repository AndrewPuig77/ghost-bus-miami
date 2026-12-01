"""Unit tests for linear referencing and trip analysis (no database)."""

import pytest

from app.detection.analyze import (
    Ping,
    StopTime,
    TripTrack,
    analyze_trip,
    classify,
    locate_stops,
)
from app.detection.geometry import Path
from app.detection.job import had_collection_gap

LAT = 25.77
# About 2 km between stops along an east-west street.
STOP_LONS = [-80.30, -80.28, -80.26, -80.24]
T0 = 1_800_000_000.0


def street() -> Path:
    return Path([(-80.31, LAT), (-80.23, LAT)])


def stops(minutes_apart: float = 5) -> list[StopTime]:
    return [
        StopTime(i + 1, f"S{i + 1}", lon, LAT, T0 + i * minutes_apart * 60)
        for i, lon in enumerate(STOP_LONS)
    ]


def drive(
    delay_s: float = 0, every_s: float = 15, layover_s: float = 120, lat: float = LAT
) -> list[Ping]:
    """A bus that waits at the first stop, then drives the schedule `delay_s` late."""
    start, end = T0 + delay_s, T0 + delay_s + 15 * 60
    pings = []
    ts = start - layover_s
    while ts <= end + 120:
        progress = min(max((ts - start) / (end - start), 0.0), 1.0)
        lon = STOP_LONS[0] + progress * (STOP_LONS[-1] - STOP_LONS[0])
        pings.append(Ping(ts, lon, lat))
        ts += every_s
    return pings


def test_locate_on_a_straight_street():
    path = street()
    assert path.length == pytest.approx(8030, rel=0.01)
    along, offset = path.locate(-80.27, LAT + 0.0005)  # about 55 m north of the street
    assert along == pytest.approx(4015, rel=0.01)
    assert offset == pytest.approx(55, abs=2)


def test_out_and_back_path_uses_the_right_pass():
    # Out east and back west along the same street: stop order decides which pass.
    path = Path([(-80.30, LAT), (-80.24, LAT), (-80.30, LAT)])
    there_and_back = [
        StopTime(1, "A", -80.30, LAT, T0),
        StopTime(2, "B", -80.27, LAT, T0 + 300),
        StopTime(3, "C", -80.24, LAT, T0 + 600),
        StopTime(4, "B", -80.27, LAT, T0 + 900),
    ]
    positions = locate_stops(path, there_and_back)
    half = path.length / 2
    assert positions[1] == pytest.approx(half / 2, rel=0.01)
    assert positions[3] == pytest.approx(half * 1.5, rel=0.01)


def test_on_time_trip_is_completed_with_accurate_arrivals():
    track = analyze_trip(street(), stops(), drive())
    assert track.coverage == 1.0
    assert classify(track, canceled=False, data_gap=False) == "completed"
    # Departure from the first stop and arrivals elsewhere, within a few seconds.
    for arrival in track.arrivals:
        assert abs(arrival.delay_s) < 10
    assert track.on_time == 4
    assert track.start_delay_s is not None and track.end_delay_s is not None


def test_late_trip_measures_the_delay():
    track = analyze_trip(street(), stops(), drive(delay_s=600))
    assert [round(a.delay_s / 60) for a in track.arrivals] == [10, 10, 10, 10]
    assert track.on_time == 0
    assert track.median_delay_s == pytest.approx(600, abs=10)


def test_off_route_pings_are_ignored():
    detour = drive(lat=LAT + 0.01)  # about 1 km north of the street the whole way
    track = analyze_trip(street(), stops(), detour)
    assert track.pings_used == 0
    assert track.arrivals == []


def test_sparse_pings_do_not_invent_arrivals():
    track = analyze_trip(street(), stops(), drive(every_s=400))
    assert len(track.arrivals) < 4


def test_tracking_that_starts_mid_trip_is_partial():
    pings = [p for p in drive() if p.ts > T0 + 11 * 60]
    track = analyze_trip(street(), stops(), pings)
    assert [a.stop_id for a in track.arrivals] == ["S4"]
    assert classify(track, canceled=False, data_gap=False) == "partial"


@pytest.mark.parametrize(
    ("observed", "canceled", "gap", "expected"),
    [
        (0, False, False, "ghost"),
        (0, True, False, "canceled"),
        (0, True, True, "no_data"),  # a cancellation during our gap isn't judged either
        (0, False, True, "no_data"),
        (1, False, True, "no_data"),
        (1, False, False, "partial"),
        (2, True, True, "completed"),
    ],
)
def test_classify(observed, canceled, gap, expected):
    track = TripTrack.for_stops(stops())
    track.arrivals = analyze_trip(street(), stops(), drive()).arrivals[:observed]
    track.stops_total = 4
    assert classify(track, canceled, gap) == expected


def test_collection_gaps():
    runs = [T0 + i * 60 for i in range(0, 60)]  # a poll every minute for an hour
    assert not had_collection_gap(runs, T0 + 900, T0 + 1800)
    assert had_collection_gap(runs, T0 + 3000, T0 + 4000)  # runs stop before the trip ends
    assert had_collection_gap([], T0, T0 + 600)
    holed = [t for t in runs if not T0 + 1200 < t < T0 + 1600]
    assert had_collection_gap(holed, T0 + 900, T0 + 1800)
