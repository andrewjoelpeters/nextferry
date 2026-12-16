# Cross-checking ferry departures with public VesselWatch History

WSF publishes vessel-by-vessel CSV downloads with a date, direction, scheduled departure and actual departure clock. This provides another record of historical sailings and a way to align terminal camera observations to a departure after the fact. The CSV and app telemetry both come from WSF. An export retrieved later is suitable for checking outcomes; feeding it to an earlier forecast would leak the outcome. [WSF VesselWatch History download](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx)

## Puyallup on Edmonds–Kingston

For Oct 21, 2025 through Feb 5, 2026, two exports contained 2,523 distinct usable slots on the tracked routes. The seasonal telemetry index contained 2,447. We matched vessel, both terminals and local scheduled date/time.

| Result | Assignments |
|---|---:|
| Both sources, same actual departure clock minute | 2,429 |
| Both sources, different minute | 1 |
| Only in the public export | 93 |
| Only in the seasonal event index | 17 |

Five CSV rows had an unknown or untracked direction. Of the 93 export-only assignments, 63 also had a valid archived drive-on space count. Those 63 are candidates for recovering fill outcomes; each still needs observations through the relevant departure interval. Export-only and index-only counts describe data coverage. A missing counterpart cannot establish a cancellation.

The disagreement is material. For the Dec 9 Kingston 8:20 p.m. sailing, the telemetry event says 8:20 and the public export says 8:46. Keep that outcome flagged. For the six Puyallup assignments behind 58 suspect docked polls in the earlier GPS audit, no exact counterpart appeared in these exports. Agreement among commonly observed sailings therefore supplies little evidence about that difficult subset.

## How many extra fill outcomes can we actually score?

We audited the 93 export-only slots. Across the whole group, 63 had a valid archived count at some point. Separately, 41 had one observed underway departure timestamp matching the export clock text; 42 had no usable underway timestamp, six had no match, and four matched multiple timestamps. The 41 are a subset of the 93 selected by vessel evidence, independently of count coverage.

For each of those 41 we replayed the space trend using only information available at the forecast cutoff. To score it, we required the same later outcome under **every** observed departure timestamp for the assignment, including the competing timestamps that disagreed with the CSV. Forecast inputs used scheduled departure. A switch of vessel or capacity, conflicting reports, or a missing count inside the observation window stops the audit from assigning a label.

| Minutes before schedule | Timely positive missing | Insufficient later coverage under every candidate | Outcome or ability to score depends on departure | Resolved |
|---|---:|---:|---:|---:|
| 5 | 3 | 30 | 8 | 0 |
| 15 | 3 | 30 | 8 | 0 |
| 30 | 1 | 30 | 7 | 3 |

All three resolved 30-minute cases had a trend call and later reported zero before every candidate departure. This is a sensitivity check on WSF records; these three cases do not establish the true departure time or an individual vehicle’s boarding outcome. They remain separate from the primary accuracy score.

Reproduce this table with the same arguments as the clock comparison below, using `uv run python -m scripts.audit_export_only_space`.

## Kingston camera pilot

On Nov 29, 2026, the public export reports that Spokane’s scheduled 12:45 p.m. Kingston departure left at 12:47. Pilot camera polls received around 12:40 and 1:10 bracket that departure. In both sets, the tollbooth approach shown was largely clear while multiple terminal holding lanes contained vehicles. The Lindvog frame changed and Barber displayed the outage card both times. The second terminal image itself was stamped 1:09 despite receipt at 1:10.

