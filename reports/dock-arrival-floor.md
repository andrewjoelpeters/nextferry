# Use the preceding crossing when the dock report has no arrival time

The departure estimate for a docked overdue boat can be the current minute. A recent inbound position provides evidence about when unloading and loading could have started. Use the same ferry’s position from the immediately preceding complete fleet poll if it was underway in the opposite direction within the last six minutes and outside the terminal area. Require fresh source clocks, a credible route position and a new dock report inside the terminal area. Bound when the vessel could have crossed into the 500 m terminal area after the inbound fix, assuming a maximum speed of 18 m/s. Add the existing route's fast turnaround allowance and move the estimate later only when that gives a stricter floor. The turnaround allowance is the observed 10th percentile. Individual ferries can turn around faster.

The archived forecast reconstruction uses the current assignment and the vessel's reported ETA, when present. Its baseline matched the staged departure calculation on all 149 changed inputs with an empty delay cache. The prior crossing has a different directional assignment. The archive lacks the published board, original full timetable and its runtime state. This comparison measures the docked vessel's estimated departure and cannot determine next-boat order or rider-visible coverage.

## Results

Use the first archived docked observation per named assignment at or after each threshold. The threshold is minutes past schedule. Use a unique actual timestamp from the archived fleet or public WSF Vessel History. Keep an outcome unresolved when the slot has more than one vessel or clock, or when a vessel’s actual clock is shared by multiple slots. The error table only includes forecasts the candidate changed that have an actual departure after the forecast was issued. Threshold groups can contain the same sailings.

| Archive slice | Scored changes | Mean absolute error, minutes | More than 10 minutes early | More than 5 minutes late |
| --- | ---: | ---: | ---: | ---: |
| Edmonds–Kingston, at or after schedule | 15 | 18.4 → 8.7 | 13 → 4 | 0 → 1 |
| Seattle–Bainbridge, at or after schedule | 102 | 17.6 → 12.5 | 77 → 64 | 0 → 0 |
| Seattle–Bainbridge, at least 30 minutes overdue | 4 | 9.8 → 4.6 | 1 → 1 | 0 → 0 |

At the threshold of zero, the candidate changed 149 of 11,815 first dock observations. Of the 149, 117 had a usable departure after the issue. Across those 117, mean error fell from 17.7 to 12.0 minutes. The full output also reports missing raw frames, unresolved clock evidence, and assignments that had already departed according to the recorded timestamp.

- On January 22, the overdue Bainbridge dock poll for Tacoma’s 12:55 a.m. sailing arrived at 1:33:04. The old estimate of 1:33 moved to 1:38. The recorded departure was 1:39:14.
- On October 21, the Kingston 4:40 p.m. Walla Walla sailing yielded a slower estimate of 5:06 instead of 4:54. The recorded departure was 5:00:43. The inferred floor moved the estimate from 6 minutes 43 seconds early to 5 minutes 17 seconds late.

## Hour-long delays

Of 55 first dock observations after the hour threshold, three had a unique subsequent departure. Each left within ten minutes. Two had a recorded timestamp at or before that dock observation, and 50 had no unique departure. An age-only rule would withhold the countdown from all three confirmed imminent departures. The inferred floor changed two hour-overdue cases, both without a unique later outcome. The result supports collecting the position-based estimate in shadow. It leaves multi-hour holds and service resets open.

On October 18, Tacoma's 9 p.m. Seattle assignment had a dock observation at 9:44:47 p.m. A reconstruction of the dock calculation pointed to 9:44. WSF Vessel History reports departure at 10:28:45. At 10:04:49, while still reported docked, Tacoma appeared under the later 10:40 assignment. Both the arrival time and the assignment matter. The earlier position gate can add a short turnaround allowance and cannot explain or resolve a longer hold.

## Reproduce

```sh
uv run python -m scripts.index_public_archive /path/to/captures /tmp/seasonal.db
uv run python -m scripts.capture_wsf_departure_history 2025-08-08 2026-03-13 \
  Kaleetan Kitsap Puyallup Sealth Spokane Tacoma 'Walla Walla' Wenatchee \
  > /tmp/wsf-history.ndjson
uv run python -m scripts.backtest_dock_arrival_floor /tmp/seasonal.db \
  /path/to/captures --wsf-history /tmp/wsf-history.ndjson > /tmp/dock-floor.json
```

The report includes the before and after forecast, receipt clocks, the inferred arrival floor and the actual clock for each changed input. Match its cases against the fleet's exact `vessels_YYYYMMDD_HHMMSS.jsonl` frames. [WSF vessel location specification](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)
