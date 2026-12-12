# Earlier drive-on fill warnings

The published fill estimate uses up to 30 minutes of reported counts. If counts fall faster during loading, a long stretch of stable readings can delay the warning. The candidate checks the most recent 15 minutes after the published model abstains because the departure is too far away. It requires a fresh, contiguous series, the existing minimum of three readings covering five minutes, a departure estimate 15–21 minutes out, and a projected zero at least two minutes before departure.

The two-minute margin had the most verified fills among the tested margins with at least 90% precision on resolved added warnings in the pre-December 29 training block. The candidate added 125 warnings there. Of those, 55 later reached a reported zero, six showed room through departure, and 64 were unresolved. The benchmark reports the sweep at 0, 2, 3, 5 and 7 minutes on training data and uses the fixed two-minute margin in both evaluation blocks. Unresolved warnings are excluded from precision, so the score does not measure the true precision across all added warnings.

| Evaluation block | Existing warnings | Added warnings | Later reported zero | Observed room through departure | Unresolved added warnings |
| --- | ---: | ---: | ---: | ---: | ---: |
| January–March 2026 | 197 | 35 | 12 | 2 | 21 |
| June–July 2026 | 133 | 19 | 10 | 1 | 8 |

The additional warnings caught 22 later reported zeros across the two test blocks and warned on three verified open sailings. The reconstructable inputs use the schedule as the departure estimate and lack historical display flags. The 29 unresolved added warnings and the small number of resolved differences limit the result. A zero measures WSF's published space estimate, which excludes vehicles still upstream of the tollbooth. [WSF measurement notes](https://wsdot.com/ferries/vesselwatch/terminals.aspx)

```sh
uv run python -m scripts.benchmark_early_fill_warning winter.db summer.db
```

The collector records the candidate beside the exact archived outlook and uses its estimated departure. It retains the short-series evidence and projected time. The 15-minute paired [scorecard](vessel-aware-fill-scorecard.md) rebuilds each warning from the archived points and compares the result against the stored shadow. It reports how many issues evaluated this version and how many added warnings later reached zero, stayed open, or remained unresolved. The candidate remains in shadow while this evidence accumulates.

## Another outcome source to evaluate

WSF's public [Ridership by Sailing dashboard](https://public.tableau.com/views/WSF-Public/RidershipbySailingDashboard) supplies dated fare-redemption counts by scheduled sailing time and actual vessel. The downloaded Edmonds–Kingston crosstab has 92 date groups with separate categories for motorcycles and four vehicle lengths. These records can help test route and time-of-week demand priors. WSF assigns fares to the next sailing by actual departure time and omits counts at terminals where fares are not collected. The export has no time series of spaces and cannot settle when a sailing crossed zero.
