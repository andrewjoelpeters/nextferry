# Measure exact cancellation alerts before using them on the board

Run the cancellation candidate against the forecasts and alert receipts already stored by the collector. For every saved issue, it uses the latest successful Schedule Alerts poll available by that issue and allows a maximum age of ten minutes. A later successful snapshot that drops or revises the notice changes what the candidate sees. A missed poll and a fresh poll with no supported message produce different coverage results. [WSF Schedule Alerts API](https://www.wsdot.wa.gov/ferries/api/schedule/documentation/rest.html#alerts)

The candidate supports two narrow forms. A Seattle–Bainbridge reset naming a P.M. time for both sailings targets the exact scheduled slot at each terminal. An Edmonds–Kingston tie-up naming a vessel and the Kingston and Edmonds P.M. times targets those exact directional slots while the named vessel is assigned. It keeps a different vessel already shown in that slot and abstains when the space feed marks the assignment reassigned or ambiguous. It requires a single matching affected route, a unique bulletin ID, and a dated WSF publication no later than the archived receipt, on the issue’s Pacific calendar date. Route-wide delay ranges and other headline formats produce no proposal. [Seattle–Bainbridge reset](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3myohix7u6r2k) · [Edmonds–Kingston tie-up](https://bsky.app/profile/ferries.wsdot.wa.gov/post/3myno3eb6gu2p)

The daily report counts all saved outlook issues and alert coverage. It shows how often a named slot was absent from the published outlook, already canceled, ambiguous, assigned to a different vessel, or a candidate to remove from the active board. The same slot can change status over the day. For each first proposed removal, it retains the original published vessel and state, the WSF bulletin receipt and digest, and any conflicting departure record for that slot. A later observed departure on a replacement vessel counts as a potential missed sailing. Missing, ambiguous, or incomplete departure data leave the outcome unresolved.

```sh
uv run python -m scripts.score_cancellation_shadow /path/to/ferry.db /path/to/wsf-bulletins.db \
  --day 2026-12-01
```

Run the score while outlooks are still retained. Before using the candidate in production, review the potential missed sailings, measure how many currently eligible sailings the alert would remove, and confirm cancellations using separate operator records. The absence of a recorded departure supplies no standalone cancellation truth.

## Verification

The matcher identified three of 112 sampled public WSF posts on October 24, November 25, November 27, November 28 and December 1, 2026. Those posts describe two episodes: the October 24 reset and two updates about the same tie-up. For that check, the post headlines and timestamps were wrapped in the API field structure using manually assigned route flags. That checks wording coverage. It leaves API revision content and receipt timing unverified for those incidents.

A public December 1 collector smoke replay paired one saved outlook with a fresh Schedule Alerts poll and found no supported cancellation. The integration test supplies a simulated API receipt, withdrawal and replacement departure to exercise the positive path. It catches a departure by Spokane for a slot the candidate would have removed when the earlier outlook still showed Walla Walla.

A separate public Schedule Adjustments sample returned zero rows for route 5 and four Christmas Day timetable entries for route 6. Track the two sources separately because one sample cannot establish how often structured adjustment rows cover same-day resets. [WSF time adjustments reference](https://www.wsdot.wa.gov/ferries/api/schedule/documentation/rest.html#timeadjbyroute)
