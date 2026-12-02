# Collect Kingston vessel assignment uncertainty

The offline benchmark found Kingston departures where a listed boat was overdue and a second boat at the terminal had no assignment. VesselWatch later attributed the trip to the second boat in many cases. Sometimes the listed boat still operated. The collector now keeps the exact forecast and both source clocks in a private shadow record for forward evaluation. [Historical benchmark](https://github.com/andrewjoelpeters/nextferry/pull/208)

At receipt, the scheduled departure must be at least five minutes overdue. The collector checks that the published row has a unique Kingston-to-Edmonds slot and matches the reported scheduled assignment and name of a docked vessel. It requires exactly one distinct in-service boat at Kingston on the same route with both assignment fields null. Both source positions must be within 500 meters of Kingston and no more than three minutes old at forecast generation. A duplicate identity in the source response, including an inactive duplicate, competing witnesses, a cancellation or an ambiguous space assignment prevents the flag.

Each inspected issue has an eligible count and may have zero flags. A flag records the vessel names and IDs, source clocks, scheduled time and unchanged published departure estimate. It uses the fleet response the collector already fetched. It never enters the public forecast or the rider board. Shadows follow the same retention policy as archived outlooks. A failed write or a fleet receipt timestamp after generation leaves the issue without shadow coverage. A same-second replacement deletes the prior shadow before replacing it.

## View the coverage for a service day

```sh
uv run python -m scripts.inspect_docked_assignment_shadow /path/to/ferry.db \
  --start 2026-12-02 --through 2026-12-02
```

The read-only report joins by exact outlook issue and fractional generation time, and checks the published vessel and estimate on each flagged slot. It distinguishes missing evidence, an unverified join, and a covered issue with zero flags. Repeated flags on the same planned sailing are repeated observations. A prospective evaluation should select the earliest valid flag per sailing and use the later VesselWatch report or an independent movement check. Compare when the flag would have helped, how often the listed vessel still operated, and which trips had already departed.

## Score later outcomes

Use archived forecasts plus later public VesselWatch History CSVs covering the selected Kingston schedule dates. Include all vessels that may have operated the route. Include the next calendar date when the selected service day continues past midnight. [VesselWatch History](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx)

```sh
uv run python -m scripts.score_docked_assignment_shadow /path/to/ferry.db \
  /path/to/vesselwatch-exports/*.csv --start 2026-12-02 --through 2026-12-02
```

The score uses the earliest verified shadow issue for each Kingston-to-Edmonds sailing scheduled in the requested Pacific service days. The issue scan continues through the available archive so forecasts after 3 a.m. can still score a sailing from the prior day. The coverage table counts the issues scanned and labels its date window separately from the sailing cohort.

A future outcome requires a departure minute strictly after forecast generation. An earlier departure and a minute overlapping the issue are separate outcomes. Missing, unnamed, incomplete, conflicting, or shared export claims stay unresolved. The export gives the scheduled date and the departure minute without an actual date. The scorer considers dates within 30 minutes before schedule through six hours after it and leaves departures outside that range unresolved. The future counts compare when withholding a vessel label would have removed a wrong name and when it would have withheld the correct name. Timing misses greater than ten minutes must hold throughout the reported minute. VesselWatch observations describe reported service; use independent movement to review important conflicts.
