"""Frozen alternative for an already issued drive-on fill time."""

from .drive_on import depletion_rate, depletion_window

VERSION = "fill-rate-blend-15m-v1"
SHORT_WINDOW_SECONDS = 900


def comparison(row, known_issues):
    """Apply the held-out 15-minute policy to the saved outlook inputs."""
    if row.get("state") != "filling" or type(row.get("fill")) is not int:
        return None
    issue, departure, baseline = row["observed"], row["departure"], row["fill"]
    points = row.get("points")
    if (
        not points
        or type(departure) is not int
        or not issue <= baseline <= departure
        or tuple(points[-1]) != (issue, row["remaining"])
        or any(a[0] >= b[0] for a, b in zip(points, points[1:], strict=False))
    ):
        return None
    lower = max(issue - SHORT_WINDOW_SECONDS, max(row.get("breaks", ()), default=0))
    # Thirty points are retained on the public outlook. A fast poll cadence
    # can truncate part of the shorter window too.
    if len(points) == 30 and lower < points[0][0]:
        return None
    point_stamps = {stamp for stamp, _ in points}
    omitted = max(
        (
            stamp
            for stamp in known_issues
            if lower <= stamp < issue and stamp not in point_stamps
        ),
        default=lower - 1,
    )
    window = depletion_window(
        [(stamp, n) for stamp, n in points if stamp >= lower and stamp > omitted],
        issue,
        SHORT_WINDOW_SECONDS,
    )
    short = None
    candidate = baseline
    if len(window) >= 3 and window[-1][0] - window[0][0] >= 300:
        rate = depletion_rate(window)
        if rate > 0:
            short = max(issue, min(departure, round(issue + window[-1][1] / rate)))
            candidate = round(baseline + min(300, max(-300, (short - baseline) / 2)))
    return {
        "version": VERSION,
        "baseline": baseline,
        "candidate": candidate,
        "short_point": short,
        "readings": len(window),
    }
