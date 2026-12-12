# Test whether Kingston’s public cameras improve drive-on forecasts

WSF’s space estimate excludes vehicles upstream of the tollbooth. At busy times the boarding-pass system can hold vehicles near Lindvog while the terminal approach looks clear. Score the ferry-bound lane in each upstream view separately from the tollbooths and terminal holding areas. [WSF Kingston terminal guidance](https://www.wsdot.com/Ferries/VesselWatch/TerminalDetail.aspx?terminalid=12)

## Build the review sample

Run this daily while the camera archive still has both sides of the departure. Supply the collector’s vessel history and its separate camera database. Omitting `--frames-dir` prints counts and frame IDs without exporting any images.

```sh
uv run python -m scripts.kingston_camera_manifest ferry.db kingston-cameras.db \
  --day 2026-12-01 --frames-dir camera-review-dec1 > camera-review-dec1.json
```

The unit of review is an observed Kingston-to-Edmonds departure assigned to the selected Pacific service day, which starts at 3 a.m. Include only slots with a single vessel and time in the eligible vessel observations. Exclude departure times attributed to multiple slots. All clocks require explicit offsets in the vessel history. Each departure has two independent camera windows.

| Window | Frame selection | Review question |
|---|---|---|
| Before the forecast | Last new frame received during the six minutes ending 30 minutes before schedule | How far did the visible ferry-bound queue extend by the forecast issue? |
| After the departure | First new frame received from two through seven minutes after the recorded actual departure, before another observed outbound departure | Was a ferry-bound queue visible after departure, and how far did it extend? |

An endpoint can send the same image multiple times. A frame qualifies by its first recorded receipt for that camera. `no_poll` means no poll landed in the window. `no_new_image` means there were polls but none supplied a new usable image. Coverage counts review candidates and paired views separately. The number of departures in the output measures unambiguous observed departures on that scheduled service day. `ambiguous_observed_slots` counts excluded slots with conflicting usable reports.

Ask two reviewers to use the camera’s printed capture time, the marked ferry lane and a fixed landmark in each view. Record the service day, scheduled slot, phase, camera, frame digest, capture time, visible queue band and reviewer. Useful bands are clear within view, queued short of the landmark, at or beyond the landmark, and unreadable. Use unreadable for a missing or stale timestamp, a questionable lane, glare, camera movement, or a blocked view. Reviewers should receive the frames and relevant time windows without deck counts or model forecasts. Save the original independent labels before reconciling disagreements.

Run the same command with `--labels reviewed.json` to apply one reviewer's labels or the reconciled set. The JSON maps `camera/digest` to a capture minute and band. For example, use `{"lindvog/IMAGE_DIGEST": {"captured_minute": "2026-12-01T16:42-08:00", "band": "short"}}`. The bands are `clear`, `short`, `beyond`, and `unreadable`. Supply the printed Pacific minute with the applicable UTC offset. Mark an unresolvable repeated hour at the fall clock change unreadable. The tool treats a displayed minute as a range from second 00 through 59, capped at the receipt time. The entire possible capture interval must be within the forecast or outcome window. If it straddles a window boundary or falls after receipt, the frame contributes no label.

A confirmed queue in either upstream area supplies a positive result for the visible queue target. A clear result requires two clear upstream views with overlapping possible capture intervals. Otherwise coverage of the two areas at the same time is unknown. Keep the terminals and tollbooths as separate local observations. A photo after departure cannot identify which cars were present before departure or how long any driver waited.

The Ferry Sign East and West feeds are included in frame coverage and export. Use them as context while reviewing what portions of the ferry-only lane they can resolve. The upstream label still uses Barber and Lindvog as its fixed views.

## Match the same decisions to WSF space counts

Pass `--join-fill` to attach the saved forecast and verified WSF space receipt from the same 30-minute cutoff. Add `--labels reviewed.json` to count rows usable for a paired experiment. The join selects the latest eligible board before cutoff, even if that board omits the scheduled slot. It keeps the vessel, forecast state, projected departure, count and capacity from that exact issue. A pre-upgrade export without the exact outlook tables reports the coverage gap. A genuine count of zero at issue is tracked separately from a future fill.

The future outcome uses the same receipt and continuity checks as the [fill scorecard](vessel-aware-fill-scorecard.md) and the unambiguous departure from the camera sample. A vessel change prevents using a later zero to label the prior assignment. The paired queue cohort also requires the forecast vessel to match the observed departure. Counts at or after the observed departure cannot settle that sailing. Use `deck_at_issue` and `issue_upstream` as inputs. The observed vessel and actual departure at the top level, `outcome_upstream`, and `deck_outcome` are available for evaluation. The coverage totals show how many rows support each target. The cohort starts from observed departures, so it cannot measure prediction coverage across cancellations or missing departures.

## What would justify using the cameras

Hold out whole service weeks and disruption episodes. Compare calendar and the live deck count against calendar and deck count plus the labeled upstream observations at the same 30-minute cutoff. Score both against later WSF zeros and score visible post-departure queues as a separate target. Report usable image coverage, reviewer agreement, outcomes resolved, calibration and Brier scores on the same sailings. Show coverage separately during scheduled boarding-pass hours and with either upstream camera unavailable. If the camera model improves fresh results, show the last observed landmark and image time beside the deck-count chart.

A December 1 spot poll returned image bytes from the terminal and tollbooths. Barber and Lindvog returned WSDOT outage cards. The separate June 21 vessel archive identified 23 eligible departures, with zero overlapping camera observations from that December poll. Neither check supplies an aligned example of a road queue after departure. After regular collection starts, review the first paired upstream images before fitting or publishing a queue forecast.

I also queried WSDOT's public TrafficFlow API. The station list returned 1,485 records, with zero between 47.75° and 47.85° N and 122.58° and 122.46° W, a box covering the Kingston approach. That API sample cannot fill the upstream gap. WSF's wait-time concept describes a future queue-data feed through the WSDOT API. [WSDOT TrafficFlow reference](https://www.wsdot.wa.gov/Traffic/api/TrafficFlow/TrafficFlowREST.svc/help/operations/GetTrafficFlowsAsJson) · [WSF Wait Times Concept of Operations](https://wsdot.wa.gov/sites/default/files/2024-11/WSF-Travel-Wait-Times-Assessment-Project.pdf#page=19)
