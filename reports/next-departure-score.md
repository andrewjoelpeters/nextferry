# Which ferry leaves next?

Run the reference and candidate against the same five-minute rider decision times on each Pacific service date.

```sh
uv run python -m scripts.score_next_departure reference.db candidate.db \
  --start 2026-12-01 --through 2026-12-01
```

The comparison uses each archive's latest complete Drive On outlook as of the decision. A pair requires the same issue time, at most six minutes old. The candidate needs only an outlook archive. The reference also needs the WSDOT-derived `sailing_events` table. This measures the first estimated departure within each direction in the archived outlook.

The outcome is the first **recorded** departure after the query and within four hours, including sailings scheduled hours earlier and sailings after midnight. A tied or conflicting earliest record leaves the decision unresolved. Legacy offset-free records use Pacific local time, with ambiguous clock changes left unresolved. Coverage counts distinguish missing pairs, absent or ambiguous outcomes, and issued predictions. When the forecast has tied first estimates or conflicting assignments, it counts as an ambiguous order separately from an absent forecast. The output reports wrong sailings, wrong vessels, stale estimated times, forecasts pointing at boats that already left and estimates more than ten minutes early or late. Compare the models' `shared_*` counts on identical resolved decisions. Divide `absolute_error_seconds` by `scored` for mean absolute error in seconds. Daily counts and the count of distinct resolved sailings help show when a long incident dominates the results. Delay bands use the recorded next sailing's delay. The close-departure slice requires two unambiguous recorded departures in the same direction within 15 minutes of each other.

The archive can miss actual departures. A later recorded boat can consequently appear to be next. An empty outcome window is unresolved, including when service may have been suspended. This score supplements the fixed-cutoff accuracy gate. Review event coverage and sample problem periods before drawing conclusions about rider accuracy.

## Checks with public records

An overnight December 1 service-day capture yielded three paired decisions with an outcome, all for Tacoma's 12:55 a.m. Bainbridge-to-Seattle trip. All three chose Tacoma, with average absolute departure error of 54 seconds. This is one sailing and an archive compared with itself.

The reconstructed June 20 schedule-clock outlooks yielded 960 paired decisions with outcomes across 79 sailings. The schedule-clock estimates picked the wrong vessel on 255 decisions, including 180 of 327 decisions where the next recorded boat was 30 to under 120 minutes late. This reconstruction used scheduled times as estimates and space receipts to build the outlook. It cannot estimate the production app's error. Neither archive supplied a scored two-hour delay or a scored pair of close departures. The regression fixture covers both conditions with two boats and a simulated three-hour delay.

June 22 provides a real example of a reversed order. WSDOT recorded Walla Walla's scheduled 6:25 a.m. Kingston departure at 6:28:37 and Spokane's scheduled 5:30 departure at 6:31:03. In the 6:24:22 vessel poll both boats were reported at dock with no ETA and their original departure assignments. The current predictor applied to those two assignments ranked Spokane first at 6:24 and Walla Walla second at 6:25. The terminal-space report received two seconds later showed Walla Walla's remaining count falling from 87 to 64. It had a Spokane space row for 7 a.m. with 186 spaces. An exact assignment with observed loading may help order two docked boats, but this incident alone cannot establish how often that rule would be right. The historical telemetry gives no berth assignment or loading-complete signal.

## Prospective loading-order comparison

The collector adds the WSDOT vessel report time to outlook rows with an exact docked assignment and a source report at most three minutes old. It also records when the terminal-space response arrived. The shadow requires a forecast issue within 90 seconds of the decision, the two leading estimates within five minutes, two distinct vessels reported docked, exact unambiguous slots, at least one overdue slot, and neither schedule more than 20 minutes ahead. It ranks the second boat first only when two contiguous, exactly matched archived counts show decreasing spaces and the first boat lacks the same evidence. The last count must have arrived within 90 seconds of the decision and the two receipts can be at most seven minutes apart. It keeps the selected boat's original ETA. The current rider order and time remain in place.

```sh
uv run python -m scripts.score_next_departure data/ferry.db data/ferry.db \
  --start 2026-12-02 --through 2026-12-02 --loading-order-shadow
```

Read `loading_order_eligible` for opportunities and `loading_order_changed` for actual reorders. Compare the two models' `shared_*` counters and the distinct resolved sailings. Check sustained benefit across independent service days and review wrong-boat calls alongside stale-departure and early/late errors. Older outlooks lack the source timestamp so they contribute no prospective loading-order opportunities.

The June 22 vessel and space polls establish the motivating case. Its historical dock snapshots did not retain vessel source clocks alongside exact outlooks, so it does not populate these prospective counters.

## Review the paired results in Prediction health

```sh
uv run python -m scripts.score_next_departure reference.db candidate.db \
  --start 2026-12-01 --through 2026-12-02 > paired-departures.json
uv run python -m scripts.forecast_health data/backtests --through 2026-12-02 \
  --next-departure paired-departures.json --output /tmp/forecast-health.html
```

The two charts compare wrong next sailings and estimates more than ten minutes late. Every plotted rate uses exactly the same resolved decisions for both models. The report counts scored days within the 28-day window. The charts start at the first supplied daily report and leave gaps where shared scores are missing. The daily table includes all 28 days and distinguishes missing reports from reports with zero shared scores. An explicitly requested comparison with no shared outcome on the latest service day adds a warning and triggers `--check`.

The scorer retains up to six examples per service day, with one example per recorded sailing. It prioritizes candidate-only misses, then cases with more error flags. The developer view shows examples from the latest scored day with the exact issue, query and departure clocks. Use those clocks with the saved outlook to investigate. These examples are selected for diagnosis.
