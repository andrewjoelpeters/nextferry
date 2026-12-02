# Can public vessel movement recover missing departures?

**Keep the window and the competing clocks.** On the August 2025–March 2026 public archive, 81 sailings had a plausible departure interval in the vessel track and no exact vessel assignment in the local departure index. All 81 had changing `LeftDock` clocks. The index had omitted them because those clocks disagreed. The median movement interval was 5 minutes 1 second. [WSF vessel positions](https://www.wsdot.wa.gov/ferries/api/vessels/documentation/rest.html)

| Evidence on the 81 unindexed assignments | Sailings |
|---|---:|
| A single reported clock fell inside the movement interval | 64 |
| Two reported clocks fell inside | 8 |
| No reported clock fell inside | 9 |
| The earliest reported clock fell inside | 36 |

VesselWatch History provided a matching scheduled assignment and a placeable actual minute on 44 sailings. Its minute overlapped the movement interval on 24 and fell outside on 20. On 17 of those 20 disagreements, the export matched the latest locally observed clock text. The export can preserve the same discrepancy as the live feed. Both sources come from WSF. [WSF VesselWatch History](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx)

## A Kingston departure that drifted 24 minutes

On December 9, 2025, Spokane carried a Kingston-to-Edmonds assignment scheduled at 4:40 p.m. It was at the Kingston dock at 4:39:09. At 4:44:37 it was already 1.2 km from Kingston, and at 4:49:07 it was 3.1 km away. Those two points place the departure between 4:39:09 and 4:44:37. The first underway report gave a `LeftDock` of 4:40:17. Four later reports changed the clock, ending at 5:04:16 when Spokane was 8.4 km from Kingston. VesselWatch History prints 5:04 p.m. Taking that time literally would put departure about 20 minutes after the boat was already underway.

## Comparison with indexed departures

The audit assembled each interval without consulting the stored departure clock. On 8,868 intervals with a unique indexed clock, 8,222 clocks were inside the interval (92.7%). Another 587 were at most a minute away and 59 were farther outside. This checks agreement with the recorded event within the subset with usable position tracks. It does not establish the accuracy of an exact departure timestamp for the 81 omitted sailings.

None of the eight changed forecasts in the [two-boat loading-order replay](loading-order-history.md) gained a missing competing departure from these tracks. Those forecasts remain unscored. A new holdout can use these movement intervals for manual incident review. Score an interval-based next-boat outcome only if the competing departures are both after the forecast and their intervals cannot overlap. The 81 windows stay outside the main scorecard while that policy is tested.

The [collector's event extractor](../backend/database.py) can pick the latest snapshot in its current batch and fixes the first inserted event for a scheduled vessel. Which reports fall into the first batch can therefore matter. Compare that policy with the actual dock-to-underway interval in new collector data before using the recorded seconds to train or promote an ETA model.

## Reproduce

Use the [seasonal index](seasonal-archive-validation.md) and its matching raw capture directory. The script looks for a docked observation within 500 m of origin followed by two plausible outbound positions on the same uninterrupted vessel assignment. Repeated intervals, contradictory movement and a return to the origin dock under the same assignment invalidate a candidate. Exclude unindexed candidates when the index credits the same directional slot to a different vessel. Each position carries its original source time. Thresholds are shared with the [movement cross-check](departure-movement.md).

Download the public CSVs for Puyallup, Spokane, Tacoma, WallaWalla and Wenatchee over August 8–October 31, November 1–January 15 and January 16–March 13. Also download Kaleetan for August 8–October 31. The audit matches vessel, direction and local scheduled slot. An offset-free actual clock is placed on the scheduled date or an adjoining date only when there is a single possible minute within four hours of the interval. Unplaceable and conflicting export clocks stay separate. The CSV is used only to review outcomes.

```sh
uv run python -m scripts.audit_missing_departure_windows /path/to/seasonal.db /path/to/captures \
  --vesselwatch /path/to/exports/*.csv > /tmp/missing-departure-windows.json
```
