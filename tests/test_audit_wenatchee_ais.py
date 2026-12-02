from datetime import UTC, datetime, timedelta
from io import StringIO

from scripts.audit_wenatchee_ais import ais_track


def test_track_orders_points_and_excludes_conflicting_or_other_vessel_rows():
    data = StringIO("""mmsi,base_date_time,longitude,latitude
366749710,2025-11-14 05:08:00,-122.339414,47.602527
366749710,2025-11-14 05:02:00,-122.400000,47.613000
366749710,2025-11-14 05:03:00,-122.509842,47.622558
366749710,2025-11-14 05:03:00,-122.339414,47.602527
366749710,2025-11-14 05:00:00,-122.509842,47.622558
366749710,2025-11-14 05:00:00,-122.509842,47.622558
366700000,2025-11-14 05:01:00,-122.339414,47.602527
""")
    start = datetime(2025, 11, 14, 5, tzinfo=UTC)
    report = ais_track(data, start, start + timedelta(minutes=10))
    assert report["points"] == 3
    assert report["ambiguous_timestamps"] == 1
    assert report["maximum_gap_seconds"] == 360
    assert [row["area"] for row in report["transitions"]] == [
        "Bainbridge",
        "outside_terminal_areas",
        "Seattle",
    ]
    assert report["transitions"][1]["previous"] == "2025-11-13T21:00:00-08:00"
