"""Render and check the collector's last 28 completed Pacific service days."""

import argparse
import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path

from backend.replay import PT
from scripts.backtest_overdue_dock import prospective
from scripts.position_disagreement_health import CSS as DISAGREEMENT_CSS
from scripts.position_disagreement_health import (
    load_position_disagreement,
    position_disagreement_section,
)
from scripts.score_dock_arrival_shadow import load_report as load_dock_arrival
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
    for i, (day, value) in enumerate(zip(days, values, strict=True)):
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


def dock_arrival_section(report):
    if report is None:
        return ""
    heading = "<h2>Dock arrival shadow</h2>"
    coverage = report["coverage"]
    if coverage.get("tracking_available") is False:
        return heading + "<p>This export has no dock-arrival archive.</p>"
    issues = coverage.get("monitored_issues", 0)
    saved = coverage.get("saved_issues", 0)
    if not saved and not coverage.get("orphaned_shadow_records"):
        return heading + "<p>No archived outlooks available for this period.</p>"
    mismatch = sum(
        coverage.get(key, 0)
        for key in ("archive_mismatch", "pair_mismatch", "orphaned_shadow_records")
    )
    header = (
        f"<p>{issues:,} / {saved:,} archived issues monitored. "
        f"{coverage.get('no_shadow_record', 0):,} without a shadow record. "
        f"{mismatch:,} archive mismatches.</p>"
    )
    if not report["total"].get("issued"):
        return heading + header + "<p>No changed estimates saved.</p>"
    terminals = {"3": "Bainbridge", "7": "Seattle", "8": "Edmonds", "12": "Kingston"}
    results = []
    for direction, row in sorted(report["by_direction"].items()):
        origin, destination = direction.split("-")
        scored = row.get("scored", 0)
        metrics = [
            f"{row.get(k, 0)}"
            for k in (
                "issued",
                "scored",
                "unresolved",
                "ambiguous",
                "already_departed_at_issue",
            )
        ]
        if scored:
            for baseline, candidate in (
                ("baseline_abs_seconds", "candidate_abs_seconds"),
                ("baseline_over_10_early", "candidate_over_10_early"),
                ("baseline_over_5_late", "candidate_over_5_late"),
            ):
                a, b = row.get(baseline, 0), row.get(candidate, 0)
                metrics.append(
                    f"{a / scored / 60:.1f} → {b / scored / 60:.1f}"
                    if baseline.endswith("seconds")
                    else f"{a} → {b}"
                )
        else:
            metrics.extend(["—"] * 3)
        label = f"{terminals[origin]} → {terminals[destination]}"
        results.append(
            "<tr>" + "".join(f"<td>{v}</td>" for v in [label, *metrics]) + "</tr>"
        )
    headers = (
        "Direction",
        "Changed",
        "Paired",
        "No departure clock",
        "Conflicting evidence",
        "Already departed at issue",
        "MAE (min)",
        "Over 10 min early",
        "Over 5 min late",
    )
    return (
        heading
        + header
        + "<p>One changed estimate per vessel and scheduled sailing. Arrows compare the saved estimate with the shadow estimate.</p>"
        + "<main><table><thead><tr>"
        + "".join(f"<th>{name}</th>" for name in headers)
        + "</tr></thead><tbody>"
        + "".join(results)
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


def render(
    days,
    shadow=None,
    *,
    vessel_fill=None,
    dock_arrival=None,
    position_disagreement=None,
):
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
    departure_html, departure_alerts = position_disagreement_section(
        position_disagreement, days
    )
    alerts.extend(departure_alerts)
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
            ("departure_late_over_10", "departure_samples", "late departure misses"),
        ]:
            prior_rates = []
            for day, leads in days.items():
                past = leads.get(lead, {})
                if day < last and past.get(denominator, 0) >= 10 and numerator in past:
                    prior_rates.append(past[numerator] / past[denominator])
            if (
                len(prior_rates) >= 7
                and row.get(denominator, 0) >= 10
                and numerator in row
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
    <style>body{{max-width:70rem;margin:auto;padding:2rem 1rem;font:16px system-ui;color:#183544;background:#fbfcfc}}h1,h2,figure{{margin:1rem 0}}h1{{font-size:2rem}}h2{{font-size:1.5rem}}section{{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:2rem}}figure{{border-top:2px solid #216780;padding-top:.6rem}}strong{{display:block;font-size:1.8rem}}small{{color:#435767}}table{{border-collapse:collapse;font-variant-numeric:tabular-nums}}td,th{{padding:.45rem;text-align:right;border-bottom:1px solid #d4dadd}}main{{overflow-x:auto}}li{{color:#933d13}}{VESSEL_FILL_CSS if fill_html or departure_html else ""}{DISAGREEMENT_CSS if departure_html else ""}</style>
    <h1>Prediction health</h1><p>Completed service days {min(days)} through {last} · Pacific · {source} forecasts</p>
    <ul>{"".join(f"<li>{a}</li>" for a in alerts)}</ul><h2>15 minutes before schedule</h2>
    <section>{"".join(chart(days, key) for key in METRICS)}</section>
    {("<details><summary>Comparisons with insufficient data</summary><ul>" + "".join(f"<li>{v}</li>" for v in unassessed) + "</ul></details>") if unassessed else ""}
    {fill_html}
    {departure_html}
    {shadow_section(shadow)}
    {dock_arrival_section(dock_arrival)}
    <h2>Outcomes by lead time</h2><p>Timetable coverage counts a direction-minute when a dated schedule available at the cutoff listed service in that direction for the day. Gaps can hide sailings. Outlook calls use the collector generation clock. Late misses are predictions over ten minutes after actual departure. Dashes indicate missing measurements.</p>
    <main><table><thead><tr>{"".join(f"<th>{v}</th>" for v in ["Service day", "Lead (min)", "Calls / timetable slots", "Timetable direction-minutes covered / possible", "Slots without recent outlook", "Slots absent from latest outlook", "Eligible", "Fill scored", "Conditional warnings resolved / issued", "False room / room", "Late misses / departures", "Departure MAE (min)", "Fill times bracketed / issued", "Median minimum fill error (min)", "Median observation interval (min)", "Fill estimates early / late"])}</tr></thead>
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
        help="Collector SQLite export for matched overdue and dock-arrival departure forecasts",
    )
    parser.add_argument(
        "--vessel-fill-db",
        type=Path,
        help="Collector SQLite export for the vessel-aware drive-on scorecard",
    )
    parser.add_argument(
        "--position-disagreement-db",
        type=Path,
        help="Collector SQLite export for the position-disagreement scorecard",
    )
    args = parser.parse_args()
    days = load_days(args.directory, args.through)
    html, warnings = render(
        days,
        load_shadow(args.shadow_db, days) if args.shadow_db else None,
        dock_arrival=load_dock_arrival(args.shadow_db, min(days), max(days))
        if args.shadow_db
        else None,
        vessel_fill=load_vessel_fill(args.vessel_fill_db, days)
        if args.vessel_fill_db
        else None,
        position_disagreement=load_position_disagreement(
            args.position_disagreement_db, days
        )
        if args.position_disagreement_db
        else None,
    )
    args.output.write_text(html)
    print(json.dumps({"through": args.through.isoformat(), "warnings": warnings}))
    raise SystemExit(int(args.check and bool(warnings)))
