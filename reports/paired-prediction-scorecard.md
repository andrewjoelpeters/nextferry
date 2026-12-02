# Compare forecast releases on the same sailings

Use the paired scorecard to measure the 10× goal at 15 minutes before schedule. Supply a reference collector archive and a parallel candidate archive replayed from the same inputs. The reference archive supplies the dated timetable and observed outcomes for both policies. Save the candidate as a separate observational stream and preserve the original issue clock, even when the candidate omits a sailing.

```sh
uv run python -m scripts.prediction_scorecard /path/to/reference.db /path/to/candidate.db \
  --start 2026-12-01 --through 2026-12-07
```

The command pairs the latest complete outlooks at or before cutoff, at most six minutes old. The two issues must match exactly. A slot in the dated reference timetable counts even when both complete outlooks omit it. Slots known only from a forecast are included when they were visible by cutoff. The report shows pairing by day and forecasts issued and resolved by direction. Run while the saved complete outlooks and vessel observations are available. Equal issue timestamps establish a common evaluation cutoff. The experiment still needs to feed the same public observations to both policies.

## What counts as an improvement

- **Departure estimates more than ten minutes late** use the exact same resolved sailings for both policies, with a unique recorded departure and matching vessel. The scorecard also counts each policy's full set of resolved calls, estimates more than ten minutes early, wrong vessels, and cancellations that conflict with an observed departure.
- **False room** counts reported zeros among independently resolved room calls. The policies can call room on different sailings within the common issue set. The report gives both denominators, their overlap, false-full warnings, and issued and resolved fill and room counts. If the reference already saw zero at issue, an otherwise resolved room call counts as a miss.
- **Point target** requires a candidate error rate at most one tenth of the reference. Dropping issued or resolved coverage, missing a paired issue, or having no positive reference rate prevents a point-target result. A zero count with positive support has a nonzero uncertainty bound. An empty comparison returns no rate.

The Wilson intervals describe each rate's sample size. Sailings on the same day and within a disruption can be correlated. These intervals do not establish a confidence interval for the gain. A point-target result is an estimate to verify with independent service days and incident slices before promoting a release.

## Replay check

On June 20, a reconstruction used the same public WSF space receipts for an unguarded wider room rule and a guarded version. It substituted schedule for live ETA. The scorecard found 83 matched issues across 90 observed slots and scored 75 shared departure outcomes.

| 15-minute replay | Room calls issued | Resolved room calls | Later reported zero |
|---|---:|---:|---:|
| Unguarded | 50 | 7 | 2 |
| Guarded | 32 | 5 | 0 |

The scorecard flags lost coverage on the guarded policy and unpaired issues on the day. With zero misses among five resolved guarded calls, the descriptive upper bound is 43%. This comparison exercises the production scoring inputs and guards. Prospective testing needs matched live streams with the actual forecast departure time.
