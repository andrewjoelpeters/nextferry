# How early do sailing-specific WSF cancellation notices arrive?

WSF publishes route alerts through its Schedule API and service updates on its official Bluesky account. This audit uses the first public indexed time of a reviewed post as its availability clock. The archive does not establish when the corresponding API bulletin changed, when NextFerry received it, or when a rider read it. [WSF Schedule API](https://www.wsdot.wa.gov/ferries/api/schedule/documentation/rest.html) · [Official service accounts](https://wsdot.wa.gov/travel/mobile-app-and-social-media)

## Lead time

Across the two archived periods, 31 surviving posts had a tracked route heading and cancellation-related wording. The review manually matched terminal and clock time for the explicitly named cancellations in 15 posts. Those times use the Pacific calendar date when the post was created. The sample excludes undated groups of sailings, reports naming clock times without directions, other-route text, and recovery notices. For the Kingston roundtrip notice, only the named outbound slot enters the review. Repeated posts for the same direction and departure time count once, with the earliest indexed time.

| Measure | Exact sailing slots |
| --- | ---: |
| Reviewed | 28 |
| Announced at least 15 minutes before schedule | 15 |
| Announced during the last 15 minutes before schedule | 3 |
| Announced at or after the scheduled time | 10 |
| Seen in the vessel or space archive at any time | 21 |
| Unique assignment available when the post was indexed | 17 |
| Announced and uniquely assigned in the archive at the 15-minute cutoff | 3 |

The assignment check uses only the latest qualifying vessel and space snapshots at or before the relevant cutoff. A matching docked assignment can come from a vessel receipt up to six minutes old. A terminal-space assignment can come from a receipt up to ten minutes old. Different vessel names leave the assignment unresolved. These records measure the available inputs. The archived feeds do not preserve the exact rider forecast or every scheduled sailing.

## Do the departure records agree?

Five reviewed slots have a unique recorded departure clock in the vessel archive. Four come after the first notice and one comes before it. The other 23 lack a unique recorded outcome. They include cases without any captured slot. Missing evidence does not establish that the ferry was cancelled.

On August 24, WSF's 6:20 a.m. announcement identified the 7:10 a.m. Edmonds sailing. The archive associated Puyallup's 7:14:11 departure with that slot. Independent NOAA AIS places Puyallup inside the Edmonds terminal area at 7:15:01, outside at 7:16:03, and inside Kingston's terminal area at 7:32:36. The surviving route posts contain no withdrawal between the notice and the movement. These observations corroborate a crossing near the cancelled slot. They leave passenger service, the assigned schedule, and any update on a different channel unresolved. [August 24 announcement](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3lx5laehkmj2k) · [NOAA AIS archive](https://www.fisheries.noaa.gov/inport/item/77594)

On December 16, WSF's 4:30 a.m. update named Puyallup's 4:45 a.m. Kingston departure. The archive recorded 4:59:06 a.m. for that slot. The retrieved AIS track lacks the points needed to bracket a Kingston departure in the relevant window. [December 16 announcement](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3ma45lofe6j27)

Use public text as attributed, sailing-specific context. A forecast override needs corroborating service evidence and prospective scoring on the exact board. To measure the value of WSF's channels, join future bulletin receipt and revision times to the exact public outlook at fixed rider cutoffs. Track how often a later withdrawal or a verified movement contradicts a proposed override.

## Reproduce

The [review manifest](../tests/fixtures/wsf-exact-cancellations-2025-26.json) binds each hand-reviewed slot to a post URI, CID, text digest and exact index time. Use the [seasonal and June archive inputs](wsf-delay-notice-backtest.md) and the same saved social post files. Reretrieval can omit deleted or changed records.

```sh
uv run python -m scripts.audit_cancellation_notice_lead seasonal.db summer.db \
  tests/fixtures/wsf-exact-cancellations-2025-26.json \
  aug.jsonl oct.jsonl dec.jsonl feb.jsonl june.jsonl
```

To reproduce the independent movement check, retain MMSI `366759130` from the [NOAA daily data](https://noaaocm.blob.core.windows.net/ais/csv2/csv2025/index.html) for August 24 and December 16, 2025. The [AIS exit-window helper](https://github.com/andrewjoelpeters/nextferry/pull/193) uses the final point within 500 metres of departure origin, the first point outside it, and a later arrival in the opposite terminal area. Use 6:50–7:48 a.m. Pacific for the Edmonds departure search in August and 4:25–5:30 a.m. for Kingston in December.
