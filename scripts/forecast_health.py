"""Render and check the collector's last 28 completed Pacific service days."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from html import escape
from itertools import groupby
from pathlib import Path

from backend.queue_cameras import CAMERAS
from backend.replay import PT
from scripts.backtest_overdue_dock import prospective
from scripts.vessel_fill_health import CSS as VESSEL_FILL_CSS
from scripts.vessel_fill_health import load_vessel_fill, vessel_fill_section

METRICS = {
    "scored_fraction": "Drive-on calls with known outcomes / eligible assignments",
    "false_room_fraction": "Later reported zero / resolved room calls",
    "fill_time_median_minimum_error_minutes": "Median distance outside observed fill interval (minutes)",
    "departure_mae_minutes": "Mean absolute departure error (minutes)",
}


def load_days(directory, through):
    days = {}
    for i in range(27, -1, -1):
        day = through - timedelta(days=i)
        path = directory / f"{day}.json"
        rows = json.loads(path.read_text()) if path.is_file() else []
        days[day] = {row["lead_minutes"]: row for row in rows}
        if len(days[day]) != len(rows):
            raise ValueError(f"Duplicate lead in {path}")
    return days


def chart(days, key):
    # One fixed x coordinate per service date; a missing score breaks the line.
    values = [rows.get(15, {}).get(key) for rows in days.values()]
    known = [v for v in values if v is not None]
    ceiling = 1 if key.endswith("fraction") else max(5, max(known, default=0))
    path = []
    dots = []
    move = True
    previous_scope = None
    for i, (day, value) in enumerate(zip(days, values, strict=True)):
        scope = days[day].get(15, {}).get("score_scope", "assignment_history")
        if scope != previous_scope:
            move = True
        previous_scope = scope
        if value is None:
            move = True
            continue
        x, y = 8 + 304 * i / 27, 76 - 68 * value / ceiling
        path.append(f"{'M' if move else 'L'}{x:.1f},{y:.1f}")
        move = False
        dots.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.5"><title>{day}: {value:g}</title></circle>'
        )
    latest = values[-1]
    value_text = (
        "No score"
        if latest is None
        else (f"{latest:.1%}" if ceiling == 1 else f"{latest:g} min")
    )
    return f'''<figure><figcaption>{METRICS[key]}<strong>{value_text}</strong></figcaption>
    <svg viewBox="0 0 320 86" role="img" aria-label="Last 28 days, {len(known)} measured days">
    <path d="M8 8H312 M8 76H312" stroke="#d4dadd"/><path d="{" ".join(path)}" fill="none" stroke="#216780" stroke-width="2"/>
    <g fill="#216780">{"".join(dots)}</g></svg><small>Scale 0–{ceiling:g}{" (fraction)" if ceiling == 1 else " min"} · {len(known)}/28 days measured</small></figure>'''


def shadow_section(rows):
    if rows is None:
        return ""
    heading = "<h2>Overdue dock departures</h2>"
    if not rows:
        return heading + "<p>No saved shadow forecasts for these service dates.</p>"
    terminals = {3: "Bainbridge", 7: "Seattle", 8: "Edmonds", 12: "Kingston"}
    body = []
    for row in rows:
        models = [("Published", "published"), ("Fixed dwell", "matched_fixed")]
        if row["version"] != "remaining-dwell-v1":
            models.append(("Inbound dwell", "candidate"))
        origin = terminals.get(row["origin"], str(row["origin"]))
        dest = terminals.get(row["destination"], str(row["destination"]))
        cells = [
            f"{origin} → {dest}",
            row["version"],
            f"{row['resolved']} / {row['issued']}",
            row["resolved_sailings"],
            row["stale_dock_polls"],
        ]
        for i, (label, prefix) in enumerate(models):
            values = [
                label,
                row[prefix + "_mae"],
                row[prefix + "_late_over_2"],
                row[prefix + "_late_over_10"],
            ]
            group = (
                "".join(
                    f'<td rowspan="{len(models)}">{escape(str(value)) if value is not None else "—"}</td>'
                    for value in cells
                )
                if i == 0
                else ""
            )
            body.append(
                "<tr>"
                + group
                + "".join(
                    f"<td>{escape(str(value)) if value is not None else '—'}</td>"
                    for value in values
                )
                + "</tr>"
            )
    headers = [
        "Direction",
        "Saved cohort",
        "Resolved / issued polls",
        "Resolved sailings",
        "Already departed at issue",
        "Estimate",
        "MAE (min)",
        "Over 2 min late",
        "Over 10 min late",
    ]
    return (
        heading
        + "<p>Each group scores all resolved polls against recorded departures. “Already departed at issue” counts dock reports received at or after that departure. Those polls contribute to the errors shown. A sailing can appear in several polls.</p><main><table><thead><tr>"
        + "".join(f"<th>{name}</th>" for name in headers)
        + "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></main>"
    )


def load_shadow(path, days):
    start = datetime.combine(min(days), datetime.min.time(), PT).replace(hour=3)
    end = datetime.combine(
        max(days) + timedelta(days=1), datetime.min.time(), PT
    ).replace(hour=3)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dock_dwell_shadow'"
        ).fetchone():
            return []
        return prospective(db, int(start.timestamp()), int(end.timestamp()))


def load_public_feeds(directory, day):
    """Measure the archived observations available for one completed service day."""
    start = datetime(day.year, day.month, day.day, 3, tzinfo=PT)
    end = (start + timedelta(days=1)).timestamp()
    start = start.timestamp()
    series = {"WSF alert feed": []} | {
        f"Camera · {name.replace('_', ' ')}": [] for name in CAMERAS
    }

    alerts = directory / "wsf-bulletins.db"
    if alerts.is_file():
        with closing(
            sqlite3.connect(alerts.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            series["WSF alert feed"] = db.execute(
                """SELECT received_ms / 1000.0, revision_ms FROM bulletin_polls
                   WHERE received_ms >= ? AND received_ms < ?""",
                (int(start * 1000), int(end * 1000)),
            ).fetchall()
    cameras = directory / "kingston-cameras.db"
    if cameras.is_file():
        with closing(
            sqlite3.connect(cameras.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            for camera, stamp, digest in db.execute(
                """SELECT camera, received_at, digest FROM camera_polls
                   WHERE received_at >= ? AND received_at < ?""",
                (start, end),
            ):
                label = f"Camera · {camera.replace('_', ' ')}"
                if label in series:
                    series[label].append((stamp, digest))

    result = {}
    for label, polls in series.items():
        usable = sorted(
            (stamp, revision) for stamp, revision in polls if revision is not None
        )
        times = [start, *(stamp for stamp, _ in usable), end]
        repeated_minutes = None
        if label != "WSF alert feed" and usable:
            repeated_minutes = 0
            for _, group in groupby(usable, key=lambda poll: poll[1]):
                stamps = [stamp for stamp, _ in group]
                repeated_minutes = max(repeated_minutes, (stamps[-1] - stamps[0]) / 60)
        result[label] = dict(
            polls=len(polls),
            failures=len(polls) - len(usable),
            distinct=len({revision for _, revision in usable}),
            last_success=max((stamp for stamp, _ in usable), default=None),
            repeated_minutes=repeated_minutes,
            gap_minutes=max(b - a for a, b in zip(times, times[1:], strict=False)) / 60,
        )
    return result


def public_feeds_section(feeds):
    if feeds is None:
        return ""
    rows = []
    for label, entry in feeds.items():
        stamp = entry["last_success"]
        last = (
            datetime.fromtimestamp(stamp, PT).strftime("%I:%M:%S %p %Z")
            if stamp is not None
            else "—"
        )
        repeated = entry["repeated_minutes"]
        repeat_text = f"{repeated:.1f}" if repeated is not None else "—"
        rows.append(
            f'<tr><th scope="row">{escape(label)}</th><td>{entry["polls"]}</td>'
            f"<td>{entry['failures']}</td><td>{entry['distinct']}</td>"
            f"<td>{last}</td><td>{entry['gap_minutes']:.1f}</td><td>{repeat_text}</td></tr>"
        )
    return (
        "<h2>Public evidence for the latest service day</h2>"
        "<p>A successful poll can repeat an alert list or camera image. The longest gap "
        "between successful receipts includes the service-day boundaries. Matching image bytes show no change in the archived view.</p>"
        '<div style="overflow-x:auto"><table><thead><tr><th>Feed</th><th>Polls</th><th>Unusable</th>'
        "<th>Distinct revisions or images</th><th>Last successful receipt</th>"
        "<th>Longest gap (min)</th><th>Same image (min)</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div>"
    )


def render(days, shadow=None, public_feeds=None, *, vessel_fill=None):
    sources = {
        row.get("source", "unspecified")
        for leads in days.values()
        for row in leads.values()
    }
    if len(sources) > 1:
        raise ValueError("Cannot compare different forecast sources in one report")
    source = escape(next(iter(sources), "no reports"))
    last = max(days)
    fill_html, alerts = vessel_fill_section(vessel_fill, days)
    for label, entry in (public_feeds or {}).items():
        if not entry["polls"]:
            alerts.append(f"{label}: no archived polls on {last}.")
        # The overnight collector sleeps for ten minutes between cycles.
        elif entry["gap_minutes"] > 15:
            alerts.append(
                f"{label}: {entry['gap_minutes']:.1f} minutes without a successful receipt on {last}."
            )
        if (entry["repeated_minutes"] or 0) >= 30:
            alerts.append(
                f"{label}: same image bytes received over {entry['repeated_minutes']:.1f} minutes on {last}."
            )
    unassessed = []
    for lead in (5, 15, 30):
        row = days[last].get(lead)
        if not row:
            alerts.append(f"Missing daily report at {lead}-minute lead.")
            continue
        required = {
            "fill_time_bracketed",
            "fill_time_issued",
            "fill_time_forecast_late",
            "fill_time_forecast_early",
            "fill_time_median_bracket_minutes",
            "conditional_issued",
            "conditional_scored",
            "eligible",
            "scored",
            "predicted_space",
            "false_reassurance",
            "departure_samples",
            "departure_late_over_10",
            *METRICS,
        }
        missing = required.difference(row)
        if row.get("source") == "published":
            for key in (
                "departure_issued",
                "departure_late_over_2",
                "timetable_slots",
                "timetable_issued",
                "timetable_no_recent_publication",
                "timetable_no_recent_row",
                "timetable_direction_minutes",
                "timetable_possible_direction_minutes",
            ):
                if row.get(key) is None:
                    missing.add(key)
            if row.get("timetable_direction_minutes") == 0:
                alerts.append(f"No dated timetable evidence at {lead}-minute lead.")
        for key in (
            "fill_time_bracketed",
            "fill_time_issued",
            "fill_time_forecast_early",
            "fill_time_forecast_late",
        ):
            if row.get(key) is None:
                missing.add(key)
        for metric, denominator in [
            ("false_room_fraction", "predicted_space"),
            ("departure_mae_minutes", "departure_samples"),
            ("scored_fraction", "eligible"),
            ("fill_time_median_minimum_error_minutes", "fill_time_bracketed"),
            ("fill_time_median_bracket_minutes", "fill_time_bracketed"),
        ]:
            if row.get(denominator) and row.get(metric) is None:
                missing.add(metric)
        if missing:
            alerts.append(
                f"{lead}-minute report lacks required measurements: {', '.join(sorted(missing))}."
            )
        if not row.get("departure_samples"):
            alerts.append(f"No departure outcomes at {lead}-minute lead.")
        if not row.get("scored"):
            alerts.append(f"No resolved drive-on calls at {lead}-minute lead.")
        # Compare within lead only. This is a triage signal, not a significance test.
        for numerator, denominator, label in [
            ("false_reassurance", "predicted_space", "false room"),
            (
                "departure_late_over_2",
                "departure_samples",
                "departure misses (>2 min)",
            ),
            (
                "departure_late_over_10",
                "departure_samples",
                "departure misses (>10 min)",
            ),
        ]:
            prior_rates = []
            for day, leads in days.items():
                past = leads.get(lead, {})
                if (
                    day < last
                    and past.get(denominator, 0) >= 10
                    and past.get(numerator) is not None
                    and past.get("score_scope", "assignment_history")
                    == row.get("score_scope", "assignment_history")
                ):
                    prior_rates.append(past[numerator] / past[denominator])
            if (
                len(prior_rates) >= 7
                and row.get(denominator, 0) >= 10
                and row.get(numerator) is not None
            ):
                current = row[numerator] / row[denominator]
                if current > max(prior_rates):
                    alerts.append(
                        f"{lead}-minute {label} rate {current:.1%} exceeds the prior {len(prior_rates)} measured days (previous maximum {max(prior_rates):.1%})."
                    )
            else:
                unassessed.append(
                    f"{lead}-minute {label}: {row.get(denominator, 0)} current calls, {len(prior_rates)} comparable prior days."
                )
    rows = []
    for day, leads in reversed(days.items()):
        for lead in (5, 15, 30):
            row = leads.get(lead, {})

            def cell(key, row=row):
                return "—" if row.get(key) is None else escape(str(row[key]))

            cells = [
                str(day),
                str(lead),
                f"{cell('timetable_issued')} / {cell('timetable_slots')}",
                f"{cell('timetable_direction_minutes')} / {cell('timetable_possible_direction_minutes')}",
                cell("timetable_no_recent_publication"),
                cell("timetable_no_recent_row"),
                cell("eligible"),
                cell("scored"),
                f"{cell('conditional_scored')} / {cell('conditional_issued')}",
                f"{cell('false_reassurance')} / {cell('predicted_space')}",
                (
                    "Latest outlook"
                    if row.get("score_scope") == "latest_outlook"
                    else "Assignment history"
                    if row
                    else "—"
                ),
                cell("outlook_missing_at_cutoff"),
                cell("assignment_absent_from_outlook"),
                f"{cell('departure_samples')} / {cell('departure_issued')}",
                f"{cell('departure_late_over_2')} / {cell('departure_samples')}",
                f"{cell('departure_late_over_10')} / {cell('departure_samples')}",
                cell("departure_mae_minutes"),
                f"{cell('fill_time_bracketed')} / {cell('fill_time_issued')}",
                cell("fill_time_median_minimum_error_minutes"),
                cell("fill_time_median_bracket_minutes"),
                f"{cell('fill_time_forecast_early')} / {cell('fill_time_forecast_late')}",
            ]
            rows.append("<tr>" + "".join(f"<td>{v}</td>" for v in cells) + "</tr>")
    return (
        f"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>NextFerry forecast health</title>
    <style>body{{max-width:70rem;margin:auto;padding:2rem 1rem;font:16px system-ui;color:#183544;background:#fbfcfc}}h1,h2,figure{{margin:1rem 0}}section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:2rem}}figure{{border-top:2px solid #216780;padding-top:.6rem}}strong{{display:block;font-size:1.8rem}}small{{color:#435767}}table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}td,th{{padding:.45rem;text-align:right;border-bottom:1px solid #d4dadd}}main{{overflow-x:auto}}li{{color:#933d13}}{VESSEL_FILL_CSS if fill_html else ""}</style>
    <h1>Prediction health</h1><p>Completed service days {min(days)} through {last} · Pacific · {source} forecasts</p>
    <ul>{"".join(f"<li>{a}</li>" for a in alerts)}</ul><h2>15 minutes before schedule</h2>
    <section>{"".join(chart(days, key) for key in METRICS)}</section>
    {("<details><summary>Comparisons with insufficient data</summary><ul>" + "".join(f"<li>{v}</li>" for v in unassessed) + "</ul></details>") if unassessed else ""}
    {fill_html}
    {shadow_section(shadow)}
    {public_feeds_section(public_feeds)}
    <h2>Outcomes by lead time</h2><p>Timetable coverage counts a direction-minute when a dated schedule available at the cutoff listed service in that direction for the day. Gaps can hide sailings. Outlook calls use the collector generation clock. Departure misses count outlook estimates more than two or ten minutes after recorded departure. New daily reports score the latest complete outlook within six minutes of the cutoff, including timetable-based estimates. Earlier reports may use the latest row for an assignment. Resolved estimates have a matching departure outcome. Dashes indicate missing measurements.</p>
    <main><table><thead><tr>{"".join(f"<th>{v}</th>" for v in ["Service day", "Lead (min)", "Calls / timetable slots", "Timetable direction-minutes covered / possible", "Slots without recent outlook", "Slots absent from latest outlook", "Eligible", "Fill scored", "Conditional warnings resolved / issued", "False room / room", "Scoring sample", "Assignments without a recent outlook", "Assignments absent from latest outlook", "Departure outcomes / estimates", "Over 2 min late / outcomes", "Over 10 min late / outcomes", "Departure MAE (min)", "Fill times bracketed / issued", "Median minimum fill error (min)", "Median observation interval (min)", "Fill estimates early / late"])}</tr></thead>
    <tbody>{"".join(rows)}</tbody></table></main></html>""",
        alerts,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Collector backtests directory")
    parser.add_argument(
        "--through",
        type=date.fromisoformat,
        default=(datetime.now(PT) - timedelta(hours=3)).date() - timedelta(days=1),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--check", action="store_true", help="Exit 1 on missing latest-day evidence"
    )
    parser.add_argument(
        "--shadow-db",
        type=Path,
        help="Collector SQLite export for matched overdue departure forecasts",
    )
    parser.add_argument(
        "--archives",
        type=Path,
        help="Directory containing the WSF bulletin and Kingston camera archives",
    )
    parser.add_argument(
        "--vessel-fill-db",
        type=Path,
        help="Collector SQLite export for the vessel-aware drive-on scorecard",
    )
    args = parser.parse_args()
    days = load_days(args.directory, args.through)
    html, warnings = render(
        days,
        load_shadow(args.shadow_db, days) if args.shadow_db else None,
        load_public_feeds(args.archives, args.through) if args.archives else None,
        vessel_fill=load_vessel_fill(args.vessel_fill_db, days)
        if args.vessel_fill_db
        else None,
    )
    args.output.write_text(html)
    print(json.dumps({"through": args.through.isoformat(), "warnings": warnings}))
    raise SystemExit(int(args.check and bool(warnings)))
