# Will this overdue ferry leave in the next five minutes?

Elapsed delay, evidence from the previous crossing, and the age of the latest vessel report improved short-horizon probability estimates in both historical periods. Compared with giving every overdue case on a route the same probabilities, the fitted model reduced five-minute Brier error in all four route-period comparisons. These retrospective estimates are a candidate for live shadow testing.

![Paired comparisons show lower probability error in both routes and both periods.](overdue-departure-odds.svg)

| Route and test period | Paired queries | Distinct sailings | Five-minute Brier, route only | Five-minute Brier, candidate |
| --- | ---: | ---: | ---: | ---: |
| Edmonds–Kingston, Jan–Mar 2026 | 1,537 | 1,256 | 0.169 | 0.143 |
| Seattle–Bainbridge, Jan–Mar 2026 | 2,014 | 1,519 | 0.184 | 0.167 |
| Edmonds–Kingston, Jun–Jul 2026 | 679 | 409 | 0.203 | 0.194 |
| Seattle–Bainbridge, Jun–Jul 2026 | 545 | 342 | 0.204 | 0.196 |

Brier score measures squared probability error, with lower values better. The combined model also improved all four comparisons on the subset of queries with a vessel receipt less than 90 seconds old. Five-minute error fell 11% to 15% on that subset. The three-way score also distinguishes a boat that had already departed from one that would leave later. This matters because a dock report can age between updates. The chance of leaving within five minutes is an absolute probability at the query, including the possibility that the boat had already left.

## How the test works

At each scheduled overrun of 5, 10, 15, 30 and 60 minutes, select the latest observation of the vessel received by then. The observation must still show the vessel in service at the assigned dock and be at most five minutes old. Use cases outside the production ETA turnaround floor from the [overdue dwell benchmark](inbound-dwell.md). That floor was fixed for this comparison and comes from later analyses, so the cohort selection was retrospective. An underway report or a changed assignment takes precedence over an older dock report. Historical observations provide receipt clocks. They lack the source freshness needed to resolve a reported departure at or before the chosen dock receipt, so those clock conflicts stay unresolved. We also withhold labels when two underway vessels claim the same slot or a vessel repeats the same departure clock across slots.

Fit before December 1, 2025. Training departure reports also must arrive before that boundary. Test the same fitted counts in January–March and in a separate June–July archive. Compare route-wide frequencies, then add the scheduled overrun, the previous crossing's age when available, and the vessel receipt age in 90-second bands. The results describe the combined model. The added inputs did not each improve every route and period on their own. Each cell needs 50 labeled queries. Sparse detail falls back to the broader group, with one pseudo-observation for each of the three outcomes. An unsupported overrun produces no odds. The 60-minute checkpoint had 44 test queries and no supported estimate.

The receipt bands were explored on these archives. Queries can reuse the same sailing, and the outcome is a subsequently reported WSF departure. The comparison does not evaluate calibration against the exact published forecast, next-boat identity, or cancellation. Before showing an odds label to riders, verify reliability on new feed receipts and disclose coverage when the input is stale or the service is substantially disrupted.

## Reproduce

```sh
uv run python -m scripts.benchmark_overdue_departure_odds /path/to/seasonal.db /path/to/seasonal.db \
  --train-before 2025-12-01 --test-start 2026-01-05
uv run python -m scripts.benchmark_overdue_departure_odds /path/to/seasonal.db /path/to/june-july.db \
  --train-before 2025-12-01 --test-start 2026-06-19
```

Build the seasonal database using the [archive index](seasonal-archive-validation.md). The output shows missing and conflicting outcomes, scored queries, distinct sailings, and which feature level supplied each estimate.
