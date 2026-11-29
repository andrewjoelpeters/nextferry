"""Render the drive-on page with deterministic point-in-time replay data."""

import argparse
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from backend.drive_on import forecast_with_evidence, load_replay
from backend.replay import PT

ROOT = Path(__file__).resolve().parents[1]


def cases():
    archive = json.loads(
        (ROOT / "tests/fixtures/wenatchee-2026-06-21.json").read_text()
    )
    dep = int(datetime.fromisoformat(archive["scheduled"]).timestamp())
    history = [
        (int(datetime.fromisoformat(t).timestamp()), n)
        for t, n, _ in archive["observations"]
        if n >= 0
    ]
    examples = [
        ("Late boat · archived observations", dep + 300, None, history, "unknown"),
        ("Filling quickly", dep - 900, 12, [], None),
        ("Little room for delay", dep - 900, 42, [], None),
        ("Room likely", dep - 900, 75, [], None),
        ("Reported full", dep - 900, 0, [], None),
        ("Display suppressed", dep - 900, None, [], "unknown"),
        ("Vessel swap", dep - 900, 48, [], "unknown"),
        ("Cancelled", dep - 900, None, [], "cancelled"),
    ]
    result = {}
    for label, now, count, points, state in examples:
        departure = dep  # The archive does not contain a published departure estimate.
        if count is not None:
            changes = (
                [36, 24, 12, 0]
                if label in ("Filling quickly", "Little room for delay")
                else [3, 2, 1, 0]
            )
            points = [(now - 300 * (3 - i), count + v) for i, v in enumerate(changes)]
            if label == "Vessel swap":
                points = points[-1:]
        points = [p for p in points if p[0] <= now]
        estimate, fill, evidence = forecast_with_evidence(points, now, departure)
        row = dict(
            origin=3,
            destination=7,
            vessel="Tacoma" if label == "Vessel swap" else "Wenatchee",
            scheduled=dep,
            departure=departure,
            points=points,
            remaining=count,
            evidence=evidence if state is None else None,
            state=state or estimate,
            fill=fill,
        )
        day = datetime.fromtimestamp(dep, PT).date()

        def schedule(offset, vessel):
            return [
                dict(
                    origin=a,
                    destination=b,
                    scheduled=dep + offset * 86400 + i * 3600,
                    vessel=vessel if i == 0 else "Tacoma",
                )
                for a, b in [(3, 7), (7, 3), (8, 12), (12, 8)]
                for i in range(-8, 11)
            ]

        result[label] = dict(
            live=dict(
                now=now,
                day=day.isoformat(),
                today=schedule(0, row["vessel"]),
                sailings=[row],
            ),
            week={
                (day + timedelta(days=d)).isoformat(): schedule(d, row["vessel"])
                for d in [-1, *range(1, 7)]
            },
        )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path, default=Path("/tmp/nextferry-drive-on-preview.html")
    )
    parser.add_argument(
        "--database", type=Path, help="Collector SQLite database for a recorded replay"
    )
    parser.add_argument("--at", help="Snapshot time, ISO 8601 with UTC offset")
    args = parser.parse_args()
    if bool(args.database) != bool(args.at):
        parser.error("--database and --at must be supplied together")
    samples = cases()
    if args.database:
        dt = datetime.fromisoformat(args.at)
        if dt.tzinfo is None:
            parser.error("--at requires a UTC offset")
        with sqlite3.connect(
            args.database.resolve().as_uri() + "?mode=ro", uri=True
        ) as db:
            samples = {"Recorded outlook": load_replay(db, int(dt.timestamp()))}
    # Standalone fixture for offline timetable checks. The interactive app replay
    # uses the regular navigation and server routes.
    styles = (ROOT / "static/style.css").read_text()
    chart = (ROOT / "static/space-history.js").read_text()
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True)
    fragment = env.get_template("drive_on.html").render()
    data = json.dumps(samples).replace("<", "\\u003c")
    template = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Timetable replay · Next Ferry</title><style>{styles}</style><script>{chart}</script></head>
<body><header class="app-bar"><div class="app-bar-inner"><h1>When's the Next Ferry?</h1></div></header>
<main><label class="fixture">Replay scenario <select id="replay"></select></label>
<script>window.REPLAYS={data}</script>{fragment}</main></body></html>"""
    script = """const select=document.getElementById('replay');
for(const label of Object.keys(REPLAYS)) select.add(new Option(label,label));
select.onchange=()=>{({live,week}=REPLAYS[select.value]);day=live.day;requestedDay=null;openSailings.clear();route.value='3';
if(live.sailings.length){const s=live.sailings[0];route.value=s.origin;openSailings.add(s.scheduled+'-'+(s.vessel||''))}render()};select.onchange();"""
    args.output.write_text(
        template.replace("</body>", "<script>" + script + "</script></body>")
    )
    print(args.output)


if __name__ == "__main__":
    main()
