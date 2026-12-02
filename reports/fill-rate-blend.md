# Blend shorter and longer loading trends to time reported zeros

The current forecast projects the rate of space depletion from up to 30 minutes of observations. In an archive replay we blended that fill estimate with a shorter trend when it had at least three same-deck readings over at least five minutes. Both estimates discard data before a count increase, a withheld reading, an observed slot omission, or a sampling gap. The blend can move an existing fill time within the predicted sailing window. It keeps the issued room and fill states, including cases with no fill time.

## Held-out sailings

The error is the distance outside the interval from the last positive count to the first reported zero. An estimate at or before the positive receipt is classed as early. An estimate after the zero receipt is classed as late. Both models are scored on the same bracketed forecasts. Some sailings appear at multiple leads.

| Minutes before schedule | Timed forecasts | Bracketed | Mean error outside bracket, minutes | Late points | Over five minutes late |
| --- | ---: | ---: | ---: | ---: | ---: |
| 5 | 315 | 180 | 0.48 → 0.40 | 16 → 13 | 0 → 0 |
| 15 | 451 | 241 | 2.49 → 2.18 | 34 → 30 | 3 → 1 |
| 30 | 282 | 159 | 4.72 → 4.95 | 36 → 28 | 16 → 10 |

At 15 minutes the blend prevented eight late points and introduced four. Mean error improved in each held-out period. The 30-minute rule reduced late points by moving estimates earlier. Its mean error increased in both December and winter. The 15-minute policy is the clearest candidate for prospective comparison. The 5-minute change is small compared with the archive's typical five-minute observation interval.

| 15-minute cutoff | Bracketed | Mean error outside bracket, minutes | Late points | Paired weighted improvement, 95% bootstrap interval |
| --- | ---: | ---: | ---: | ---: |
| December 2025 | 60 | 2.49 → 2.17 | 5 → 6 | 1.1 to 37.8 sec |
| January–March 2026 | 115 | 3.04 → 2.76 | 21 → 17 | 6.5 to 43.3 sec |
| June–July 2026 | 66 | 1.55 → 1.19 | 8 → 7 | 7.0 to 62.2 sec |

On January 10, the 11:25 a.m. Wenatchee sailing from Seattle went from a predicted fill at 11:23:03 to 11:20:31. WSF reported a positive count at 11:13:38 and first reported zero at 11:18:38. The revised estimate was still late by 1 minute 53 seconds.

On December 19, Puyallup's scheduled 2:30 p.m. Kingston departure went from 2:23:44 to 2:26:20. The first reported zero was 2:24:35. The blend turned an estimate inside the interval into one 1 minute 45 seconds late.

## Method

- Select the candidate by minimizing seconds outside the observed interval on service dates before December 1, 2025, with a twofold cost for seconds late. All training space and departure receipts precede the 3 a.m. Pacific split. The candidate grid includes 10-, 15- and 20-minute fits, a half or full step toward the short projection, two- or five-minute movement caps, an earlier-only mode and the baseline. The training selected half steps capped at five minutes. It selected 20 minutes for the short window at the 5-minute lead, and 15 minutes for the other leads. The 30-minute policy only moves earlier. Freeze each policy for all three test periods.
- Take the latest usable space receipt strictly before each cutoff. Exclude competing vessel assignments even without a usable departure clock, and exclude departure clocks shared by multiple scheduled sailings. The first zero must be strictly after the cutoff and before the recorded departure. A bracket must stay on the same deck, contain no recorded slot omissions and satisfy the existing gap rule. Extra late and early counts are paired comparisons. Bootstrap intervals resample whole service days within each block and describe the change in the weighted loss, with positive values favoring the blend.
- The archived replay uses the schedule as the departure estimate. The historical space index lacks the live display eligibility flag. Missing brackets and transient changes between polls limit the timing labels. These are estimates for WSF's terminal-space report. Boarding from the upstream road queue requires separate evidence.

```sh
uv run python -m scripts.backtest_fill_rate_blend /path/to/seasonal.db /path/to/summer.db
```

Build the seasonal database from the [public capture index](seasonal-archive-validation.md). The summer database uses the same WSF space and fleet fields. The command returns the trained policy, error totals, matched counts and representative gain and loss examples with exact clocks. Before judging live accuracy, compare an exact saved outlook and the candidate at the same cutoff against later public terminal receipts.
