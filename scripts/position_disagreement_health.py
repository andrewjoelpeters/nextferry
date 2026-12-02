"""Show position-disagreement coverage and outcomes in Prediction Health."""

import sqlite3
from contextlib import closing
from datetime import datetime, time, timedelta

from backend.replay import PT
from scripts.score_position_eta_shadow import score
from scripts.vessel_fill_health import DIRECTIONS, ratio_bar

CSS = """
.departure-note { max-width:68ch; }
.departure-days { margin:0 0 1.3rem; border:0; padding:0; }
.departure-days figcaption { font-weight:600; margin-bottom:.35rem; }
.departure-chart { display:grid; grid-template-columns:2.6rem minmax(0,1fr); gap:.4rem; }
.departure-axis { display:flex; flex-direction:column; justify-content:space-between; text-align:right; }
.departure-bars { display:grid; grid-auto-flow:column; grid-auto-columns:minmax(0,1fr);
  align-items:end; gap:2px; height:4rem; border-block:1px solid #b9cbd2; }
.departure-bars span[data-measured] { min-height:2px; background:#216780; }
.departure-dates { grid-column:2; display:flex; justify-content:space-between; }
.departure-results { width:100%; table-layout:fixed; }
.departure-results th, .departure-results td { padding:.45rem .55rem; text-align:left; vertical-align:top; }
.departure-results th:first-child { width:32%; padding-left:0; }
.departure-details { margin:.85rem 0; }
.departure-details summary { cursor:pointer; }
.departure-details summary:focus-visible { outline:2px solid #216780; outline-offset:3px; }
.departure-details th:first-child { text-align:left; }
.departure-details table { width:100%; }
.departure-details-scroll { overflow-x:auto; }
.departure-details-scroll:focus-visible { outline:2px solid #216780; outline-offset:3px; }
@media (max-width:35rem) {
  .departure-results th, .departure-results td { padding:.45rem .25rem; }
}
"""


def load_position_disagreement(path, days):
    start = datetime.combine(min(days), time(3), PT).timestamp()
    end = datetime.combine(max(days) + timedelta(days=1), time(3), PT).timestamp()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        if not {"outlook_clocks", "drive_on_replays", "sailing_events"} <= tables:
            return {"schema_missing": True}
        return score(db, start, end, disagreement=True)


def coverage_chart(days, daily):
    bars = []
    for day in sorted(days):
        counts = daily.get(str(day), {})
        issued = counts.get("issued", 0)
        if not issued:
            bars.append(f'<span title="{day} · No eligible saved departures"></span>')
            continue
        paired = counts.get("shadow_issues", 0)
        bars.append(
            f'<span data-measured title="{day} · {paired:,} / {issued:,}" '
            f'style="height:{paired / issued:.4%}"></span>'
        )
    return (
        '<figure class="departure-days"><figcaption>Daily shadow coverage</figcaption>'
        '<div class="departure-chart" aria-hidden="true">'
        '<small class="departure-axis"><span>100%</span><span>0%</span></small>'
        f'<div class="departure-bars">{"".join(bars)}</div>'
        f'<small class="departure-dates"><span>{min(days)}</span><span>{max(days)}</span></small>'
        "</div><small>Matching shadow issues / eligible saved departures. "
        "Blank days had no eligible saved departures.</small></figure>"
    )


