# The October 24 Seattle–Bainbridge schedule reset

A Seattle–Bainbridge service interruption can mean a long gap between boats while individual trips are running less than an hour late. On October 24, WSF reported both vessels as much as 55 minutes behind, then announced it had canceled that evening’s two 9:45 p.m. sailings to reset the schedule. In the examined VesselWatch records, Bainbridge’s departures on either side of the reset were 8:09 and 10:30 p.m. Seattle’s were 8:55 and 10:47 p.m. These give recorded headways of 141 and 112 minutes. The fall timetable also lists an 8:55 p.m. Bainbridge sailing. No complete matching export row establishes whether it ran, so the 141 minutes describe a gap in the records. [WSF's 6:30 p.m. delay bulletin](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3myo2npljhb2h) · [WSF's 10:20 p.m. reset bulletin](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3myohix7u6r2k) · [VesselWatch History download](https://wsdot.com/Ferries/VesselWatch/VesselWatchHis.aspx)

| Pacific time | Evidence | What the forecast can establish |
|---|---|---|
| 4:45 p.m. | WSF reports delays of 35–45 minutes. | Route-level context. No named cancellation or per-trip departure time. |
| 6:30 p.m. | WSF reports delays of 45–55 minutes. | A longer delay range for the route. This is an operator estimate. |
| 9:05 p.m. | WSF reports delays of 30–40 minutes. | Updated route context. The next trip is still unresolved in this record. |
| 10:20 p.m. | The reset bulletin names the 9:45 p.m. sailings. The fall weekend schedule lists a 9:45 p.m. sailing in each direction. | Exclude those two slots from recommendations. Keep later slots eligible. |
| After the incident | VesselWatch records Wenatchee’s 10:30 p.m. Bainbridge trip at 10:30 and Puyallup’s 10:40 p.m. Seattle trip at 10:47. | Confirm the recorded operators and clock times for those scheduled trips. |

Sources for the earlier updates and slot scope. [4:45 bulletin](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3mynurxxjyl27) · [9:05 bulletin](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3myodcy6ter2q) · [WSF fall route timetable](https://wsdot.com/Ferries/Schedule/scheduledetailbyroute.aspx?route=sea-bi&schedrouteid=2267)

## What the replay can score

The [case fixture](../tests/fixtures/wsf-bainbridge-2026-10-24-reset.json) includes the public record IDs, content hashes and publication and index times. It carries two agency-reported cancellations, six nearby trips with complete terminal and nonmissing departure fields in VesselWatch, and an unresolved outcome for Bainbridge’s 8:55 p.m. slot. The executable check scores eligibility by exact direction and scheduled instant.

| Replay cutoff | Reported cancellations still eligible | Reported cancellations excluded | Recorded operated slots excluded | Unresolved |
|---|---:|---:|---:|---:|
| 10:20:07.235 p.m. | 2 | 0 | 0 | 1 |
| 10:20:07.236 p.m. | 0 | 2 | 0 | 1 |

The second cutoff uses Bluesky’s public indexed time for the official post. WSF published the cancellation roughly 35 minutes after the slots were scheduled. These are retrospective slot labels. The test uses the same official announcement for the expected cancellation and the directive, so it measures scope and point-in-time behavior. Independent prospective accuracy requires archived WSF API receipts, forecasts and outcomes. The case cannot establish when NextFerry learned about the cancellations or what riders saw. The six operated rows are controls for the eligibility filter, including trips that had already departed by the cutoff.

```sh
uv run python -m scripts.replay_service_suspension \
  tests/fixtures/wsf-bainbridge-2026-10-24-reset.json \
  --at 2026-10-24T22:20:07.236-07:00 --reviewed
```

For an archived API replay, a named cancellation must match a fresh poll, the explicit affected route, and the reviewed bulletin revision’s exact digest. A matching API receipt determines when a named cancellation became available in archive mode, even if the social notice appeared later. This case has the public bulletin ID (119199) but no saved API receipt or payload digest. Archive mode leaves both slots eligible for this fixture. Missing export rows never automatically become cancellation labels.

## Search for multi-hour late departures

I audited the public export for all 21 listed vessels from October 13 through December 1, 2026. With the Seattle alias `Colman` included, 4,544 assignments on the two tracked routes had both terminal names and a single usable, unambiguous departure clock other than 00:00. The largest positive same-day wall-clock difference was 48 minutes, for Wenatchee’s scheduled 3:50 p.m. Seattle departure on October 24. Since the export omits the actual departure date and UTC offset, this scan establishes neither the maximum true delay nor a cancellation rate.

The export includes clocks earlier than the scheduled minute. For example, dropping those rows would make the October 24 Bainbridge export appear to have a six-hour gap and conceal its 5:31, 6:26, 7:10 and 8:09 p.m. records. Preserve early clock records as reported, flag ambiguous clocks, and use independently timestamped evidence before interpreting a discrepancy as a verified early departure. [VesselWatch download](https://wsdot.com/Ferries/VesselWatch/VesselWatchHis.aspx)