These views demonstrate why a clear downtown approach is insufficient evidence of drive-on space. The 30-minute gap allows the lot to empty and refill. Classify queue persistence for this case as unknown. Score it only after obtaining sufficiently frequent views through the departure and a labeled, visible queue boundary. [WSF public terminal camera directory](https://wsdot.wa.gov/travel/washington-state-ferries/ferries-terminals)

## Reproduction

Export Puyallup for Oct 21–Jan 17 and Jan 18–Feb 5 using the public history page. On the PR #109 seasonal database run `uv run python -m scripts.compare_departure_history /path/to/seasonal.db first.csv second.csv --vessel Puyallup --start 2025-10-21 --end 2026-02-05`. Conflicting clock values are reported separately even when only one source contains the slot. Overlapping files are deduplicated by assignment and actual clock. The comparator reports minute-of-day agreement, not exact elapsed time. Every CSV actual clock lacks a departure date and UTC offset; the output also counts clocks that would be ambiguous or nonexistent on the scheduled date. No actual timestamp is inferred. Scheduled times ambiguous at a clock change are excluded. The command opens the database read-only.

## What does an actual route suspension look like in the export?

We retrieved the public CSV for each of the 21 vessels listed by VesselWatch for September 28 through October 12, 2026. We counted rows with both Edmonds–Kingston endpoints and an actual departure clock other than blank or 00:00. On the surrounding Mondays, September 28 and October 12, each direction had 20 and 23 qualifying rows respectively. On Monday, October 5, neither direction had a qualifying row. Yet Spokane's file had four origin-only records that morning:

| Origin | Scheduled | Recorded departure |
|---|---:|---:|
| Kingston | 04:45 | 04:52 |
| Edmonds | 05:35 | 05:36 |
| Kingston | 06:25 | 06:37 |
| Edmonds | 07:10 | 07:33 |

All four destination fields were blank. Mark these as evidence of activity with an unresolved destination. A strict join would discard them. WSF separately confirmed the route was out of service that day in a contemporaneous interview. The export cannot establish when suspension began, when service resumed, or whether an individual scheduled trip eventually ran. The dated schedule API returned HTTP 400 for the retrospective lookup. [WSF VesselWatch export](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx) · [October 5 reporting with WSF's account](https://www.kuow.org/governing/2026-10-05/ferry-service-snarled-across-puget-sound-region-amid-worker-sick-out)

Use this case to test two distinct forecast failures. When a suspension bulletin is available at decision time, score whether the app still promises a departure or drive-on space during that suspension. When the only signal is a prolonged telemetry gap, score whether the app communicates that the next departure is unknown. This archive has no time-stamped decision-time bulletin or forecast snapshots for the incident, so these are acceptance criteria for replay, and the October 5 records supply outcome context only.

## Comparing camera frames around a known departure

With a Kingston camera archive and a departure verified from dated, offset-aware vessel telemetry, run `uv run python -m scripts.review_queue_frames cameras.db 2026-11-29T13:33:00-08:00 > kingston-review.html`. Open the self-contained file locally. This example uses the telemetry-confirmed departure below. An undated CSV clock alone is insufficient. The sheet groups WSDOT images by camera, shows local receipt times, preserves missing polls and marks exact image repeats. The displayed window spans the five minutes before the departure minute, that minute itself, and the following five minutes. Use the clock printed on each image to decide whether the scene falls before or after departure. An image stamped in the departure minute has uncertain event order.

Label each fixed view for visible occupancy, the portion of the road or lot it covers, and uncertainty. Even when vehicles are visible on both sides of a departure, distinguishing carryover from new arrivals requires further evidence.

### A Kingston sailing with zero reported drive-up spaces on November 29, 2026

Walla Walla’s 1:30 p.m. scheduled trip to Edmonds showed zero of 186 drive-up spaces at 1:26:42 p.m. PST. The vessel feed later reported departure at **1:33:08**; its 1:33:57 position update showed it underway at 5.3 knots. At 1:34:08, the space feed still listed the departed trip. At 1:35:09 it listed Spokane’s 2:30 trip first, with 142 of 186 spaces. A forecast that selects the next boat purely from the first space row would have pointed to the wrong boat in the 1:34 poll. [WSF vessel locations](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html) · [WSF terminal feeds](https://www.wsdot.wa.gov/ferries/api/terminals/documentation/rest.html)

| Camera | Before departure | After departure |
|---|---|---|
| Terminal | The 1:28 frame showed multiple occupied rows. | The 1:34 frame also showed multiple occupied rows. |
| Lindvog | The 1:28 frame showed separated vehicles and substantial visible gaps. | The 1:34 frame showed gaps along the visible stretch. |
| Tollbooths | The 1:27 frame showed vehicles near the foreground. | The image received at 1:35 was stamped 1:33, so its order relative to departure was unresolved at that poll. A later frame stamped 1:35 showed a vehicle in the foreground and a largely open visible approach. |
| Barber | WSDOT returned its outage image. | The camera still returned the outage image. |

The visible terminal lanes were occupied on both sides of departure. Vehicle identity, the full upstream queue, and how many cars missed this boat remain unknown. WSDOT explains that vehicles waiting to pass a tollbooth are excluded from its published space count. The terminal and upstream views can therefore supply separate observations even when both are fresh. [WSF Kingston terminal and cameras](https://www.wsdot.com/ferries/vesselwatch/TerminalDetail.aspx?terminalid=12)

### What NextFerry actually shows during the disagreement

We replayed three vessel and terminal-space polls through the collector that builds the rider board and drive-on outlook. We supplied a public route 6 timetable retrieved later the same afternoon. These are reconstructions of the candidate code using local history, without a copy of what production served to riders.

| Poll (PST) | First Kingston row in WSF space feed | First upcoming Kingston sailing in NextFerry’s outlook |
|---|---|---|
| 1:32:55 | Walla Walla, zero spaces | Walla Walla, scheduled 1:30, zero spaces |
| 1:34:08 | Walla Walla, zero spaces | Spokane, scheduled 2:30, 158 spaces |
| 1:35:09 | Spokane, 142 spaces | Spokane, scheduled 2:30, 142 spaces |

At 1:34 the rider board retained Walla Walla as departed at 1:33 and showed Spokane next. The drive-on outlook excluded the departed sailing. This case exercises the existing vessel-to-schedule matching during a stale space update. Run `uv run pytest tests/test_collector.py -k departed_kingston` for the regression using the [trimmed 1:34 snapshot](../tests/fixtures/kingston-2026-11-29.json). The retained vessel and space fields come from the captured polls.

In the seasonal index, a space row still existed at least one minute after the recorded departure on **892 of 4,811 Kingston assignments** and **943 of 4,815 Edmonds assignments** with both a unique recorded departure and a valid space reading. At five minutes, the respective counts were five and eight. The denominator includes assignments without a poll near departure. This measures observed feed overlap. It does not estimate how often a rider saw an incorrect sailing, or establish that the stale row was first in the original feed.

Reproduce on the index generated by `scripts.index_public_archive`:

```sql
WITH events AS (
  SELECT departing_terminal_id AS origin, arriving_terminal_id AS destination,
         scheduled_departure AS scheduled, vessel_name AS vessel,
         MIN(actual_departure) AS actual
  FROM sailing_events WHERE departing_terminal_id IN (8, 12)
  GROUP BY 1, 2, 3, 4 HAVING COUNT(DISTINCT actual_departure) = 1
), matched AS (
  SELECT origin, destination, scheduled, vessel,
         MAX(unixepoch(s.collected_at) - unixepoch(actual)) AS seconds_after
  FROM events JOIN sailing_space_snapshots s
    ON (s.departing_terminal_id, s.arriving_terminal_id, s.departure_time, s.vessel_name)
     = (origin, destination, scheduled, vessel)
  WHERE s.max_space_count > 0 AND s.drive_up_space_count BETWEEN 0 AND s.max_space_count
  GROUP BY 1, 2, 3, 4
)
SELECT origin, COUNT(*), SUM(seconds_after >= 60), SUM(seconds_after >= 300)
FROM matched GROUP BY origin;
```

## Compare two replayed forecasts for the next boat

Run the [clocked replay](https://github.com/andrewjoelpeters/nextferry/pull/217) through the deployed and candidate checkouts using the same original WSF capture. Then compare their outlooks with the raw timetable and vessel receipts.

```sh
uv run python -m scripts.score_public_next_departure /tmp/reference.ndjson \
  --candidate /tmp/candidate.ndjson --wsf-inputs /tmp/ferry-inputs.ndjson \
  > /tmp/paired-next-ferry.json
```

The scorer uses the last fresh outlook actually available at each five-minute query in each direction. Both revisions get one observed next-sailing label. The dated timetable and vessel observations determine that label. An overdue at-dock vessel can still be a competitor even if it first appears after the query and both outlooks omit it. A possible earlier sailing, conflicting departure clock or fleet coverage gap can leave the query unresolved. A model's own cancellation forecast cannot remove a competitor. Optional `--wsf-history` supplies independently captured WSF departure records for cross-checking. Continuous fleet coverage is still needed for the next-sailing decision.

Replay both revisions from the exact same capture. The scorer verifies aligned receipt clocks, outlook generations and matching terminal-space responses. Check the usable outlook-read count for each revision, then compare issued answers and paired sailing and timing errors. A revision can answer fewer resolved queries, which the score exposes alongside the paired metrics. Multiple five-minute queries can refer to the same boat, so the distinct sailing count describes the amount of independent evidence more directly.

In the December 2 morning capture, the deployed revision (`9228798`) and the staged revision (`c411a1b`) both issued 16 answers. Five queries across two sailings had shared outcomes. Both picked the right boat on all five, with a mean absolute time error of 118 seconds. The other 11 queries had no observed subsequent departure in the window. For the 10:25 a.m. query from Bainbridge, both projected Tacoma at 10:25 a.m. WSF reported that it left at 10:26:02 a.m. This is a short paired replay of ordinary service, with no measured change in next-ferry accuracy.
