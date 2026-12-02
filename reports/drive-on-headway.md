# Does the gap since the last ferry help predict drive-on fill?

We tested whether a longer wait since the previous departure makes a positive drive-on count more likely to reach zero. The candidate adds two inputs to the existing vessel-aware probability model. The first is minutes since the previous reported departure in that direction. The second is how late that departure was relative to its own schedule. Both models already see the current capacity fraction, recent count trend, calendar, previous reported space, and vessel status.

The headway uses the closest earlier scheduled sailing with a qualifying departure report in the previous two hours. A trip scheduled earlier can still qualify if it departed recently. Two underway receipts at most seven minutes apart must agree on the vessel, sailing and departure time. Both receipts must strictly precede the space reading used for the forecast. Conflicting clocks, competing vessels, missing underway status, and a possible departure-order reversal can leave the feature unavailable. Subsequent receipts and final departure labels contribute only to evaluation. Repeated reports can corroborate what WSDOT had published by that point. Independent movement would be needed to verify the departure itself.

## Same-sailing comparison at 15 minutes

| Holdout | Eligible | Headway available | Resolved | Baseline Brier | With headway | Issued room calls per model | False room among resolved room calls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| Jan 5–Mar 13, 2026 | 5,634 | 5,167 | 1,429 | .020008 | .019608 | 4,356 | 2 / 1,126 → 4 / 1,133 |
| Jun 19–Jul 3, 2026 | 1,210 | 1,089 | 256 | .046232 | .047837 | 724 | 0 / 133 → 0 / 136 |

Brier score is the mean squared difference between predicted probability and the observed fill outcome. Lower is better. Paired resampling by Pacific service day gave 95% intervals of −.001712 to +.000979 in winter and −.000578 to +.003759 in summer for candidate minus baseline Brier. Both intervals include zero. The training set contains 3,121 resolved sailings on service dates before December 29, 2025. The two models use the same training rows and settings, with a week between the last eligible training date and the winter test. Timing priors also use only the pre-embargo receipts.

At the same room-call count per direction, the headway model added 59 winter room calls and withheld 59. Of the added calls, two reached zero, 11 were observed open, and 46 were unresolved. Of the withheld calls, six were observed open and 53 were unresolved. At a fixed 5% risk cutoff for both models, false-room counts rose from two to three in winter and stayed at zero in summer. Sailings with missing outcomes are still counted among issued room calls. A single later zero can establish the fill outcome. Establishing room requires positive counts through observed departure, which makes the resolved cases an imperfect sample.

For cases with at least 60 minutes since the previous reported departure, Brier improved by .002038 across 65 resolved winter cases and by .022089 across ten resolved summer cases. The day-based intervals include zero in both groups. That subgroup represents reported gaps, including ordinary long headways.

Keep this feature offline. More public outcome evidence on long gaps and disruptions could separate the effect of elapsed wait from calendar and current loading. The archives reconstruct forecasts using scheduled departure and measure WSDOT reporting zero after cutoff. Vehicles outside the tollbooth and individual boarding outcomes require independent labels.

## Reproduce

Use the [seasonal index](seasonal-archive-validation.md) and the June–July collector SQLite archive. The [existing vessel-aware benchmark](https://github.com/andrewjoelpeters/nextferry/pull/162) supplies the case generator and baseline.

```sh
uv run python -m scripts.benchmark_drive_on_headway /path/to/seasonal.db /path/to/june-july/ferry.db
```
