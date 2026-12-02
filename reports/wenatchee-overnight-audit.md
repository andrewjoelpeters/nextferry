# The ferry moved. The old assignment stayed on the feed.

The seasonal WSF receipt archive contained two distinct assignments reported at dock in the ten minutes after becoming two hours overdue. Both were Wenatchee on Bainbridge → Seattle. Neither slot had a departure in the WSF-derived event index. The independent U.S. Coast Guard AIS tracks show a completed trip to Seattle and return to Bainbridge between the scheduled time and the apparently overdue reports. The public WSF position source clock was fresh in sampled late reports. The assignment field still showed the earlier slot. [NOAA AIS archive](https://www.fisheries.noaa.gov/inport/item/77594) · [WSF vessel-location fields](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)

| Scheduled Bainbridge slot, Pacific | First AIS point outside Bainbridge afterward | First point in Seattle | First point back in Bainbridge | WSF still associates docked position with the old slot |
|---|---|---|---|---|
| Nov 13, 2025, 9:00 p.m. | 9:04:31 p.m. | 9:35:13 p.m. | 10:38:22 p.m. | 49 reports, 11:03:13 p.m. through 3:03:52 a.m. |
| Nov 26, 2025, 12:55 a.m. | 1:01:11 a.m. | 1:25:55 a.m. | 2:05:24 a.m. | Two reports, 2:59:31 and 3:04:31 a.m. |

The source clock was 1:03:24 a.m. for the November 14 receipt at 1:03:30, and 3:04:13 a.m. for the November 26 receipt at 3:04:31. All sampled AIS points after each return remained in the Bainbridge area until about 5:25 a.m. Those movements establish vessel location and sequence. They do not establish which published sailing carried passengers, whether a scheduled trip was cancelled, or an exact time off the berth. The audit uses 500-meter areas around terminal reference coordinates. The longest point gaps in the evaluated windows were 235 and 129 seconds. [WSDOT terminal coordinates](https://wsdot.wa.gov/publications/manuals/fulltext/M3082/AppendixX.pdf)

## Implication for forecasts

Treat the two cases as stale-assignment tests in the long-delay suite. A recent vessel position can belong to a new physical visit while still naming a prior sailing. A future shadow should detect a completed outbound-and-return sequence before interpreting a fresh docked poll as evidence that the old departure is still pending. Keep genuine multi-hour holds and conflicting telemetry as separate unresolved cases. Exact public bulletins and the dated timetable can help resolve service status. An overnight position trace alone cannot justify suppressing a published trip.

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
