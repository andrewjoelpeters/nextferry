# Measuring position disagreements alongside live forecasts

The collector now prepares the departure challenger from its existing vessel polls. It retains four poll frames in memory. A missing, duplicate, stale, or reassigned observation interrupts the sequence. The evaluator uses the same geometry and turnaround model as the [historical replay](inbound-position-disagreement.md). Restarts need fresh polls before the challenger can issue an estimate. The live collector polls more frequently than the historical archive. Measure the trigger rate separately at the production cadence.

The collector stores the candidate privately in the existing replay database alongside the exact issued outlook. It records completed runs with zero candidates to distinguish periods with no earlier estimate from missing shadow coverage. Completed runs can have no candidate after a restart or when vessel-specific positions are missing or repeated. Capture errors and invalid receipt order leave the shadow issue missing. It omits cancelled or ambiguous assignments, future or stale positions, and estimates earlier than the schedule or generation time. The scoring join checks the fractional generation time, vessel source and receipt order, vessel, route, sailing, and original departure estimate. A same-second replacement removes the prior candidate. The published outlook, departure countdown, and alerts continue to use the same estimate.

Run the same scorecard used for the other position-based candidate, with the new mode selected.

```sh
uv run python -m scripts.score_position_eta_shadow /path/to/ferry.db \
  --start 2026-12-01 --through 2026-12-07 --position-disagreement --check
```

Review the number of eligible sailings with a saved shadow issue, the number whose estimate changed, how many changes have a resolved departure, and whether estimates more than ten minutes late or five minutes early became more frequent. Counts use one exact outlook at the 15-minute decision cutoff per scheduled sailing. The `--check` flag requires a scored outcome on the final requested service day. It allows days with zero changes. The WSDOT departure clock is the initial label. Independently check changed estimates against subsequent vessel movement before drawing a promotion decision, especially in cases where the WSDOT position itself disagrees.

Prediction Health displays the same comparison by completed Pacific service day and direction. Pass the collector export with `--position-disagreement-db`. The error bars compare only sailings where the estimate changed and a departure was recorded.

```sh
uv run python -m scripts.forecast_health /path/to/backtests \
  --through 2026-12-07 --position-disagreement-db /path/to/ferry.db \
  --output /tmp/nextferry-prediction-health.html
```
