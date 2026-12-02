# Which ferry leaves next?

Run the reference and candidate against the same five-minute rider decision times on each Pacific service date.

```sh
uv run python -m scripts.score_next_departure reference.db candidate.db \
  --start 2026-12-01 --through 2026-12-01
```

The comparison uses each archive's latest complete Drive On outlook as of the decision. A pair requires the same issue time, at most six minutes old. The candidate needs only an outlook archive. The reference also needs the WSDOT-derived `sailing_events` table. This measures the first estimated departure within each direction in the archived outlook.

The outcome is the first **recorded** departure after the query and within four hours, including sailings scheduled hours earlier and sailings after midnight. A tied or conflicting earliest record leaves the decision unresolved. Coverage counts distinguish missing pairs, absent or ambiguous outcomes and issued predictions. The output reports wrong sailings, wrong vessels, stale estimated times, forecasts pointing at boats that already left and estimates more than ten minutes early or late. Compare the models' `shared_*` counts on identical resolved decisions. Divide `absolute_error_seconds` by `scored` for mean absolute error in seconds. Daily counts and the count of distinct resolved sailings help show when a long incident dominates the results. Delay bands use the recorded next sailing's delay. The close-departure slice requires two unambiguous recorded departures in the same direction within 15 minutes of each other.

The archive can miss actual departures. A later recorded boat can consequently appear to be next. An empty outcome window is unresolved, including when service may have been suspended. This score supplements the fixed-cutoff accuracy gate. Review event coverage and sample problem periods before drawing conclusions about rider accuracy.

## Checks with public records

An overnight December 1 service-day capture yielded three paired decisions with an outcome, all for Tacoma's 12:55 a.m. Bainbridge departure. All three chose Tacoma, with average absolute departure error of 54 seconds. This is one sailing and an archive compared with itself.

The reconstructed June 20 schedule-clock outlooks yielded 960 paired decisions with outcomes across 79 sailings. The schedule-clock estimates picked the wrong vessel on 255 decisions, including 180 of 327 decisions where the next recorded boat was 30 to under 120 minutes late. This reconstruction used scheduled times as estimates and space receipts to build the outlook. It cannot estimate the production app's error. Neither archive supplied a scored two-hour delay or a scored pair of close departures. The regression fixture covers both conditions with two boats and a simulated three-hour delay.
