# Score the vessel-aware fill challenger on saved issues

Run this on a read-only export after the collector has saved the [vessel-aware shadow](vessel-aware-fill-shadow.md) and its source clocks. Use completed Pacific service days. On this stack, the exact outlook archive keeps seven days while the shadow scores keep 90. Export before the oldest requested cutoff or its six-minute lookback expires. Daily exports preserve the complete decision window. Clocks are stored privately alongside the archived outlooks, with the same replacement and retention behavior. The HTML and JSON sent to riders keep their existing format.

```sh
uv run python -m scripts.score_vessel_fill_shadow /path/to/ferry.db \
  --start 2026-12-01 --through 2026-12-01 --check > /tmp/vessel-fill-scorecard.json
```

## What counts

- For each slot seen in the saved board, its current schedule, or the shadow table, select the most recent saved generation at or before 15 minutes before schedule. It must be within six minutes. A known later fraction in the cutoff second is future. Older archives without the exact clock cannot settle a forecast in that second. The saved generation measures when the collector produced an outlook. Rider delivery time is unknown.
- Pair on direction, scheduled time, vessel, exact issue, model version, generation, raw space receipt, published state, count and capacity. An incompatible copy of the initial receipt disqualifies the pair. A missing row never causes a fallback to an earlier issue. The slot inventory describes the saved archive and can include slots first seen after their decision cutoff.
- Label a later reported zero only with a trusted raw receipt strictly after cutoff and an outlook generated before the uniquely indexed departure. A zero received by cutoff and saved later is tracked separately. Competing vessel assignments prevent a label even when the other vessel has an unresolved departure clock. Repeated receipts cannot refresh positive evidence. A positive label requires an unbroken chain ending within 90 seconds of departure. A missing sample breaks positive evidence. An explicit reassignment or conflicting receipt leaves the outcome unresolved. The exact indexed departure can still be wrong. The [movement audit](https://github.com/andrewjoelpeters/nextferry/pull/159) can cross-check the label source.
- Compare the actual room state with three fixed shadow policies on the same paired issues. Each shadow requires the stored 21-minute trend to permit room and a risk score at or below 5%. This is an exploratory cutoff. Conditional calls stay outside unconditional room counts. Compute probability error only on resolved pairs, using the same labels across models.

## Read the scorecard

Each section reports how many slots were seen, how many saved room calls lacked a pair, how many labels resolved, and the room-call counts and false-room rates for each policy. The disagreement counts separate room calls the vessel model would add or remove and identify their known misses. The total, per-day and per-direction rows make a gain or drop in coverage visible. A zero denominator yields a missing rate. `--check` exits with status 1 if the latest requested day has no resolved pair.

A controlled two-sailing replay produced one room call for the saved policy and one for the vessel model. The saved room call later reached zero. The vessel model assigned its room call to the sailing with confirmed space and made no false-room call. This validates the join and the denominator. An actual promotion decision needs future service days with comparable room coverage, resolved positives, and enough false-room events to measure the change. Check saved room calls outside the paired cohort before drawing a coverage conclusion.

## How much could unresolved outcomes change the result?

`unresolved_outcome_sensitivity` is a stress test using all paired room calls as denominators. It assigns each unresolved sailing a hypothetical zero or room outcome, shared when both policies offered room. Some pairs, such as a departure already made by cutoff, cannot acquire a verified forward outcome. They remain unscored in the ordinary rates. The stress test reports the smallest and largest possible value of the vessel-aware false-room rate minus one tenth of the saved false-room rate. If the minimum is zero or below and the maximum is positive, the hypothetical outcomes can change whether the sample's rates meet the 10× target.

For example, one miss in ten resolved saved calls sets a target of 1%. If the vessel-aware policy made ten room calls, with no known misses and one unresolved sailing the saved policy did not call, its false-room rate could range from 0% to 10%. The margin ranges from −1 to +9 percentage points.

The bounds describe the paired sample and do not measure sampling uncertainty, extrapolate to future service days, or cover saved calls outside the pairing cohort. `paired_rate_only_result` describes the rate margin even if the candidate offered room much less often. A conclusion about improvement needs observed baseline errors, prospective evidence and at least baseline answer coverage. The output keeps the paired coverage comparison and the count of unpaired saved calls visible separately from the margin.

## View in Prediction Health

Pass the same database export to Prediction Health alongside the ordinary daily backtest reports.

```sh
uv run python -m scripts.forecast_health /path/to/backtests \
  --through 2026-12-01 --vessel-fill-db /path/to/ferry.db \
  --output /tmp/forecast-health.html
```

The panel shows how often each policy offers room among paired forecasts and how often those room calls were wrong among outcomes that resolved. Open the daily and direction details to see the underlying counts. The display covers 28 days, with evidence limited to the forecast issues still in the export. With `--check`, a latest day with no pairs or no resolved outcomes triggers a readiness failure. The saved calls without a pair include calls outside shadow eligibility, so use that count to understand coverage.
