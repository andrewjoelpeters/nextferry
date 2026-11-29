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
