"""Render same-decision departure comparisons for the developer health report."""

from datetime import datetime
from html import escape
from math import ceil

from backend.replay import PT

MODELS = ("reference", "candidate")
PLOTS = (
    ("wrong_next_sailing", "Wrong next sailing"),
    ("late_over_10", "Departure estimate more than 10 min late"),
)
TERMINALS = {3: "Bainbridge", 7: "Seattle", 8: "Edmonds", 12: "Kingston"}
FLAGS = {
    "wrong_next_sailing": "Wrong next sailing",
    "late_over_10": "Over 10 min late",
    "already_departed": "Boat had already left",
}
CSS = """
.next-departure { margin-block: 2.5rem; }
.next-departure p { max-width: 68ch; }
.next-departure .comparison-plots { grid-template-columns: repeat(auto-fit,minmax(min(100%,26rem),1fr)); gap: 1.25rem; }
.next-departure figure { margin: 0; border-top: 1px solid #a3b2b8; }
.next-departure figcaption { font-weight: 650; }
.comparison-plots svg { display: block; width: 100%; }
.next-departure .legend { display: flex; flex-wrap: wrap; gap: .5rem 1.5rem; list-style: none; padding: 0; font-size: .9rem; }
.next-departure .reference { color: #216780; }
.next-departure .candidate { color: #854323; }
.next-departure .legend span::before { content: ""; display: inline-block; width: 1.4rem; margin-right: .5rem; vertical-align: middle; border-top: 2px solid; }
.next-departure .legend .candidate::before { border-top-style: dashed; }
.next-departure details { border-top: 1px solid #d4dadd; padding: .6rem 0; }
.next-departure summary { cursor: pointer; padding: .25rem; }
.next-departure summary:focus-visible { outline: 2px solid #216780; outline-offset: 3px; }
.next-departure .case-times { margin: .25rem 0 .75rem; }
.next-departure .case-times div { display: grid; grid-template-columns: minmax(7rem, 1fr) minmax(0, 3fr); gap: .65rem; padding: .2rem 0; }
.next-departure .case-times dd { margin: 0; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.next-departure .comparison-table { overflow-x: auto; }
"""


def local(stamp):
    time = datetime.fromtimestamp(stamp, PT)
    fraction = f".{time.microsecond:06d}".rstrip("0") if time.microsecond else ""
    return time.strftime("%b %-d, %-I:%M:%S") + fraction + time.strftime(" %p %Z")


def comparison_rows(days, report):
    if report.get("truth") != "next_recorded_departure":
        raise ValueError("Expected a next-departure score report")
    rows = {}
    for day in days:
        row = report["daily"].get(day.isoformat())
        if row is not None:
            n = row["shared_scored"]
            if (
                not 0 <= n <= min(row["known_next"], row["paired_issues"])
                or max(row["known_next"], row["paired_issues"]) > row["decisions"]
                or any(
                    row[f"shared_{model}"]["scored"] != n
                    or any(
                        not 0 <= row[f"shared_{model}"][key] <= n for key, _ in PLOTS
                    )
                    for model in MODELS
                )
            ):
                raise ValueError(f"Invalid paired departure counts for {day}")
        rows[day] = row
    return rows


def plot(rows, key, title, labels):
    values = {
        model: [
            row[f"shared_{model}"][key] / row["shared_scored"]
            if row and row["shared_scored"]
            else None
            for row in rows.values()
        ]
        for model in MODELS
    }
    height = max(
        (value for data in values.values() for value in data if value is not None),
        default=0,
    )
    ceiling = max(1, ceil(height * 10)) / 10
    guides = []
    for fraction, y in ((1, 15), (0.5, 66), (0, 117)):
        guides.append(
            f'<path d="M45 {y}H430" stroke="#ced8db"/><text x="39" y="{y + 4}" text-anchor="end">{ceiling * fraction:.0%}</text>'
        )
    series = []
    for model, data in values.items():
        path, dots = [], []
        command = "M"
        for index, (day, value) in enumerate(zip(rows, data, strict=True)):
            if value is None:
                command = "M"
                continue
            x = 237.5 if len(rows) == 1 else 45 + 385 * index / (len(rows) - 1)
            y = 117 - 102 * value / ceiling
            path.append(f"{command}{x:.2f},{y:.2f}")
            command = "L"
            n = rows[day]["shared_scored"]
            dots.append(
                f'<circle cx="{x:.2f}" cy="{y:.2f}" r="2.6"><title>{day} · {labels[model]} · {value:.1%} of {n:,} shared decisions</title></circle>'
            )
        dash = ' stroke-dasharray="5 4"' if model == "candidate" else ""
        series.append(
            f'<g class="{model}"><path d="{" ".join(path)}" fill="none" stroke="currentColor" stroke-width="2.25"{dash}/>'
            f'<g fill="currentColor">{"".join(dots)}</g></g>'
        )
    first, last = (day.strftime("%b %-d") for day in (min(rows), max(rows)))
    dates = (
        f'<text x="237.5" y="141" text-anchor="middle">{first}</text>'
        if len(rows) == 1
        else f'<text x="45" y="141">{first}</text><text x="430" y="141" text-anchor="end">{last}</text>'
    )
    return (
        f'<figure><figcaption>{title}</figcaption><svg viewBox="0 0 445 148" role="img" '
        f'aria-label="{title}, reference and candidate by Pacific service day. Exact counts in Daily comparison.">'
        f'<g fill="#435767" font-size="13">{"".join(guides)}'
        f"{dates}</g>"
        f"{''.join(series)}</svg></figure>"
    )