def comparison(counts):
    resolved = counts.get("scored_changed", 0)
    if not resolved:
        return "<p>No recorded departures for changed forecasts in this period.</p>"
    rows = []
    for key, label in (
        ("over_10m_late", "Over 10 min late"),
        ("over_5m_early", "Over 5 min early"),
    ):
        bars = [
            ratio_bar(counts.get(f"{policy}_changed_{key}", 0), resolved, "")
            for policy in ("saved", "candidate")
        ]
        rows.append(
            f'<tr><th scope="row">{label}</th><td>{bars[0]}</td><td>{bars[1]}</td></tr>'
        )
    return (
        '<table class="departure-results" aria-label="Errors on resolved changed forecasts"><thead><tr>'
        '<th scope="col">On changed forecasts</th><th scope="col">Saved estimate</th>'
        '<th scope="col">Shadow estimate</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def details(summary, dimension, rows):
    body = []
    for label, counts in rows:
        figures = (
            (
                f"{counts.get('shadow_issues', 0):,} / {counts.get('issued', 0):,}",
                f"{counts.get('scored_changed', 0):,} / {counts.get('changed', 0):,}",
                f"{counts.get('invalid_shadow', 0):,}",
            )
            if counts is not None
            else ("—", "—", "—")
        )
        body.append(
            f'<tr><th scope="row">{label}</th>'
            + "".join(f"<td>{value}</td>" for value in figures)
            + "</tr>"
        )
    return (
        f'<details class="departure-details"><summary>{summary}</summary>'
        f'<div class="departure-details-scroll" role="region" aria-label="{summary}" tabindex="0">'
        f'<table><thead><tr><th scope="col">{dimension}</th>'
        '<th scope="col">Shadow issues / eligible departures</th>'
        '<th scope="col">Resolved changes / changes</th><th scope="col">Invalid pairs</th>'
        f"</tr></thead><tbody>{''.join(body)}</tbody></table></div></details>"
    )


def position_disagreement_section(report, days):
    if report is None:
        return "", []
    heading = (
        '<div role="region" aria-labelledby="position-disagreement">'
        '<h2 id="position-disagreement">Departure forecasts when vessel positions disagree</h2>'
    )
    if report.get("schema_missing"):
        message = "This SQLite export lacks the tables needed to pair position-disagreement forecasts."
        return heading + f"<p>{message}</p></div>", [message]

    daily = report["by_day"]
    last = str(max(days))
    latest = daily.get(last, {})
    counts = report["total"]
    warnings = []
    if not latest.get("issued"):
        warnings.append(
            f"No eligible saved departures for the position-disagreement check on {last}."
        )
    elif not latest.get("shadow_issues"):
        warnings.append(f"No matching position-disagreement shadow issues on {last}.")
    else:
        missing = latest.get("no_shadow_issue", 0)
        invalid = latest.get("invalid_shadow", 0)
        if missing:
            warnings.append(
                f"Position-disagreement shadow issues missing on {last} · {missing:,} eligible departures affected."
            )
        if invalid:
            warnings.append(
                f"Invalid position-disagreement pairs on {last} · {invalid:,} eligible departures affected."
            )
        if not latest.get("scored"):
            warnings.append(
                f"No recorded departures to score for position disagreements on {last}."
            )

    changed = counts.get("changed", 0)
    resolved = counts.get("scored_changed", 0)
    paired = counts.get("shadow_issues", 0)
    invalid = counts.get("invalid_shadow", 0)
    gaps = counts.get("no_shadow_issue", 0) + invalid
    if not paired:
        status = "No matching shadow issues during this period."
    elif paired == invalid:
        status = "No usable shadow pairs during this period."
    elif changed:
        status = (
            f"{resolved:,} of {changed:,} changed forecasts have a recorded departure."
        )
    elif gaps:
        status = "No earlier estimates in the usable pairs."
    else:
        status = "The shadow offered no earlier estimates during this period."
    if gaps and paired:
        status += f" Eligible departures without a usable pair · {gaps:,}."
    summary = f'<p class="departure-note">{report["lead_minutes"]} minutes before schedule · {status}</p>'
    daily_details = details(
        "Daily coverage and outcomes",
        "Pacific service day",
        ((str(day), daily.get(str(day))) for day in sorted(days, reverse=True)),
    )
    routes = details(
        "Coverage and outcomes by direction",
        "Direction",
        ((name, report["by_direction"].get(key)) for key, name in DIRECTIONS.items()),
    )
    source_note = '<p class="departure-note">Errors use WSDOT departure records. Check changed estimates against independent movement before promotion.</p>'
    return (
        heading
        + summary
        + coverage_chart(days, daily)
        + (comparison(counts) if changed else "")
        + source_note
        + daily_details
        + routes
        + "</div>",
        warnings,
    )
