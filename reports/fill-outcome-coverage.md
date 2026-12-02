# A missing space report leaves room at departure unresolved

A later positive count can confirm room at departure only when the earlier reports support a continuous view of the same sailing and vehicle deck. The daily scorer used to bridge a missing or invalid count when surrounding positives arrived close together. It could also count a zero for a different deck capacity as a miss by the original forecast.

| Recorded sequence after the forecast | Scoring result |
|---|---|
| Positive counts through departure on the same deck | Observed room if every recorded issue supplies a usable count and the timing requirements hold |
| Positive counts resume after a missing, withheld, or invalid report | Unresolved |
| An unambiguous zero arrives on the same deck after a missing report | Reported full, with no confirmed fill-time interval across the gap |
| Reported deck capacity changes, or the vessel or slot becomes ambiguous | Unresolved |

An invalid capacity is a missing report. A different positive capacity can establish a deck change. The daily and paired drive-on scorers apply those rules to saved outlooks. The archive replay also ends its count trend when it encounters an invalid reading. The rider forecast already ends the trend when a live count is missing. The departure clock continues to be scored when the space outcome cannot be resolved.

Daily reports record the version of the fill-outcome rule. The health charts break the drive-on trend when the rule changes, and false-room alerts compare days using the same rule. Departure comparisons can continue across the change.

## Validation

The regression cases cover a complete history, a sailing omitted from an otherwise complete outlook, withheld or invalid evidence, a zero after a gap and a change in deck capacity. Eight of the ten cases failed against the previous version. The seasonal archive added one observed assignment with invalid space evidence to the coverage count. Scored fill outcomes, false-room errors, false-full errors and confirmed fill-time intervals were identical at 5, 15 and 30 minutes across the seasonal archive, June–July legacy archive and June 20–25 reconstructed saved outlooks. The legacy archive does not consistently preserve omitted or withheld count states.

Use the [seasonal archive setup](seasonal-archive-validation.md) and run:

```sh
uv run pytest tests/test_fill_outcome_coverage.py tests/test_forecast_health.py
uv run python -m scripts.backtest_drive_on /path/to/seasonal.db --source archive --lead 5 15 30
```
