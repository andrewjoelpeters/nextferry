# Compare fill outcomes on the same rider forecasts

Use this audit after the [one-minute vessel archive](https://github.com/andrewjoelpeters/nextferry/pull/158) has run alongside the five-minute archive. The database must also retain published outlooks with the space-response receipt clock. Run it on a read-only export of a collector database.

```sh
uv run python -m scripts.compare_published_fill_cadences /path/to/ferry.db \
  --start 2026-12-01 --through 2026-12-07 > /tmp/published-fill-cadences.json
```

The cohort uses the same indexed departures and receipt margins as the [paired vessel audit](departure-evidence-cadences.md). For each assignment, take the latest complete published outlook available at 5, 15 and 30 minutes before schedule. The outlook must be no more than six minutes old. A missing or ambiguous assignment in that issue stays missing. The audit holds the original outlook's forecast, vessel and capacity fixed, then varies only the position-derived departure window. The service dates select indexed departures. Forecasts can have been issued on an earlier date.

## Read the output

- `predictions` accounts for indexed assignments, missing or mismatched forecasts, issued calls and those missing a verifiable starting count. Only exact published calls with a positive, timely receipt enter the paired outcome comparison.
- `outcomes` shows reported zero, confirmed positive space, and distinct reasons for uncertainty for each archive. A sample is available only from its recorded publication second. A zero must be published before the earliest plausible departure. An open outcome needs unbroken positive receipts through every possible departure time. The positive freshness window lasts 90 seconds from receipt. A missing publication row breaks positive coverage. A changed vessel, deck, cancelled sailing, or ambiguous receipt stops later evidence for the original assignment.
- `minute_only` and `five_minute_only` show which archive added outcomes, broken out by zero and positive space. `shared_room_forecasts` and `shared_false_room` use the same issued room calls whose labels agree and whose departure windows overlap. The corresponding full-call counts use the published `filling` state. Conditional `tight` calls are eligible for label coverage and excluded from both unconditional rates.
- Keep disjoint departure windows and disagreeing labels visible. These counts measure label coverage and sensitivity to departure evidence. They do not establish personal boarding odds or change the production scorecard.

## Verification

A controlled SQLite replay used the actual outlook replay encoder with one indexed trip and a fixed saved room call. At both 5 and 15 minutes, the same later zero resolved the call using the one-minute window and was departure-sensitive using the five-minute window. The published call stayed fixed. Separate tests verify positive coverage, missing and conflicting receipts, and the shared error denominator. The real change in coverage needs paired collection after deployment. The [historical fill outcome audit](https://github.com/andrewjoelpeters/nextferry/pull/160) explains why positive coverage is especially important.
