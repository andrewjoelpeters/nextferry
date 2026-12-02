# The ferry moved. The old assignment stayed on the feed.

The seasonal WSF receipt archive contained two distinct assignments reported at dock in the ten minutes after becoming two hours overdue. Both were Wenatchee on Bainbridge → Seattle. Neither slot had a departure in the WSF-derived event index. The independent U.S. Coast Guard AIS tracks show a completed trip to Seattle and return to Bainbridge between the scheduled time and the apparently overdue reports. The public WSF position source clock was fresh in sampled late reports. The assignment field still showed the earlier slot. [NOAA AIS archive](https://www.fisheries.noaa.gov/inport/item/77594) · [WSF vessel-location fields](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)

| Scheduled Bainbridge slot, Pacific | First AIS point outside Bainbridge afterward | First point in Seattle | First point back in Bainbridge | WSF still associates docked position with the old slot |
|---|---|---|---|---|
| Nov 13, 2025, 9:00 p.m. | 9:04:31 p.m. | 9:35:13 p.m. | 10:38:22 p.m. | 49 reports, 11:03:13 p.m. through 3:03:52 a.m. |
| Nov 26, 2025, 12:55 a.m. | 1:01:11 a.m. | 1:25:55 a.m. | 2:05:24 a.m. | Two reports, 2:59:31 and 3:04:31 a.m. |

The source clock was 1:03:24 a.m. for the November 14 receipt at 1:03:30, and 3:04:13 a.m. for the November 26 receipt at 3:04:31. All sampled AIS points after each return remained in the Bainbridge area until about 5:25 a.m. Those movements establish vessel location and sequence. They do not establish which published sailing carried passengers, whether a scheduled trip was cancelled, or an exact time off the berth. The audit uses 500-meter areas around terminal reference coordinates. The longest point gaps in the evaluated windows were 235 and 129 seconds. [WSDOT terminal coordinates](https://wsdot.wa.gov/publications/manuals/fulltext/M3082/AppendixX.pdf)

## Implication for forecasts

Treat the two cases as stale-assignment tests in the long-delay suite. A recent vessel position can belong to a new physical visit while still naming a prior sailing. A future shadow should detect a completed outbound-and-return sequence before interpreting a fresh docked poll as evidence that the old departure is still pending. Keep genuine multi-hour holds and conflicting telemetry as separate unresolved cases. Exact public bulletins and the dated timetable can help resolve service status. An overnight position trace alone cannot justify suppressing a published trip.

## Replaying a warning with WSF receipts alone

The exploratory rule flagged two of 1,666 vessel assignments ever observed at the stated origin, docked and at least 15 minutes overdue with a fresh source clock. Both were the Wenatchee cases above. It first flagged them at 10:43:11 p.m. November 13 and 2:09:24 a.m. November 26, about 20 and 50 minutes before the first poll reporting those assignments more than two hours overdue. The replay uses only past WSF receipts for the warning. AIS supplies the retrospective corroboration.

Within the previous 90 minutes, the rule requires the same vessel docked at the opposite terminal and then seen underway on a later reverse assignment with a plausible position and a departure time after the dock observation. The current docked report must place the vessel back near the original terminal, using an old schedule older than the reverse assignment. The same vessel remaining docked through a long hold supplies no reverse-crossing evidence. The archive reader uses explicit source offsets, removes conflicting vessel rows, and ignores reports with source age over three minutes.

The rule was developed from the same two cases. Neither has a resolved indexed departure and the replay gives no held-out estimate of precision. In particular, zero observed later departures among the flagged records cannot justify hiding a sailing. Use the flag as a candidate warning that the vessel's assignment needs confirmation, with prospective comparison against a dated schedule and official notices.

```sh
uv run python -m scripts.replay_stale_assignments /path/to/captures /path/to/seasonal.db
```

## Inspect the prospective shadow

The collector uses the same candidate rule on existing fleet responses. It keeps up to 90 minutes of earlier observations in memory. Restarts, failed collection cycles and a receipt after generation clear them. If the vessel is missing from a complete fleet response, its history is discarded. A flag requires an exact vessel and slot match in the saved outlook, with a fresh position source at generation time. The row retains the reverse assignment and both witness source and receipt clocks. Replay and `--no-history` skip the flag. The archive keeps the evidence only while its outlook is retained.

```sql
SELECT origin, destination, scheduled, vessel, version,
       datetime(generated, 'unixepoch') AS issue_utc,
       datetime(position_reported, 'unixepoch') AS position_clock_utc,
       datetime(reverse_dock, 'unixepoch') AS reverse_dock_utc,
       datetime(reverse_underway, 'unixepoch') AS reverse_underway_utc
FROM stale_assignment_shadow
ORDER BY observed DESC LIMIT 20;
```

Review distinct assignments and later departures, including those that leave under a replacement vessel. An empty table is expected on routine days. The flag is private comparison evidence, so the existing estimates, trip order and rider alerts stay in use.

## Reproduce

Use the [seasonal WSF receipt index](seasonal-archive-validation.md). Stream the NOAA daily files and retain only Wenatchee's historical rows. The NOAA index uses UTC dates, so the evening of November 13 Pacific is in the November 14 file. Use Bash with pipeline failure propagation enabled.

```sh
set -o pipefail
for day in 14 26; do
  curl -fsS "https://noaaocm.blob.core.windows.net/ais/csv2/csv2025/ais-2025-11-${day}.csv.zst" \
    | zstd -dc | rg '^(mmsi|366749710),' > "/tmp/wenatchee-ais-${day}.csv"
done
uv run python -m scripts.audit_wenatchee_ais /path/to/seasonal.db /tmp/wenatchee-ais-14.csv \
  --scheduled 2025-11-13T21:00:00-08:00
uv run python -m scripts.audit_wenatchee_ais /path/to/seasonal.db /tmp/wenatchee-ais-26.csv \
  --scheduled 2025-11-26T00:55:00-08:00
```

To reproduce the case selection, filter `vessel_snapshots` to in-service, docked observations on the four tracked directions with receipt time 7,200 to 7,800 seconds after schedule. Group by direction, vessel and scheduled departure. For the source clocks quoted above, inspect the Wenatchee rows in `vessels_20251114_010330.jsonl` and `vessels_20251126_030431.jsonl`.
