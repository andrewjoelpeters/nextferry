# Does saving every vessel poll improve departure evidence?

Use a collector database with the [one-minute archive](https://github.com/andrewjoelpeters/nextferry/pull/158) and the five-minute position clocks. Run after both have captured the same service days. The command reads the database without writing to it.

```sh
uv run python -m scripts.compare_departure_cadences /path/to/ferry.db \
  --start 2026-12-01 --through 2026-12-07 > /tmp/departure-cadences.json
```

- `cohort` counts distinct indexed vessel, direction and scheduled-slot assignments with a reported departure in the requested Pacific service days. Both sources need an 18-minute observation margin around the recorded time. A competing indexed clock leaves the assignment unresolved, including a clock outside the requested dates. The margin applies to the shared archive extent. Missing evidence within that extent stays in the comparison.
- `brackets` shows how many of the same sailings were bracketed by both sources, by either source alone, or by neither. A window requires a position at the origin dock on the exact assignment and two plausible outbound positions on that assignment. Bad source clocks, explicit conflicts and gaps longer than seven minutes break the sequence. A badly displaced indexed clock can move the search away from the real departure. The [missing departure audit](missing-departure-windows.md) looks for movement without that clock. The positional evidence comes from the same public fleet feed as the indexed clocks.
- `disjoint_brackets` flags cases where the two position windows disagree about when a ferry could have left. Width comparisons use only overlapping windows. `median_paired_reduction` is the median of the difference in seconds on each shared sailing. Positive values mean the denser archive narrowed the window. Source-clock checks are reported separately. A smaller window can still disagree with the indexed `LeftDock` time.
- Receipt counts cover the tracked vessels over the requested range plus the observation margins. For a vessel seen on either tracked route, the report keeps off-route or incomplete observations in the five-minute input so the audit can break the movement sequence at those observations. Missing rows do not establish a cancellation. The output also breaks out results by direction.

## What has been verified

Both tables were loaded with the same seasonal public captures for December 7–13, 2025, plus the surrounding observation margins. This checks that changing the storage format leaves the comparisons aligned. It does not simulate denser polling.

| Result | Sailings |
|---|---:|
| Compared on the same indexed departure | 581 |
| Both sources supplied a position interval | 270 |
| Neither source supplied an interval | 311 |
| Conflicting intervals | 0 |

Both views gave a median window width of 305 seconds. The windows were identical across all 270 paired intervals. A controlled replay also verified a 70-second interval versus 300 seconds on one shared sailing, a second sailing resolved only with denser observations, and a third with insufficient observations in both archives. Live results require a collector export after deployment. This audit provides evidence for scoring departures. The main scorecard continues to use its existing labels.
