# Keep an implausible arrival time from delaying the next ferry

At 4:29:36 p.m. Pacific on November 4, 2025, WSDOT reported Walla Walla underway from Bainbridge to Seattle. The boat had left at 4:07:58 p.m. and the feed estimated arrival at 10:58 a.m. on November 6. The old turnaround calculation would put the 4:45 p.m. Seattle-to-Bainbridge sailing at 11:08 a.m. on November 6. The guarded calculation puts it at 5:02 p.m. on November 4. WSF recorded departure at 5:02:04 p.m. [WSF vessel-location field definitions](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)

For an underway boat with a known departure, start with the later of its normal arrival time and the current poll time. Disregard a reported ETA that is more than one usual crossing beyond that point. For that case, add six minutes to the same starting point, then apply the existing turnaround model. The usual times are 35 minutes on Seattle–Bainbridge and 25 on Edmonds–Kingston. This keeps the rule continuous even when a crossing runs long. The prediction trace labels the fallback as a crossing estimate and the archived outlook records the rejected WSDOT timestamp. Rider arrival notifications require an accepted WSDOT ETA.

On December 16, 2025, Spokane left Edmonds at 3:57:05 p.m. The 4:20 and 4:25 p.m. polls put arrival at 5:53 and 6:00 p.m. The guard estimates the return departure at 4:43 and 4:47 p.m. across those polls. The next docked observation was at 4:35 p.m. Conflicting departure records prevent scoring that return. Elapsed-time checks also use absolute time so the repeated Pacific hour during the fall clock change preserves event order.

## Replay at 15 minutes before schedule

| Archive period | Issued in both | Shared outcomes | Changed | Over 10 min late, original → guarded | Over 10 min early, original → guarded |
|---|---:|---:|---:|---:|---:|
| Aug–Nov 2025, development | 9,155 | 8,901 | 10 | 87 → 78 | 282 → 282 |
| Dec 2025 | 2,462 | 2,317 | 4 | 26 → 23 | 43 → 43 |
| Jan–Mar 2026 | 5,524 | 5,359 | 3 | 58 → 56 | 94 → 94 |
| Jun–Jul 2026 | 1,117 | 1,097 | 0 | 9 → 9 | 72 → 72 |

Resolve the assignment from the latest vessel and terminal-space poll available before the cutoff, using a six-minute maximum age for vessel telemetry and a ten-minute maximum age for space. Require a unique assignment and consistent departure record. For an inbound estimate, exclude known intervening assignments and departures. Reconstruct the published algorithm using typical route crossings where the original timetable crossing is unavailable. Pass the same observations through the current turnaround code with the new rule. Each shared outcome represents one directional sailing at one cutoff. Unresolved estimates stay in the issued count.

On the development period, six extra minutes was the smallest tested whole-minute allowance that avoided adding an estimate more than ten minutes earlier than the actual departure. The two-minute late counts were 910 → 904 in development, 232 → 230 in December, 526 → 526 in January–March and 122 → 122 in summer. At the 10-minute cutoff, December and January–March combined fell from 62 to 58 estimates more than 10 minutes late across 8,050 shared outcomes. The 171 estimates more than 10 minutes early were the same. These archives included few interventions. Prospective scores on the exact published forecasts and more examples of genuine multi-hour crossings are needed to measure performance in those conditions.

## Reproduce

Run from the guard checkout with the public vessel and terminal-space archives used in the alert replay. Until the alert replay reader is available in the same checkout, fetch its branch and supply its worktree explicitly. [Alert replay report](https://github.com/andrewjoelpeters/nextferry/blob/691930d175620d382d3e3969c723db036311b65f/reports/wsf-delay-notice-backtest.md)

```bash
git fetch origin codex/backtest-wsf-delay-notices
git worktree add --detach /tmp/nextferry-archive-reader 691930d175620d382d3e3969c723db036311b65f
uv run python -m scripts.replay_inbound_eta_guard /path/to/seasonal.db /path/to/summer.db \
  --reader-worktree /tmp/nextferry-archive-reader --lead 15
```

Use `--lead 10` to reproduce the second cutoff.
