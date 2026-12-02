# Can reported loading tell us which ferry leaves next?

The loading-order shadow picked a different boat at eight historical forecast times. None had usable future departure records for both boats. WSF's public history supplied departure times for two newly selected boats that the local archive missed, but still left the competing departures unresolved. Keep the rule in shadow and count resolved disagreements before using it to reorder the rider board. [WSF VesselWatch History](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx)

## What the replay found

The public archive spans August 8, 2025 through March 13, 2026. The comparison covers Seattle–Bainbridge and Edmonds–Kingston in both directions. Each row below counts forecast times, with multiple forecasts per sailing possible.

| Replay count | Issue after both responses, allowing a 10 s gap after the fleet receipt | Space response due by fleet receipt |
|---|---:|---:|
| Fleet polls with two scheduled boats reported docked in one direction, at least one overdue | 87 | 87 |
| Excluded for missing a current pair of space responses | 1 | 21 |
| Excluded for missing two credible dock observations | 20 | 17 |
| Reference could not pick a unique first boat | 24 | 19 |
| Reference ranked a boat but the loading comparison was ineligible | 27 | 16 |
| Eligible for the loading comparison | 15 | 14 |
| First boat changed | 8 | 7 |
| Changed and both future departures resolved | 0 | 0 |
| All ranked reference forecasts with both future departures resolved | 1 | 1 |

Every change favored the boat with the later schedule. Six of the eight newly selected boats had a later departure clock in the local archive. Three of those clocks had position support. The two remaining selected boats had a VesselWatch History clock. Of the eight boats the reference ranked first, seven lacked a matching departure record in either source. The eighth had a disputed clock before the issue. Missing records cannot establish whether a sailing was cancelled, changed assignment, or left first.

- **Edmonds, December 9 at 5:24:49 p.m.** The rule favored Spokane's 5:25 p.m. slot over Puyallup's overdue 4:45 p.m. slot. VesselWatch History reports Spokane leaving at 5:26 p.m. Puyallup's departure is unresolved.
- **Kingston, December 16 at 5:28:48 a.m.** The rule favored Spokane's 5:30 a.m. slot. Its recorded departure was 5:41:02 a.m. and VesselWatch History shows 5:41 a.m. The local record says Puyallup's 4:45 a.m. sailing left at 4:59:06 a.m. WSF subsequently reported it at Kingston on the same assignment, putting that clock in doubt. [Position cross-check](departure-movement.md)

## How to read the counts

- The issue time is the later of the fleet receipt and the space receipt. The immediately preceding space response must be within seven minutes of the latest, and the latest must be within 90 seconds of issue. Empty captures still count as responses. The second column allows a space response arriving up to ten seconds after the fleet poll. The final column freezes the replay at the fleet receipt.
- The replay requires an explicit vessel source timestamp within three minutes of issue and a position near the reported dock for both exact assignments. It uses the current dock estimator and the existing [loading-order shadow](next-departure-score.md) on the two assignments. The reconstruction has no full timetable, previous ETA cache, exact published outlook, or dock-arrival memory. The historical space feed retained up to two future rows per direction and omitted display and cancellation flags. These counts describe a restricted comparison, with no estimate of production accuracy. [WSF terminal space API](https://www.wsdot.wa.gov/ferries/api/terminals/documentation/rest.html)
- A nominal pair outcome needs a unique recorded time for each exact vessel, direction and scheduled slot, with distinct departure clocks after issue and within four hours. The optional public CSV and movement sidecar annotate changed forecasts. They do not supply scored outcomes. VesselWatch History CSV exports provide minute-resolution clocks for recorded departures. Missing rows leave gaps in the schedule. [VesselWatch data notes](public-vessel-history.md)

## Reproduce

Build the [seasonal public receipt index](seasonal-archive-validation.md) and optionally the [movement sidecar](departure-movement.md). Export Wenatchee and Tacoma for August 8–October 31, 2025, and Wenatchee, Tacoma, Puyallup and Spokane for November 1, 2025–January 15, 2026.

```sh
uv run python -m scripts.audit_loading_order /path/to/seasonal.db /path/to/captures \
  --departure-movement /path/to/movement.jsonl --vesselwatch /path/to/exports/*.csv
```

Append `--strict-fleet-cutoff` to reproduce the last column. For a promotion decision, use the prospective outlook archive and check both departures on every changed case. Compare wrong-boat calls and the selected boat's ETA on the same resolved decisions. The June 22 incident remains a [motivating replay](next-departure-score.md) from outside this seasonal archive.
