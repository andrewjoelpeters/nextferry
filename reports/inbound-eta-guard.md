# Keep an implausible arrival time from delaying the next ferry

At 4:29:36 p.m. Pacific on November 4, 2025, WSDOT reported Walla Walla underway from Bainbridge to Seattle. The boat had left at 4:07:58 p.m. and the feed estimated arrival at 10:58 a.m. on November 6. The old turnaround calculation would put the 4:45 p.m. Seattle-to-Bainbridge sailing at 11:08 a.m. on November 6. The guarded calculation puts it at 5:02 p.m. on November 4. WSF recorded departure at 5:02:04 p.m. [WSF vessel-location field definitions](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)

When an underway boat has a known departure and has been out for at most the usual crossing time, disregard a reported ETA that would make the total crossing exceed twice that time. For that case, estimate arrival from the observed departure plus the usual crossing and six extra minutes. Apply the existing turnaround model. The usual times are 35 minutes on Seattle–Bainbridge and 25 on Edmonds–Kingston. If the boat is already observed underway longer than usual, retain the reported ETA. The replacement is marked as a crossing estimate in the prediction trace, and the original WSDOT clock is saved with the outlook for incident review. Rider arrival notifications continue to require the accepted WSDOT ETA.

## Replay at 15 minutes before schedule

| Archive period | Issued in both | Shared outcomes | Changed | Over 10 min late, original → guarded | Over 10 min early, original → guarded |
|---|---:|---:|---:|---:|---:|
| Aug–Nov 2025, development | 9,155 | 8,901 | 10 | 87 → 78 | 282 → 282 |
| Dec 2025 | 2,462 | 2,317 | 3 | 26 → 23 | 43 → 43 |
| Jan–Mar 2026 | 5,524 | 5,359 | 3 | 58 → 56 | 94 → 94 |
| Jun–Jul 2026 | 1,117 | 1,097 | 0 | 9 → 9 | 72 → 72 |

Resolve the assignment from the latest vessel and terminal-space poll available before the cutoff, using a six-minute maximum age for vessel telemetry and a ten-minute maximum age for space. Require a unique assignment and consistent departure record. For an inbound estimate, exclude known intervening assignments and departures. Reconstruct the published algorithm using typical route crossings where the original timetable crossing is unavailable. Pass the same observations through the current turnaround code with the new rule. Each shared outcome represents one directional sailing at one cutoff. Unresolved estimates stay in the issued count.

The factor of two was chosen as a conservative threshold. On the development period, six extra minutes was the smallest tested whole-minute allowance that avoided adding an estimate more than ten minutes earlier than the actual departure. The two-minute late counts were 910 → 904 in development, 232 → 230 in December, 526 → 526 in January–March and 122 → 122 in summer. The full annual accuracy goal still requires prospective scores on the exact published issues. These archives included very few such outliers and cannot establish the rule's behavior during real multi-hour crossings.
