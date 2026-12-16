# Does the calendar help predict a reported zero?

Thirty minutes before schedule, the two strongest public signals in this experiment were the fraction of vehicle space still available and how similar sailings had filled. Adding weekend status and time of day to direction and remaining capacity improved the probability forecast in every evaluated winter week. It also improved the pooled June–July result using the same training data.

| Test period | Minutes before schedule | Positive-count forecasts | Resolved | Reached zero | Trend state | Capacity fraction | Capacity + calendar |
|---|---:|---:|---:|---:|---:|---:|---:|
| Jan 5–Mar 13 | 5 | 5,519 | 1,416 | 156 | .03493 | .02477 | .02128 |
| Jan 5–Mar 13 | 15 | 5,634 | 1,444 | 203 | .06470 | .03717 | .03326 |
| Jan 5–Mar 13 | 30 | 5,649 | 1,435 | 232 | .11578 | .05767 | .05108 |
| Jun 19–Jul 3 | 5 | 1,159 | 215 | 54 | .05912 | .04494 | .04330 |
| Jun 19–Jul 3 | 15 | 1,210 | 258 | 98 | .11339 | .06252 | .05953 |
| Jun 19–Jul 3 | 30 | 1,258 | 294 | 135 | .21068 | .10419 | .09038 |

Positive-count forecasts require a single identifiable assignment with a valid nonzero count received within six minutes of cutoff. This excludes unknown, full, and unseen assignments. In winter, 25.7%, 25.6%, and 25.4% of these cases resolved at the three respective leads. In summer, 18.6%, 21.3%, and 23.4% resolved.

The three rightmost columns give mean squared probability error (Brier score) on identical resolved sailings. Lower is better. The trend comparator converts the app’s categorical forecast, including abstentions, to a historical frequency by direction and lead. The app itself did not issue those probabilities. The archive substitutes scheduled departure for the departure estimate.

**How the comparison works.** Fit separate frequency tables for each lead on service dates before Dec 29, 2025, leaving a week between fitting and the first test. The capacity model groups the latest positive count into tenths of the boat’s reported capacity by direction. Calendar adds a three-hour local departure window and weekday/weekend service-day classification. Each finer group borrows the equivalent of 20 observations from its broader group, so a rare hour or sailing cannot dominate. The six comparisons use frozen historical frequencies, with no fitting on winter or summer test outcomes.

**Why rider-facing odds need further validation.** Only 294 of 1,258 summer forecasts at 30 minutes had a usable outcome. A single zero resolves a full outcome, while an open outcome needs continuous positive readings through departure. That asymmetry can bias the scored group. In that sample, 29 forecasts averaging 48.1% risk reached zero 72.4% of the time. Forecasts are for WSF reporting zero at least once between issue and observed departure. A road queue and an individual driver's boarding chance require their own labels. Weekend and time of day have supporting evidence. Season and yesterday's disruptions still need separate tests.

For reproduction, run `uv run python -m scripts.benchmark_demand_history /path/to/seasonal.db` on the index from PR #109. Append `--test-index /path/to/june-july/ferry.db` for the second block. Each output includes sample sizes, reliability by probability band, and weeks in which calendar beat capacity alone.
