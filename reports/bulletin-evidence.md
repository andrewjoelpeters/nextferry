# What a WSDOT bulletin can tell a ferry forecast

Two public schedule-alert polls on November 29, 2026 illustrate the value of retaining revisions. At 12:30 p.m. Pacific, bulletin 120502 said high tides would change walk-on loading at Bainbridge on three specific morning sailings. At 1:08 p.m. the same bulletin ID reported that regular passenger loading had resumed. The first poll was already after the three named departures. Extending that notice to an afternoon departure would have introduced an unsupported delay. The two polls bound when this collector learned of the change. WSF’s publication time and the physical time loading resumed are separate clocks.

A contemporaneous terminal-bulletin poll repeated the recovery headline at both Seattle and Bainbridge. The route text identified Bainbridge as the affected terminal. Counting those terminal records as two separate disruptions, or assigning the impact to both directions, would amplify a single event. Of four tracked schedule alerts, the other three concerned Thanksgiving travel, a ticketing survey, and the Kingston boarding-pass process. None established that a particular sailing was cancelled. [WSF schedule alerts](https://www.wsdot.wa.gov/ferries/api/schedule/rest/help/operations/GetAllAlerts) · [WSF terminal feeds](https://www.wsdot.wa.gov/ferries/api/terminals/documentation/rest.html)

## How the Kingston signal changes the camera experiment

During the advertised Thanksgiving operating hours, eastbound ferry traffic was directed into the designated holding area near Lindvog. Drivers took a pass there and waited for a signal before continuing toward the tollbooths. This creates two queues. A clear downtown approach can coexist with vehicles waiting upstream. Label the upstream area and terminal lanes separately, record whether the pass system was scheduled to operate, and track whether each queue remained after departure. A notice of scheduled operating hours gives context; actual signal phase and vehicles admitted require their own observations. Measure the camera model’s error separately during scheduled metering hours and outside them. [WSDOT Kingston boarding update](https://wsdot.wa.gov/travel/washington-state-ferries/about-us/weekly-update) · [SR 104 holding-lane project](https://wsdot.wa.gov/LocalPrograms/Projects/Dashboard/ProjectDetail.aspx?ProjectId=12139&ProjectPhase=CN)

The public terminal wait-time API returned advance-arrival advice for the four tracked origins. The relevant Seattle–Bainbridge and Edmonds–Kingston notes carried 2020 update stamps in this sample. Using the suggested arrival times as measured queue waits would contaminate the test set. Terminal bulletins and live cameras are stronger candidates for time-specific evidence. [WSF terminal wait-time documentation](https://www.wsdot.wa.gov/ferries/api/terminals/documentation/rest.html)

## Replay an alert alongside a forecast

Run `uv run python -m scripts.replay_bulletins /path/to/wsf-bulletins.db --route 5 --since 2026-11-29T12:31:00-08:00 --at 2026-11-29T13:09:00-08:00`. Route 5 is Seattle–Bainbridge and route 6 is Edmonds–Kingston. The output gives the last successful list known by the cutoff, its age, the latest attempt status, and changes observed after the start time. Read the route flag and message body before associating a bulletin with an origin or sailing. A bulletin disappearing from a route feed does not establish when normal operations resumed.

## A driver at Edmonds on October 5

WSF’s public posts supply decision-time evidence missing from the local telemetry archive. The [seven selected records](../tests/fixtures/wsf-edmonds-kingston-october-2026.json) preserve agency post timestamps, AT Protocol record identifiers and content hashes alongside editorial summaries. They form a retrospective test fixture, with no measure of when NextFerry received these messages. The timeline is selective. Each time below is Pacific daylight time.

| October 5 decision cutoff | What WSF had announced by then | Forecast behavior to test |
|---|---|---|
| 06:51 | A 06:50 post estimated a two-hour wait for drivers at both terminals. | Show the agency estimate with its age. The wait estimate alone cannot establish when the deck will fill or guarantee a sailing two hours later. |
| 06:53 | At 06:52 WSF named Spokane’s scheduled 07:10 Edmonds trip as the last one. Walla Walla was unavailable, and Seattle–Bainbridge was out of service. | Keep the final trip visible. Suppress normal departure and fill forecasts for subsequent slots without promising a restart. |
| 07:16 | At 07:15 WSF reported the route out of service. | Show the suspension. Keep the final sailing’s physical departure unresolved until vessel evidence establishes it. |

Spokane’s later public export records 07:33 against its scheduled 07:10 departure, with Edmonds as origin and a blank destination. At 07:16 it would have been wrong to infer from the suspension headline that the last boat had already departed. Neither the post nor the export establishes that a driver joining the queue at 06:51 could board. [06:50 wait estimate](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3mx52olwzby2m) · [06:52 final sailing notice](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3mx52timyg324) · [07:15 route status](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3mx543docbs2n) · [VesselWatch History](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx)

The October 6–7 rail closure provides a second test on the same route. WSDOT published direction-specific planned restart times on September 29. In exports for all 21 listed vessels, the earliest scheduled October 7 row with an actual clock from Kingston was the 09:35 sailing, recorded at 09:50. From Edmonds it was the 10:20 sailing, recorded at 10:47. Both had complete endpoints. At 09:55 WSF publicly reported the route back in service. A model could correctly identify the first available scheduled slot in both directions and still predict departure 15 and 27 minutes early. Score trip identity and departure-time error separately. [September 29 closure advisory](https://content.govdelivery.com/accounts/WADOT/bulletins/42d0d60) · [October 7 recovery notice](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3mxcfxr7zkk2k)

## Does a positive space count mean a driver can clear the queue?

On Sunday, August 10, 2025 at 4:20 p.m., WSF reported a three-hour driver wait at Kingston and said a WSP boarding pass was required. Nineteen seconds earlier its sailing-space feed reported **67 of 186 spaces** for Spokane’s scheduled 4:40 departure. The two public observations answer different rider questions. A driver entering the road queue had no basis to treat those 67 spaces as a boarding promise. [WSF’s Kingston notice](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3lw3ga72u7e2j)

We compared seven Pacific calendar days, August 8–14, starting on the first day of the seasonal space archive. Of 211 surviving posts in the agency account for those dates, 37 were single-terminal Edmonds–Kingston wait notices. Each row in the [paired public-data fixture](../tests/fixtures/wsf-wait-notices-2025-08-08-week.csv) carries its post identifier and content hash. For each notice, take the latest archived space observation for its direction at or before publication, at most ten minutes old. Within that poll take the earliest slot scheduled strictly after publication. Leave the pair empty if the poll or slot is missing or the count is invalid or contradictory. An overdue sailing might still be loading outside this timetable-based selection.

| Terminal | Explicit one- to three-hour wait notices | Paired with space | Positive spaces among those pairs | No-extended-wait notices |
|---|---:|---:|---:|---:|
| Kingston | 13 | 13 | 13 | 4 |
| Edmonds | 14 | 13 | 7 | 6 |

All ten no-extended-wait notices paired with positive counts. These notices are selectively published and sometimes revise the same queue episode. They measure WSF’s estimate, with no observed individual boarding time or assurance the entire road queue was visible. In camera evaluation, hold out whole dates, retain boarding-pass status where explicitly reported, and score agreement with agency wait bands separately from deck depletion. An hour with no post has unknown queue status.

The replay command now attaches a structured `driver_wait` reading to a route 6 bulletin when its title matches a supported single-terminal wait or clearance notice. It retains the original bulletin, terminal, estimated hours, and explicit boarding-pass requirement when present. A clearance carries no numeric wait. Unrecognized language leaves the reading unknown. A reading describes the named bulletin at its observation time. Consult its publication time and the replay’s poll age before using it for a forecast.

In the following week, August 15–21, we ran the decoder across all 268 surviving posts from WSF’s account after stripping the automatic “Read full alert” link text. It recognized 19 explicit single-terminal wait estimates and 10 clearances. The earlier week produced the same 37 observations listed in the fixture. This checks the agency’s public headline vocabulary. End-to-end performance on the live schedule API and the value of the feature for predicting boarding both require separate measurement.

## Does the deck actually fill after a Kingston wait notice?

Across the two weeks, 22 Kingston notices reported a driver wait. One already showed zero drive-up spaces. The other 21 showed positive space for the next scheduled departure. Eleven of those 21 later reported zero before observed departure. Ten have unknown outcomes. During the same period, eight Kingston notices cleared an extended wait and all eight showed positive space. One later reached zero, two had positive observations through departure under the existing coverage rule, and five remain unknown.

| Kingston notice with positive initial space | Later zero | Observed space through departure | Unknown | Possible fraction labeled reported zero |
|---|---:|---:|---:|---:|
| Driver wait | 11 | 0 | 10 | 52–100% |
| No extended wait | 1 | 2 | 5 | 13–75% |

The bounds assign all unknowns to either outcome and are rounded to whole percentages. They describe reported-zero labels under the sampling rule and overlap. Physical fill time is unobserved. Repeated notices can describe the same sailing. The three-hour notice paired with 67 spaces on August 10 remains one of the unresolved cases. These results support showing the agency’s queue warning alongside the space forecast. They do not establish the incremental accuracy of changing the fill probability, or whether an individual driver boarded.

Reproduce either week with `uv run python -m scripts.audit_wait_notice_outcomes /path/to/seasonal-index.db tests/fixtures/wsf-wait-notices-2025-08-15-week.csv`, substituting the August 8 fixture for the earlier week. The audit uses the paired sailing and vessel, requires one observed departure for the assignment, checks deck continuity, and reuses the drive-on evaluator’s post-issue outcome rule. A zero is direct evidence. A positive outcome requires a subsequent positive reading, a reading within 90 seconds of departure, and gaps no longer than seven minutes. [August 15–21 paired public records](../tests/fixtures/wsf-wait-notices-2025-08-15-week.csv)

## Test a suspension before it controls the board

Run the decision replay with the manually reviewed interruption windows:

```sh
uv run python -m scripts.replay_service_suspension tests/fixtures/wsf-kingston-suspension-decision.json --at 2026-10-05T06:53:00-07:00
```

At the 06:51 cutoff, the wait estimate was public and the final-sailing announcement was still in the future. The candidate suppresses neither of the October 5 test slots. At 06:53 it allows the scheduled 07:10 Edmonds sailing and suppresses the later 07:55 test slot. The decision binds to the scheduled assignment. A late actual departure does not shift which later slots are in scope. The case only asserts the direction with the explicit final sailing. The October 5 service-day boundary used in the fixture limits this replay assumption. The boundary carries no assertion that the route restarted at 03:00. [WSF final-sailing announcement](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3mx52timyg324)

The September 29 advisory tests the planned October 6–7 closure in both directions. In the fixture the candidate keeps Kingston's scheduled 18:10 finale and Edmonds' scheduled 19:00 finale, suppresses intervening example slots, and allows the planned 09:35 Kingston and 10:20 Edmonds restarts. Allowing a scheduled restart through this filter provides no confirmation that the vessel is underway. [WSDOT closure advisory](https://content.govdelivery.com/accounts/WADOT/bulletins/42d0d60)

The tool applies reviewed time windows to sample schedule rows offline. The case uses publisher timestamps as the earliest possible awareness, and the live Schedule Alerts feed would have its own receipt times. Automated ingestion, scope extraction, and reconciliation with vessel observations still need validation before using the result on the rider board.

### Verify the alert reached the app

Add `--archive /path/to/wsf-bulletins.db` to the suspension replay to require a successful Schedule Alerts poll at or before the decision cutoff. The latest successful poll must be at most ten minutes old, twice the intended collection cadence. A newer successful snapshot can withdraw a bulletin or replace it with a revision. Each reviewed window must name the API `bulletin_id` and `bulletin_sha256`, the SHA-256 of the complete row encoded as UTF-8 JSON with sorted object keys and separators `(",", ":")`. The archived row must explicitly list the route for the tested direction. Duplicate bulletin IDs within one snapshot are excluded. Changing even one field requires reviewing the revision again. These are conservative offline criteria for matching a reviewed interpretation to its source.

The historical October fixtures carry public post or advisory references. Neither is proof of an October Schedule Alerts receipt. The dated disruption endpoint returned HTTP 400 for October 5 and 7. A current Schedule Alerts sample contained a general ticketing survey and a Kingston ADA ramp recovery notice. Neither is evidence of a trip suspension. Archive mode keeps all sample slots eligible at the current cutoff and reports zero matched windows. The receipt, revision, removal, and expiry regressions use synthetic payloads written through the real collector. [WSF Schedule API](https://www.wsdot.wa.gov/ferries/api/schedule/documentation/rest.html)

### Check what a suspension would have hidden

Add `--history /path/to/ferry.db` along with `--archive` and pass the exact issue second of a saved outlook to `--at`. The audit checks every sailing in that outlook plus the case's example slots. For each proposed suppression it reports the published vessel and space state, then checks for a later recorded departure for that direction and scheduled slot, including when a different vessel ran it.

A matching later departure warrants review. Conflicting departures, legacy timestamps without offsets, and missing evidence are reported separately. The output counts example slots without a published forecast separately from slots the published forecast included. A missing event leaves the sailing's outcome unresolved. The collector stores outlook issue times to whole seconds, so a bulletin received after the start of that second is excluded even if it arrived before the next tick. Later records serve as outcomes only. Saved outlooks are retained for seven days.

A December 1, 2026 smoke run used the public 21:55:05 PST outlook with nine published sailings and a Schedule Alerts poll received 37.979 seconds earlier. The audit found zero matching suspension windows and zero proposed suppressions across the published rows and eight historical example slots. This verifies the public capture and comparison path. The test in which a replacement vessel actually departs from a would-be suppressed slot uses synthetic records.

## Supply a terminal wait to the rider interface

The collector now includes a `terminal_waits` object keyed by terminal ID in the outlook. A value carries WSF's publication time, our receipt time, the recognized wait status, and the boarding-pass status when stated. An explicit no-extended-wait notice has no numeric duration. A WSF advisory for both tracked routes, a withdrawn notice, or an unrecognized terminal wait cannot provide a numeric estimate. The road-wait data has no effect on the drive-on space model.

Selection uses the latest successful archived snapshot available at issue, up to 15 minutes old, and limits known notices to the current Pacific service day. The publication time lets the interface display how old the source estimate is even when the collector received the same list recently. This is an initial conservative interpretation of current notices. A recent public API sample had no active recognized driver-wait alerts. The positive and clearance tests use synthetic API envelopes with the headline format WSF published in the archive above.
