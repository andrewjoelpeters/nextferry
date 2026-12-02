# Does the opposite boat explain a late ferry?

Keep the opposite boat's lateness out of the live departure clock. When the other boat was reported docked at the inbound boat's destination, a directional ETA adjustment slightly improved the average estimate of its next departure in that small subset. It also predicted departures more than two minutes too late more often. Missing a ferry is the costly error on that side of the forecast.

| Public-data holdout | Cases with other boat docked at issue | Current departure rule, MAE | Rule with occupancy adjustment, MAE | More than 5 min early | More than 2 min late |
|---|---:|---:|---:|---:|---:|
| Jan 5–Mar 13, 2026 | 48 | ~2.68 min | ~2.44 min | 8 → 6 | 1 → 2 |
| Jun 19–Jul 3, 2026 | 22 | ~8.70 min | ~8.20 min | 10 → 9 | 2 → 3 |

The pooled MAEs weight rounded directional results by the number of cases. Across all matched return departures, including the usual case where the other boat was underway, the corresponding MAEs were about 2.08 to 2.09 minutes in winter (2,576 trips) and 3.89 to 3.87 minutes in summer (533 trips). The simpler challenger that uses only the other boat's lateness produced about 2.09 and 3.90 minutes respectively.

## What the vessel feed can tell us

The winter archive contained 55 scoreable arrivals with the other boat reported at their destination at issue. On 27 of those, that other boat was still reported docked at the same terminal in the arrival poll. The summer archive contained 23 such arrivals, with three co-reported. These reports do not identify slips or show which boats can use them. A universal single-slip rule would treat many of these reports as impossible. Assign a berth constraint only when there is independent evidence about the in-service slip and vessel compatibility. [WSF terminal design manual, slip inventory](https://wsdot.com/publications/manuals/fulltext/M3082/330.pdf#page=21)

The occupancy challenger narrowed the mean distance outside the observed arrival bracket in every route direction in winter. For example, Kingston-to-Edmonds went from 2.94 to 2.12 minutes across 13 occupied arrivals after a direction-only correction. The brackets span about five minutes, so this is distance outside the observed underway-to-dock interval. It does not measure the error against an exact arrival timestamp or identify why the arrival took longer.

## How the comparison works

- Use the first paired vessel poll for each crossing where the incoming boat's WSF ETA is 2–10 minutes away. Require exactly two uniquely reported vessels on the route in opposite directions in that poll. The simple lateness feature is five or more minutes after schedule, using actual departure when underway and the issue clock when still docked. The occupancy feature uses the other boat's reported dock status at the destination.
- Bracket docking by the last consistent underway poll and the first poll showing the vessel docked in the reverse direction. Reject brackets wider than six minutes and conflicting left-dock times. Fit median corrections to the WSF ETA from bracket midpoints before Dec 29, 2025. Require at least 30 examples per group and fall back from each feature to a direction-level correction. Both test periods use the same correction tables.
- For downstream departure scoring, require a return slot assigned to the same boat in the latest public space snapshot by the issue time. Require a uniquely observed actual departure at or after docking was observed. Pass each version of the arrival ETA into NextFerry's same ETA-to-departure rule. The comparisons do not reproduce every live assignment, alert, or ordering decision across boats.
- The 70 resolved occupied-return cases across both archives offer limited evidence for rare disruption. The test does not establish accuracy on a two-hour delay, a suspension, or a slip outage. For those cases, use vetted incident timelines and keep simulated berth capacity hypotheses explicit.

```sh
uv run python -m scripts.benchmark_opposite_arrival /path/to/seasonal.db \
  --holdout /path/to/june-july.db
```

Build the seasonal database using the [public archive index](seasonal-archive-validation.md).
