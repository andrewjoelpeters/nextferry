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

## Does the previous sailing help?

I tested whether a recent count for the preceding observed scheduled slot in the same direction helps forecast zero on the next sailing. The preceding slot must be scheduled within 90 minutes before cutoff. Select the closest preceding slot that had been observed by issue time. Its latest receipt by issue time must be at most 45 minutes old and unambiguous. Issue time is the space poll used for the target sailing. It can fall up to six minutes before the nominal cutoff. A zero or positive count adds one step to the same smoothed capacity-and-calendar model. With unavailable evidence the model uses the calendar forecast. The experiment reuses the earlier training and evaluation blocks, which have already been inspected during development.

| Archive | Lead | Resolved | Calendar Brier score | With previous sailing |
|---|---:|---:|---:|---:|
| Winter | 5 min | 1,416 | .02128 | .02086 |
| Winter | 15 min | 1,444 | .03326 | .03209 |
| Winter | 30 min | 1,435 | .05108 | .04845 |
| Summer | 5 min | 215 | .04330 | .04303 |
| Summer | 15 min | 258 | .05953 | .05954 |
| Summer | 30 min | 294 | .09038 | .08559 |

At 30 minutes, mean squared probability error improved by about 5% in each archive. Calibration still shifted between seasons. In summer, the 30 predictions between 40% and 60% averaged 52.3%, and 66.7% of the resolved outcomes reported zero.

At five minutes, I also tested flagging a categorical “room likely” when either probability model assigned at least 20% risk of zero. In winter the calendar model flagged 190 of 4,880 calls, of which 48 resolved and 19 later reported zero. The previous-sailing model flagged 185 calls, of which 45 resolved and 19 reported zero. In summer both models flagged four later zeros among seven resolved warnings. These are counts on the same retrospective samples. Equal counts can include different sailings, and the unresolved warnings limit the comparison. The rule has little coverage at 15 or 30 minutes because the trend rarely issues “room likely” that early on this archive.

This supports testing the preceding count as a forecast input. A previous sailing's reported zero can reflect deck allocation and demand. It leaves the size of any road queue unknown. Keep the warning comparison offline until new, prospectively scored cases establish that it helps drivers.

## Collect comparable forecasts on new trips

The collector saves a pair of probabilities for outlooks generated 30–36 minutes before schedule that include a positive space report. The generation clock follows the space and schedule requests. It can be later than the underlying space receipt if schedule fetching is slow. Both models see the same capacity bin and calendar features. The second model also sees the latest known count on a recent earlier slot of the same direction when available. It uses only observations recorded by the outlook issue time. With no valid previous count the two probabilities are equal. Neither probability is used on the rider board.

The frozen 30-minute model uses the same pre-embargo training rows as the benchmark. Regenerate `backend/fill_risk_counts.json` by adding `--write-model backend/fill_risk_counts.json` to the winter benchmark command. The collector derives the preceding count from its persisted outlook rows. The offline experiment derives this input from the raw public space archive, so availability can differ between the two. Keep track of this difference when evaluating fresh paired forecasts.

The collector writes the `fill_risk_shadow` rows separately from published outlook history. The table keys both probabilities to the same assignment, forecast generation time and model version. A prospective accuracy evaluation needs a single paired issue per sailing and later observed zero or continuously observed space.

A January 10 Kingston smoke replay used raw public space observations as logger inputs. It wrote 25 pairs, including an 11:23 a.m. observation that moved from 43.4% to 52.0% risk when the preceding count was included. This exercises recording on public data. The smoke test did not score the outcome.

## Score the paired shadow forecasts

Run `uv run python -m scripts.score_fill_risk_shadow /path/to/ferry.db --day 2026-12-01` using a collector export. Score while the complete outlooks are still retained. The report chooses the latest saved outlook no later than 30 minutes before schedule and at most six minutes old. It uses one matched probability pair per scheduled direction and departure. A newer outlook can withhold a count or omit an assignment. Those cases do not fall back to an older probability pair.

Both probabilities are scored on the same observed departures. A stable assignment reaching a reported zero supplies a positive outcome. An open outcome requires continuous positive evidence through departure. An outcome stays unresolved if the boat already left by cutoff, departure labels conflict, the boat or its capacity changes, or the necessary readings are missing. A space count without deck capacity cannot resolve the outcome. The result lists coverage and squared probability error by direction.

A June 20 replay reconstructed outlooks from raw public observations. It matched 85 pairs and resolved 29 outcomes, of which 24 reported zero. This exercises the join on real measurements. The archival replay is selective and supplies no prospective production performance evidence.