def daily_comparison(rows):
    headlines = (
        "Pacific service day",
        "Paired issues / decisions",
        "Shared scores / known next",
        "Distinct sailings",
        "Wrong sailing, ref / candidate",
        ">10 min late, ref / candidate",
    )
    body = []
    for day, row in reversed(rows.items()):
        if row is None:
            body.append(
                f'<tr><th scope="row">{day}</th><td colspan="5">No report</td></tr>'
            )
            continue
        stats = [
            f"{row['paired_issues']:,} / {row['decisions']:,}",
            f"{row['shared_scored']:,} / {row['known_next']:,}",
            f"{row['shared_sailings']:,}",
        ]
        stats.extend(
            " / ".join(f"{row[f'shared_{model}'][key]:,}" for model in MODELS)
            if row["shared_scored"]
            else "No shared scores"
            for key, _ in PLOTS
        )
        body.append(
            f'<tr><th scope="row">{day}</th>'
            + "".join(f"<td>{value}</td>" for value in stats)
            + "</tr>"
        )
    return (
        '<details><summary>Daily comparison</summary><div class="comparison-table">'
        "<table><thead><tr>"
        + "".join(f'<th scope="col">{escape(headline)}</th>' for headline in headlines)
        + "</tr></thead><tbody>"
        + "".join(body)
        + "</tbody></table></div></details>"
    )


def example_details(examples, labels):
    result = []
    for item in examples:
        a, b = item["direction"]
        values = []
        for label, reading, flags in [
            ("Recorded next", item["recorded"], ()),
            *((labels[m], item[m], item["flags"][m]) for m in MODELS),
        ]:
            estimate, scheduled, vessel = reading
            reasons = " · " + ", ".join(FLAGS[key] for key in flags) if flags else ""
            values.append(
                f"<div><dt>{label}</dt><dd>{escape(vessel)} · {local(estimate)}"
                f" · scheduled {local(scheduled)}{reasons}</dd></div>"
            )
        result.append(
            f"<details><summary>{TERMINALS[a]} to {TERMINALS[b]} · {local(item['decision'])} decision</summary>"
            f'<p>Outlook issued {local(item["issue"])}</p><dl class="case-times">{"".join(values)}</dl></details>'
        )
    return f"<h3>Cases to inspect</h3>{''.join(result)}" if result else ""


def departure_comparison(days, report):
    if report is None:
        return "", []
    rows = comparison_rows(days, report)
    measured = [day for day, row in rows.items() if row and row["shared_scored"]]
    last = max(days)
    latest = rows[last]
    warnings = []
    if not latest or not latest["shared_scored"]:
        warnings.append(f"No shared next-departure outcomes for {last}.")
    heading = '<div class="next-departure"><h2>Which ferry leaves next?</h2>'
    coverage = f"{len(measured)} of {len(days)} service days scored."
    if not measured:
        return (
            heading
            + f"<p>No shared recorded outcomes in this window. {coverage}</p>"
            + daily_comparison(rows)
            + "</div>",
            warnings,
        )
    newest = measured[-1]
    row = rows[newest]
    first_day = next(day for day, value in rows.items() if value is not None)
    plot_rows = {day: value for day, value in rows.items() if day >= first_day}
    support = (
        f"<p>{coverage} Latest scored day {newest} · {row['shared_scored']:,} of {row['known_next']:,} decisions "
        f"with a recorded next boat scored for both forecasts · {row['shared_sailings']:,} distinct sailings.</p>"
    )
    labels = {
        "reference": "Reference",
        "candidate": "Loading-order shadow"
        if report.get("loading_order_shadow")
        else "Candidate",
    }
    legend = "".join(f'<span class="{m}">{labels[m]}</span>' for m in MODELS)
    examples = report.get("examples", {}).get(newest.isoformat(), ())
    return (
        heading
        + "<p>Every five minutes, compare the next vessel and its departure time using the same saved issue and recorded outcome. Gaps mark days without a shared score.</p>"
        + support
        + f'<div class="legend">{legend}</div>'
        + '<section class="comparison-plots">'
        + "".join(plot(plot_rows, key, title, labels) for key, title in PLOTS)
        + "</section>"
        + daily_comparison(rows)
        + example_details(examples, labels)
        + "</div>",
        warnings,
    )
