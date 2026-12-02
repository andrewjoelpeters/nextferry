# Can we give a reliable “room likely” answer earlier?

Take the 21-minute window plus a low-risk check into prospective evaluation. At the 15-minute decision cutoff, the latest archived space count often arrived several minutes earlier. Reconstructing the forecast at that receipt put the scheduled departure outside the current rule’s window. The current 15-minute rule almost always left those cases without a room call. Widening the window creates thousands of early calls, but 18 of 168 resolved summer calls later reported zero. Limiting the wider rule to a modeled zero risk of at most 5% reduced that figure to 1 of 126 while still providing substantially more answers.

## Fifteen minutes before schedule

| Holdout | Rule | Room calls / eligible | Resolved room calls | Later reported zero | Known-open cases with no room call |
|---|---|---:|---:|---:|---:|
| Jan 5–Mar 13 | Current | 13 / 5,634 | 4 | 0 | 1,237 |
| | Wider window | 4,967 / 5,634 | 1,247 | 43 | 37 |
| | Wider + at most 5% risk | 4,061 / 5,634 | 1,049 | 2 | 194 |
| Jun 19–Jul 3 | Current | 3 / 1,210 | 0 | — | 160 |
| | Wider window | 984 / 1,210 | 168 | 18 | 10 |
| | Wider + at most 5% risk | 723 / 1,210 | 126 | 1 | 35 |

“At most 5%” is an internal model threshold. These archives do not justify printing probability estimates to riders. Only about one quarter of the eligible winter sailings and one fifth of the eligible summer sailings had a resolved outcome. A later zero is observable immediately. An open outcome requires sufficiently frequent positive readings through departure. Most room calls remain unresolved, and the summer false-room result rests on one resolved miss. The highest summer miss rate without the guard was at Edmonds, where 10 of 47 resolved room calls reached zero. The guard issued room on 33 resolved cases there, with zero observed misses.

## Keep the current five-minute coverage

Five minutes before schedule, the 5% filter would have reduced misses from 25 to 0 in winter and from 5 to 1 in summer. The resolved room-call counts also fell, from 1,238 to 1,084 and from 156 to 137. The number of known-open sailings without a room call rose from 47 to 176 in winter and from 10 to 25 in summer. Keeping five-minute room coverage means leaving that policy in place and testing the earlier call separately.

## Reproduce and validate

The archive selects one positive count per directional scheduled slot, at the last receipt no later than the forecast cutoff and at most six minutes earlier. The trend sees the same counts and the departure estimate is replaced with schedule. The experiment extends the room and timing-sensitivity windows from 15 to 21 minutes, retaining the five-minute delay buffer. It calls room only if the slope rule agrees and the frozen probability estimate is at or below the selected limit. The probability uses direction, remaining capacity, weekday/weekend, time of day, and the earlier sailing’s reported count when known.

For each lead, fit the calendar model on service dates before Dec 29, 2025. Both test blocks use the same fit. The frozen training sets contain 2,890 resolved examples at five minutes and 3,156 at fifteen minutes. The command reports those counts and rejects training without resolved outcomes. The report includes the 2.5%, 5%, 10% and 20% cutoffs and per-direction counts. The 5% choice is exploratory across these holdouts. Freeze it before testing fresh outlooks. A prospective comparison should use the actual saved departure estimate and the original space receipt and score by direction, week and disruption status.

```sh
uv run python -m scripts.benchmark_room_horizon /path/to/seasonal.db \
  --test-start 2026-01-05 \
  --holdout /path/to/june-july.db --holdout-start 2026-06-19
```

Build the seasonal database from local WSF captures using the [public archive index](seasonal-archive-validation.md).
