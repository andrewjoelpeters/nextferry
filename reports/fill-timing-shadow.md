# Collect and score the 15-minute fill-time blend

For an outlook that already predicts a fill time, the shadow moves that estimate halfway toward the time projected from the latest 15 minutes of loading observations. The movement is capped at five minutes. The short trend requires three usable samples spanning five minutes. An increase in reported spaces, a gap, a count break, or an observed omission in an archived outlook truncates the trend. Each contributing point must match the authoritative preceding outlook and its exact raw receipt. Repeated copies of one raw receipt contribute one point. When their counts disagree, the trend stops before the disputed receipt and excludes both copies. A short series without usable depletion keeps the saved time. A truncated archived trend with unknown coverage cannot produce a paired estimate.

The collector saves the candidate, the unchanged estimate and the short fit inside the existing private vessel-aware shadow record. The comparison uses the live departure estimate and the point history used by the saved outlook. It uses the existing archive retention and WSF requests. The rider's forecast is still produced by the existing model.

## Check after a completed Pacific service day

```sh
uv run python -m scripts.score_vessel_fill_shadow /path/to/ferry.db \
  --start 2026-12-02 --through 2026-12-02
uv run python -m scripts.forecast_health /path/to/backtests \
  --through 2026-12-02 --vessel-fill-db /path/to/ferry.db \
  --output /tmp/prediction-health.html
```

The scorecard uses the latest eligible archived outlook at 15 minutes before schedule. The timing score verifies the exact generation against the outlook payload and recalculates the stored candidate from the saved inputs. It reports how many existing fill times have a matching candidate, and how many could be scored. The first zero must have a fresh receipt strictly after cutoff and before a unique recorded departure. The interval starts at the last positive receipt. The evaluator requires continuity through the zero and excludes assignment, receipt, and departure-clock conflicts. It compares follow-up receipts to those used by the short fit. Contradictory underway records can withhold an indexed departure. A zero observed after a gap is counted separately from a usable timing interval.

The paired comparison shows distance outside that interval, estimates later than the first zero, estimates over five minutes late, and late estimates introduced or avoided. These timestamps describe observed WSF terminal reports. Upstream road-queue boarding remains a separate outcome.

A deterministic replay of the real writer and scorer saved a baseline 85 seconds after the first zero. The blend fell inside the observed interval. The fixture also exercises cutoff-second zeros, an unknown cutoff clock, a missing slot, repriced receipts, mismatched same-second archive clocks, and a reused departure clock on another route. The archival experiment previously compared 241 held-out timing cases at this cutoff. [Offline benchmark](https://github.com/andrewjoelpeters/nextferry/pull/215)
