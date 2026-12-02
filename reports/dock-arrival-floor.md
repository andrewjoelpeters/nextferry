# Use the preceding crossing when the dock report has no arrival time

The departure estimate for a docked overdue boat can be the current minute. A recent inbound position provides evidence about when unloading and loading could have started. Use the same ferry's immediately preceding reported position if it was underway in the opposite direction within the last six minutes. Require fresh source clocks, a credible route position and a new dock report inside the terminal area. Calculate the earliest plausible arrival at the 500 m terminal area at 18 m/s. Add the existing route's fast turnaround allowance and move the estimate later only when that gives a stricter floor. The turnaround allowance is the observed 10th percentile. Individual ferries can turn around faster.

The archived forecast reconstruction uses the current assignment and the vessel's reported ETA, when present. Its baseline matched the staged departure calculation on all 193 changed inputs with an empty delay cache. The prior crossing has a different directional assignment. The archive lacks the published board, original full timetable and its runtime state. This comparison measures the docked vessel's estimated departure and cannot determine next-boat order or rider-visible coverage.

## Results

Use the first archived docked observation per named assignment at or after each threshold. The threshold is minutes past schedule. Use a unique actual timestamp from the archived fleet or public WSF Vessel History and reject competing clocks. The error table only includes forecasts the candidate changed that have an actual departure after the forecast was issued. Threshold groups can contain the same sailings.

| Archive slice | Scored changes | Mean absolute error, minutes | More than 10 minutes early | More than 5 minutes late |
| --- | ---: | ---: | ---: | ---: |
| Edmonds–Kingston, at or after schedule | 34 | 17.0 → 7.3 | 30 → 8 | 0 → 1 |
| Seattle–Bainbridge, at or after schedule | 148 | 18.2 → 13.1 | 120 → 99 | 0 → 0 |
| Seattle–Bainbridge, at least 30 minutes overdue | 14 | 16.1 → 10.9 | 11 → 9 | 0 → 0 |

At the threshold of zero, the candidate changed 193 of 11,815 first dock observations. Of the 193, 182 had a usable departure after the issue. Across those 182, mean error fell from 18.0 to 12.0 minutes. The full output also reports missing raw frames, unresolved clock evidence, and assignments that had already departed according to the recorded timestamp.

- On August 17, the first overdue Bainbridge dock poll for Walla Walla's 8:10 p.m. sailing arrived at 8:42:44. The preceding inbound position constrained when the boat could reach the terminal. The old estimate of 8:42 moved to 8:48. The boat left at 8:56:32.
- On October 21, the Kingston 4:40 p.m. Walla Walla sailing yielded a slower estimate of 5:06 instead of 4:54. The recorded departure was 5:00:43. The inferred floor moved the estimate from 6 minutes 43 seconds early to 5 minutes 17 seconds late.

## Hour-long delays

Of 55 first dock observations after the hour threshold, four had a unique subsequent departure. Each left within ten minutes. Six had a recorded timestamp at or before that dock observation, and 45 had no unique departure. An age-only rule would withhold the countdown from all four confirmed imminent departures. The inferred floor changed two hour-overdue cases, both without a unique later outcome. The result supports collecting the position-based estimate in shadow. It leaves multi-hour holds and service resets open.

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
