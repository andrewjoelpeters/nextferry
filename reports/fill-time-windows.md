# How much uncertainty is there in the fill time?

Keep the tested fill windows out of the rider forecast. At the 15-minute cutoff, even the symmetric window trained to cover 80% of complete observation intervals covered 78% in winter and was typically 19 minutes wide there. The adaptive window intersected nearly every observed fill interval, but usually still spanned 16–17 minutes. Three methods at the 30-minute cutoff produced typical windows around half an hour. These windows can inform a later design for uncertainty on the chart. The data do not support publishing them with an 80% label.

![Three fill-window methods compared on full interval coverage and median width. The symmetric window has 82%, 78% and 88% coverage across the three validation periods, with widths of 19, 19 and 16 minutes.](fill-time-windows.svg)

## Fifteen minutes before scheduled departure

| Historical replay | Fill times issued | Observed intervals | Point too early / late | Symmetric coverage | Asymmetric coverage | Adaptive coverage |
|---|---:|---:|---:|---:|---:|---:|
| Dec 2025 | 112 | 60 | 25 / 5 | 82% | 83% | 73% |
| Jan–Mar 2026 | 207 | 116 | 47 / 21 | 78% | 71% | 71% |
| Jun–Jul 2026 | 133 | 66 | 16 / 8 | 88% | 85% | 76% |

Coverage in the table means the window contains the full interval from the last positive count through the first reported zero. Across the 242 observed intervals, the point was earlier than or at the last positive count in 88 cases and later than the first zero in 34. The adaptive window was entirely early on zero cases and entirely late on two. It captured all of the observation interval in 176 cases and intersected it in 240. True fill-time coverage is somewhere between those two counts, conditional on these observed intervals. It is unknown for the 210 issued times without a confirmed interval. Those include open sailings and records without enough information to resolve the fill time.

On January 3, Spokane's 4:00 p.m. Kingston-to-Edmonds sailing had an issue at 3:42:17. The existing forecast projected 3:44:40. WSF still reported a positive count at 3:52:18 and first reported zero at 3:57:18. The adaptive band ran from 3:42:17 to 4:00:15. It covered the evidence and spanned almost 18 minutes.

## Test design

- Use the current scorer's contiguous same-deck bracket and shared forecast issue at each lead. The three methods preserve the same boarding calls and compare the same issued times. Different leads can reuse the same voyage.
- Fit each lead independently on August–November 2025 outcomes whose first zero was received before December. This gave 366, 542 and 400 bracketed examples at 5, 15 and 30 minutes. Use a symmetric radius from the 80th percentile of the farthest bracket endpoint, or use signed 10th and 90th percentiles of the two endpoints. The adaptive policy uses those signed quantiles grouped by projected time remaining under 5, 5–10, or at least 10 minutes, with a pooled fallback below 40 training samples. The lower bound starts no earlier than the issue.
- Score later service dates using frozen offsets. The archive substitutes schedule for the live departure estimate and lacks historical WSF display flags. Archived space estimates account for vehicles processed through the tollbooth. The earlier road queue and individual boarding outcomes are outside the measurement. [WSF terminal methodology](https://wsdot.com/Ferries/VesselWatch/Terminals.aspx)
- At the 5-minute cutoff, the adaptive windows typically spanned about 10 minutes. They covered 37 of 47 December brackets, 75 of 99 winter brackets and 31 of 35 summer brackets. At 30 minutes, the 30–33 minute typical widths make these three windows a weak basis for a rider countdown. Keep point timing, its observed errors, and confirmation coverage visible in developer metrics while more exact outlooks accrue.

## Reproduce

Use the public receipt archives described in the [seasonal archive report](seasonal-archive-validation.md).

```sh
uv run python -m scripts.backtest_fill_windows /path/to/seasonal.db /path/to/summer.db
```

To score the same frozen offsets on exact outlooks, add `--published /path/to/collector.db --published-from YYYY-MM-DD`. This uses the latest saved outlook issue at or before each cutoff. A June 20–25 reconstructed outlook archive exercised this path and yielded 38 brackets from 60 issued fill times at the 15-minute cutoff. That is a pipeline check using schedule in place of live estimates. Prospective performance on actual collector issues remains open.
