"""Render the paired vessel-aware drive-on comparison for Prediction Health."""

import sqlite3
from contextlib import closing
from datetime import datetime, time, timedelta

from backend.replay import PT
from scripts.score_vessel_fill_shadow import score

POLICIES = {
    "saved": "Saved forecast",
    "calendar": "Calendar guard",
    "space_trend": "Space trend",
    "vessel_risk": "Vessel-aware",
}
DIRECTIONS = {
    "3-7": "Bainbridge → Seattle",
    "7-3": "Seattle → Bainbridge",
    "8-12": "Edmonds → Kingston",
    "12-8": "Kingston → Edmonds",
}
CSS = """
.fill-comparison { width:100%; }
.fill-comparison th, .fill-comparison td { width:35%; padding:.55rem .65rem; text-align:left; }
.fill-comparison th:first-child { width:30%; padding-left:0; }
.fill-measure { display:flex; flex-wrap:wrap; justify-content:space-between; gap:.15rem .5rem; }
.fill-track { height:.35rem; margin-top:.35rem; background:#e4ecef; }
.fill-track > span { display:block; height:100%; background:#216780; }
.fill-errors .fill-track > span { background:#9d4a2b; }
.fill-note { max-width:68ch; }
.fill-details { margin:1rem 0; }
.fill-details summary { cursor:pointer; }
.fill-details summary:focus-visible { outline:2px solid #216780; outline-offset:3px; }
.fill-detail-table { overflow-x:auto; margin-top:.5rem; }
.fill-detail-table th:first-child { text-align:left; }
@media (max-width:35rem) { .fill-comparison th, .fill-comparison td { padding:.45rem .25rem; } }
"""


