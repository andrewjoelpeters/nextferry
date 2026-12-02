# Recover a drive-on forecast after one failed space poll

A single lost collector poll can clear the drive-on trend. After the next valid count, the baseline waits until a new segment has three readings spanning five minutes. Test a policy that keeps the surrounding real counts across one simulated missed poll. Every evaluated decision still has a fresh final count. The replay never fills in a count for the missing poll.

Use the minute-cadence WSF samples from the August 8 and 9, 2025 Pacific service days. Select the latest count received no later than five minutes before schedule, at most 90 seconds earlier. Consecutive source readings surrounding each simulated miss must be 45–90 seconds apart and belong to the same sailing, vessel and capacity. A conflicting report, a withheld count or a different deck clears the segment before simulation. Compare the existing trend on all counts, the same trend after resetting at the gap, and the trend after dropping just that one count. Use schedule as the departure estimate, since the archive does not retain the exact NextFerry ETA.

| Poll removed | Eligible sailings | Room with intact history | Room after reset | Room after keeping surrounding counts | Later zero among resolved restored room calls |
| --- | ---: | ---: | ---: | ---: | ---: |
| One poll before issue | 80 | 62 | 0 | 61 | 2 / 20 |
| Two polls before issue | 80 | 62 | 0 | 61 | 2 / 20 |
| Three polls before issue | 79 | 61 | 0 | 60 | 2 / 19 |
| Four polls before issue | 79 | 61 | 0 | 60 | 2 / 19 |
| Five polls before issue | 75 | 58 | 0 | 57 | 2 / 19 |

These are repeated tests on largely the same sailings. In the first row, the recovered forecast matched the intact category on 79 of 80 sailings and the category and fill point on 62. Both observed misses were also room calls in the intact run. On decisions with a fill point in both runs, the largest shift was 17 seconds. No scenario added an unconditional room call that the intact rule withheld. The rows retain unresolved outcomes. In the first row, 50 of 80 outcomes were unresolved. Score an observed zero or a sufficiently continuous positive history using the sole matching recorded departure. A missing count or an observed omission breaks positive coverage. A valid observed zero on the same deck can still establish that zero was reached. Receipts and departures preserve their subsecond clocks. Counts at or after departure are excluded.

In the December 2 public capture, NextFerry withheld a room forecast for the 8:50 a.m. Edmonds departure after an 8:44 issue lost all four directions’ counts. Walla Walla’s first recovered issue at 8:45:04 reported 74 spaces. Reapplying the published rule to the recorded points on both sides of just that gap would have returned room for four issues, 8:45 through 8:48. The last raw count before the recorded 8:52:29 departure was 66 at 8:52:23. This is a conditional replay. The saved board cannot tell whether the gap was an actual collector request failure.

Keep this candidate offline. The archival inputs lack the live departure estimate and WSF display flag. The injected hole assumes the assignment remained stable around the omitted poll. On live data, use the collector's receipt diagnostic to separate full poll failures from a withheld sailing, confirmed cancellation or changed deck. In shadow, require a fresh same-sailing count after one confirmed failed poll and keep resets for other gaps. Compare the restored calls and later zeros on prospectively captured busy sailings before changing the rider forecast.

```sh
uv run python -m scripts.benchmark_space_poll_gap /path/to/seasonal.db \
  --start 2025-08-08 --through 2025-08-09
```

## Score confirmed failures on the live archive

After the collector has saved exact outlook clocks, run the daily scorer on its read-only export. The inputs are the WSF observations already collected for the published board. The scorer makes no extra requests.

```sh
uv run python -m scripts.score_space_poll_recovery /path/to/ferry.db \
  --start 2026-12-02 --through 2026-12-02
```

A saved exact clock with a null WSF receipt identifies a failed poll. A missing clock leaves the issue unverified. The scorer requires one failed issue with successful polls immediately before and after, with generations 45–90 seconds apart and a fresh recovery receipt after the failure. The same unique vessel and capacity must appear across all three issues. The first recovered forecast must show a reset marker and retain the two actual counts around the gap.

Compare the forecast saved on the first recovered issue with keeping the retained counts across that one gap. Use the current issue's predicted departure and keep earlier reset markers. Use the first eligible comparison per scheduled sailing to avoid counting repeated checkpoints as independent evidence. The summary reports saved issues, verified successes, confirmed failures and unverified issues in the stated archive window, including the outlook’s three-hour lookback and follow-up through recorded departure. It also reports isolated failures, eligible rows, and how many recovered room calls led to a later zero, a supported positive outcome, or an unresolved outcome. The paired outcome rules also require a unique recorded departure. A zero-candidate day can mean the feed never failed or that the evidence was too sparse. Report both the failure count and the paired count.
