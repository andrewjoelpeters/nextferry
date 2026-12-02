# Compare forecast releases on the same sailings

Use the paired scorecard to measure the 10× goal at 15 minutes before schedule. Supply a reference collector archive and a parallel candidate archive replayed from the same inputs. The reference archive supplies the dated timetable and observed outcomes for both policies. Save the candidate as a separate observational stream and preserve the original issue clock, even when the candidate omits a sailing.

```sh
uv run python -m scripts.prediction_scorecard /path/to/reference.db /path/to/candidate.db \
  --start 2026-12-01 --through 2026-12-07
```

The command pairs the latest complete outlooks at or before cutoff, at most six minutes old. The two issues must match exactly. A slot in the dated reference timetable counts even when both complete outlooks omit it. Slots known only from a forecast are included when they were visible by cutoff. The report shows pairing, fresh dated snapshot minutes, and the minutes for which each direction appeared in the dated timetable. An empty dated timetable supplies snapshot evidence with zero covered directions. An absent direction can reflect either a service gap or incomplete data. A full-window point target requires directional evidence throughout the evaluated window. Run while the saved complete outlooks and vessel observations are available. Equal issue timestamps establish a common evaluation cutoff. The experiment still needs to feed the same public observations to both policies.

## What counts as an improvement

- **Departure estimates more than ten minutes late** use the exact same resolved sailings for both policies, with a unique recorded departure and matching vessel. The scorecard also counts each policy's full set of resolved calls, estimates more than ten minutes early, wrong vessels, and cancellations that conflict with an observed departure. If a boat already left by cutoff, the scorecard counts its listing separately and excludes the case from forward ETA accuracy.
- **False room** counts reported zeros among independently resolved room calls. The policies can call room on different sailings within the common issue set. The report gives both denominators, their overlap, false-full warnings, and issued and resolved fill and room counts. If the reference already saw zero at issue, an otherwise resolved room call counts as a miss. A later direct zero can resolve a candidate-only room call even when the reference omitted the sailing at issue. When the opening count was unavailable, a later positive count alone leaves the outcome unresolved.
- **Point target** requires a candidate error rate at most one tenth of the reference. Incomplete dated timetable coverage, dropped issued or resolved coverage, missing a paired issue, or having no positive reference rate prevents a point-target result. A zero count with positive support has a nonzero uncertainty bound. An empty comparison returns no rate.

The Wilson intervals describe each rate's sample size. Sailings on the same day and within a disruption can be correlated. These intervals do not establish a confidence interval for the gain. A point-target result is an estimate to verify with independent service days and incident slices before promoting a release.

## Sensitivity to the recorded departure clock

Pass `--departure-movement /path/to/movement.jsonl` using the [audit of the reference archive](departure-movement.md). Each group reports how many shared resolved departure estimates have a supported movement interval wholly after the 15-minute cutoff. The join uses the full recorded timestamp, including fractional seconds. On this subset the diagnostic varies the departure time across its window, sharing the same time between policies. It reports the range of the candidate late rate minus one tenth of the reference late rate. These bounds address clock uncertainty on supported sailings, with the ordinary counts and point target alongside them. Zero misses in both policies do not establish a reduction.

The August 21 schedule reconstruction compared with itself yielded 82 shared resolved sailings, including 45 with a supported interval wholly after cutoff. Neither copy crossed the ten-minute late threshold on those 45 sailings, even when the clock was varied. The replay verifies the join and the denominator. The release comparison still needs a matched prospective archive with observed baseline errors.

## Replay check

On June 20, a reconstruction used the same public WSF space receipts for an unguarded wider room rule and a guarded version. It substituted schedule for live ETA. The scorecard found 83 matched issues across 90 observed slots and scored 75 shared departure outcomes.

| 15-minute replay | Room calls issued | Resolved room calls | Later reported zero |
|---|---:|---:|---:|
| Unguarded | 50 | 7 | 2 |
| Guarded | 32 | 5 | 0 |

The scorecard shows lost coverage, seven unpaired slots and a missing dated timetable in the reconstruction. The point-target status is incomplete timetable. With zero misses among five resolved guarded calls, the descriptive upper bound is 43%. This comparison exercises the production scoring inputs and guards. Prospective testing needs matched live streams with the actual forecast departure time.