def load_vessel_fill(path, days):
    start = datetime.combine(min(days), time(3), PT).timestamp()
    end = datetime.combine(max(days) + timedelta(days=1), time(3), PT).timestamp()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        tables = {
            name
            for (name,) in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if (
            not {
                "outlook_clocks",
                "drive_on_replays",
                "delay_fill_shadow",
                "sailing_events",
            }
            <= tables
        ):
            return {"schema_missing": True}
        return score(db, start, end)


def ratio_bar(numerator, denominator, empty):
    if not denominator:
        return f"<small>{empty}</small>"
    fraction = numerator / denominator
    return (
        f'<div class="fill-measure"><span>{numerator:,} / {denominator:,}</span>'
        f"<span>{fraction:.1%}</span></div>"
        '<div class="fill-track" aria-hidden="true">'
        f'<span style="width:{fraction:.4%}"></span></div>'
    )


def room_results(group, policy):
    stats = group["policies"][policy]
    errors = (
        f"{stats['false_room']:,} / {stats['resolved_room']:,}"
        if stats["resolved_room"]
        else "No resolved calls"
    )
    return f"{errors} · {stats['room_calls']:,} issued"


def details(summary, heading, groups):
    rows = []
    for label, group in groups:
        cells = (
            (
                group["coverage"].get("paired", 0),
                group["resolved"],
                group["saved_room_without_pair"],
                room_results(group, "saved"),
                room_results(group, "vessel_risk"),
            )
            if group is not None
            else ("—",) * 5
        )
        rows.append(
            f'<tr><th scope="row">{label}</th>'
            + "".join(
                f"<td>{cell:,}</td>" if isinstance(cell, int) else f"<td>{cell}</td>"
                for cell in cells
            )
            + "</tr>"
        )
    return (
        f'<details class="fill-details"><summary>{summary}</summary>'
        '<p class="fill-note">For each policy, false room / resolved room followed by total room calls issued.</p>'
        f'<div class="fill-detail-table"><table><thead><tr><th scope="col">{heading}</th>'
        '<th scope="col">Paired</th><th scope="col">Outcomes</th><th scope="col">Saved room without a pair</th>'
        '<th scope="col">Saved forecast</th><th scope="col">Vessel-aware</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div></details>"
    )


def fill_timing_section(counts):
    if counts is None:
        return ""
    heading = "<h3>Drive-on fill timing at 15 minutes</h3>"
    issued = counts.get("issued", 0)
    if not issued:
        return heading + "<p>No saved fill times at this cutoff.</p>"
    paired = counts.get("paired", 0)
    bracketed = counts.get("bracketed", 0)
    coverage = (
        f"<p>{paired:,} / {issued:,} timed forecasts paired · "
        f"{bracketed:,} with an observed fill interval</p>"
    )
    if not bracketed:
        return heading + coverage + "<p>No paired fill intervals yet.</p>"

    rows = []
    for label, value in (
        ("Saved forecast", "baseline"),
        ("Shorter-trend blend", "candidate"),
    ):
        error = counts[f"{value}_error_seconds"] / 60 / bracketed
        rows.append(
            f'<tr><th scope="row">{label}</th><td>{error:.2f}</td>'
            f"<td>{counts[f'{value}_late']:,}</td>"
            f"<td>{counts[f'{value}_over_five_late']:,}</td></tr>"
        )
    return (
        heading + coverage + f"<p>{counts['avoided_late']:,} late estimates avoided · "
        f"{counts['introduced_late']:,} introduced</p>"
        + '<div class="fill-detail-table"><table><thead><tr>'
        '<th scope="col">Estimate</th><th scope="col">Mean error outside interval (min)</th>'
        '<th scope="col">After first zero</th><th scope="col">Over five minutes late</th>'
        f"</tr></thead><tbody>{''.join(rows)}</tbody></table></div>"
    )


def vessel_fill_section(report, days):
    if report is None:
        return "", []
    heading = (
        '<div role="region" aria-labelledby="vessel-fill">'
        '<h2 id="vessel-fill">Vessel-aware drive-on forecast</h2>'
    )
    if report.get("schema_missing"):
        message = "This SQLite export lacks the tables needed to pair saved outlooks with vessel-aware scores."
        return heading + f"<p>{message}</p></div>", [message]

    last = str(max(days))
    latest = report["by_day"].get(last, {})
    warnings = []
    if not latest.get("coverage", {}).get("paired"):
        warnings.append(f"No paired vessel-aware fill forecasts on {last}.")
    elif not latest["resolved"]:
        warnings.append(f"No resolved vessel-aware fill outcomes on {last}.")

    total = report["total"]
    timing = fill_timing_section(total.get("fill_timing"))
    pairs = total["coverage"].get("paired", 0)
    paired_days = sum(
        bool(group["coverage"].get("paired")) for group in report["by_day"].values()
    )
    forecasts = "forecast" if pairs == 1 else "forecasts"
    outcome = "outcome" if total["resolved"] == 1 else "outcomes"
    subtitle = (
        f"{report['lead_minutes']} minutes before schedule · {pairs:,} paired {forecasts} · "
        f"{total['resolved']:,} resolved {outcome} · {paired_days}/{len(days)} days paired"
    )
    if not pairs:
        comparison = "<p>No paired forecasts in this date range.</p>"
    else:
        rows = []
        for key, title in POLICIES.items():
            stats = total["policies"][key]
            rows.append(
                f'<tr><th scope="row">{title}</th>'
                f"<td>{ratio_bar(stats['room_calls'], pairs, 'No paired calls')}</td>"
                f'<td class="fill-errors">{ratio_bar(stats["false_room"], stats["resolved_room"], "No resolved room calls")}</td></tr>'
            )
        comparison = (
            '<table class="fill-comparison" aria-labelledby="vessel-fill">'
            '<thead><tr><th scope="col">Policy</th><th scope="col">Room calls / paired</th>'
            '<th scope="col">False room / resolved room</th></tr></thead>'
            f"<tbody>{''.join(rows)}</tbody></table>"
        )
    daily = details(
        "Daily pairing and outcomes",
        "Pacific service day",
        (
            (str(day), report["by_day"].get(str(day)))
            for day in sorted(days, reverse=True)
        ),
    )
    directions = details(
        "Pairing and outcomes by direction",
        "Direction",
        ((label, report["by_direction"].get(key)) for key, label in DIRECTIONS.items()),
    )
    gap = total["saved_room_without_pair"]
    pairing_note = (
        f'<p class="fill-note">Saved room calls without a matching shadow score · {gap:,}. '
        "Some saved calls fall outside the shadow model’s eligibility rules.</p>"
    )
    sample_note = (
        '<p class="fill-note">Policies may offer room on different sailings. '
        "Only calls with known outcomes enter their false-room rates. "
        "The export’s exact outlook retention limits the days available for pairing.</p>"
    )
    return (
        f'{heading}<p class="fill-note">{subtitle}</p>{comparison}{sample_note}{pairing_note}{daily}{directions}{timing}</div>',
        warnings,
    )
