# Does yesterday’s ferry disruption predict today’s drive-on space?

Keep yesterday’s delay status out of the rider forecast. At 30 minutes before schedule, splitting training cases by yesterday’s disruption improved on the previous-sailing baseline in two test periods. Pooling the ordinary and disrupted cases improved it more in both periods.

| Test period | Eligible forecasts | Resolved | Reported zero | Previous-sailing baseline | Pooled with prior-day records | Split by prior-day delays |
|---|---:|---:|---:|---:|---:|---:|
| Jan 5–Mar 13, 2026 | 5,649 | 1,435 | 232 | .04845 | **.04728** | .04749 |
| Jun 19–Jul 3, 2026 | 1,258 | 294 | 135 | .08559 | **.08304** | .08420 |

Scores are Brier scores on the same resolved sailings. Lower is better. On the subgroup after a disrupted day, the pooled model also scored better than the split model in both periods (.04375 vs .04556 in winter across 112 outcomes, .09265 vs .09441 in summer across 110 outcomes).

## How the test works

- Fit all three comparisons using public WSF space counts and vessel observations from service days before Dec 29, 2025. Winter and summer use the same fitted frequencies. The baseline uses direction, remaining capacity, weekend, time of day, and the preceding sailing’s observed space.
- Label a direction’s previous service day disrupted when at least a quarter of at least eight distinct, unambiguous vessel departures were at least 15 minutes late. Use only public vessel reports received before 3 a.m. Pacific on the forecast’s service day. A forecast uses the baseline if issued before the start of the sailing’s scheduled service day.
- Both challengers start with the baseline, use the same training and testing rows where the prior day can be classified, and shrink each group toward the baseline with a weight of 20. The pooled challenger keeps the observed prior-day cases together. The split challenger fits one group per status. Both use the baseline when the status is unknown. The pooled comparison reuses training outcomes from the baseline and applies another level of shrinkage. Its lower error cannot isolate the effect of having prior-day records.

This tests one definition of disruption using observed departures. Cancellations, poor coverage, route-wide alerts, and queues left on shore need their own signals. Prior-day context was available for all eligible winter forecasts and 1,164 of 1,258 summer forecasts. We could resolve only about a quarter of the forecasts. A single zero resolves a full outcome. An open outcome needs continuous positive readings through an observed departure. The score describes the published deck count among resolved cases. It cannot tell a driver how long the road queue took or whether they boarded.

For a future prior-day feature, test a directional count of carryover vehicles or an alert indicating a backlog that persisted after service ended. Evaluate it against both the previous-sailing baseline and the pooled comparison on fresh public receipts.

## Reproduce

Use the [public archive index](seasonal-archive-validation.md) and the June–July collector database.

```sh
uv run python -m scripts.benchmark_yesterday_delays /path/to/seasonal.db \
  --test-start 2026-01-05 \
  --holdout-archive /path/to/summer.db --holdout-start 2026-06-19
```
