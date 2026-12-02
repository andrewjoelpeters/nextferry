# Cross-checking departure records with vessel movement

Public WSF vessel positions support 8,222 of 18,967 recorded departures in the August 2025–March 2026 archive. Seventy records warrant review. Fifty-nine clocks were more than a minute outside the interval implied by the vessel's movement. In 11 cases the vessel was reported at the origin on the same assignment more than two minutes after the departure clock, and the position sequence did not establish an outbound interval. The next-departure scorer can break out decisions that depend on these records.

| Reported direction | Clock inside movement interval | Within 60 s of interval | Farther outside interval | Later at origin | Insufficient position evidence |
|---|---:|---:|---:|---:|---:|
| Bainbridge → Seattle | 1,743 | 285 | 35 | 0 | 2,544 |
| Seattle → Bainbridge | 2,254 | 101 | 11 | 0 | 2,281 |
| Edmonds → Kingston | 2,255 | 58 | 4 | 1 | 2,541 |
| Kingston → Edmonds | 1,970 | 143 | 9 | 10 | 2,722 |

On August 21, Puyallup's 4:00 p.m. Kingston-to-Edmonds assignment had a recorded departure of 4:25:07 p.m. WSF positioned it at Kingston at 4:22:26, near Edmonds at 4:27:27, then back at the Kingston dock at 4:32:30 under the same assignment. The nearly eight-kilometer jump between the last two observations in five minutes is inconsistent with normal service. This case belongs in a telemetry investigation before it is used to promote a next-boat model.

The August 21 schedule-clock reconstruction produced 933 paired decisions across 83 recorded sailings. Both copies chose a different sailing from the recorded outcome on 202 decisions. Fifteen shared decisions used a disputed departure record. Those decisions all depended on Puyallup's one assignment and accounted for five of the disagreements. An additional two shared decisions landed inside a position-supported departure interval. This checks the evidence joins. The reconstruction uses schedule and space receipts and cannot estimate current app accuracy.

## What the audit requires

- Use an explicit WSF position source clock received within three minutes. Drop receipts during the ambiguous repeated hour and collapse repeated observations. Conflicting, out-of-service and off-route reports break the sequence. [WSF Vessel Locations API](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)
- Find a docked observation within 500 meters of the origin, then an underway observation at least 800 meters away on the exact scheduled slot and direction. Require a second underway report for that assignment at least 250 meters farther from the origin and at least 100 meters closer to the destination. Require each step within seven minutes, with point-to-point speed at most 18 meters per second, and both underway observations near the route's straight-line corridor. The last docked and first outbound source clocks bound the movement interval. A later report placing the same assignment at the origin within 18 minutes of the recorded departure makes the evidence conflicting. [WSDOT terminal coordinates](https://wsdot.wa.gov/publications/manuals/fulltext/M3082/AppendixX.pdf)
- Position and departure fields come from the same agency feed. Agreement corroborates a reported clock and can miss bad events shared by both fields. A departure can occur before the first outbound sample. The audit leaves 10,088 records without sufficient evidence. It cannot discover every departure absent from the recorded timeline or resolve the order of all competing boats.

## Reproduce and use

Build the [seasonal public receipt index](seasonal-archive-validation.md), then run:

```sh
uv run python -m scripts.audit_departure_movement /path/to/seasonal.db /path/to/captures \
  --rows /tmp/departure-movement.jsonl
uv run python -m scripts.score_next_departure reference.db candidate.db \
  --start 2025-08-21 --through 2025-08-21 \
  --departure-movement /tmp/departure-movement.jsonl
```

The report keeps the existing recorded order and shared totals. It adds slices for decisions before a supported departure interval, decisions inside that interval, nearby clocks, disputed clocks, and missing position evidence. The sidecar joins on direction, schedule, vessel and the exact recorded departure.

The `late_clock_sensitivity` diagnostic uses shared scored decisions strictly before a supported departure interval. It keeps the recorded next sailing fixed and varies its departure time across the closed interval. Both forecasts and all repeated decisions for a sailing use the same possible clock. The reported bounds are for the candidate rate of estimates more than ten minutes late minus one tenth of the reference rate. A positive lower bound puts the candidate rate above the target throughout this sample. If the lower bound is zero or below and the upper bound is positive, changing the clocks within the windows could change the comparison. Exactly ten minutes late does not count as a miss.

On the August 21 schedule reconstruction, 502 of 933 shared scored decisions were before a supported window, covering 46 sailings. Comparing the schedule forecast with itself as a control put the margin between +7.17 and +8.78 percentage points. Both copies had 49 recorded late estimates on this subset. The bounds quantify clock uncertainty only. They do not assess missing positions, verify which boat left next, or account for variation across future days. The wall-clock decision grid is distinct from the 15-minute scheduled cutoff used for the release target.

For new collector databases, omit the capture directory. This uses the timestamp and receipt columns added by the [position clock collector PR](https://github.com/andrewjoelpeters/nextferry/pull/152).

```sh
uv run python -m scripts.audit_departure_movement /path/to/collector.db \
  --rows /tmp/collected-departure-movement.jsonl
```

Use the resulting sidecar with `--departure-movement` when scoring the same collector archive. The audit considers recorded departures between the earliest and latest usable position clocks across the tracked routes. Reports without either timestamp supply no position evidence. The collector normally keeps vessel history about every five minutes, subject to service polling. It records in-service positions, so a missing row cannot establish why a vessel stopped reporting or whether it left service.
