# Four Kingston-route departures missing from the live-feed index

On November 25, 2025, WSF's later VesselWatch export attributed four late-night trips to Spokane. The archived live vessel feed had no indexed departure for any of the four. It still reported Puyallup docked against two of Spokane's Kingston departure slots. The independent NOAA track shows Spokane crossing both directions while Puyallup's sampled positions stayed within 500 meters of Kingston. [VesselWatch History](https://wsdot.com/ferries/vesselwatch/VesselWatchHis.aspx) · [NOAA AIS point archive](https://www.fisheries.noaa.gov/inport/item/77594)

| Scheduled (Pacific) | Direction | VesselWatch Spokane departure | NOAA exit from the 500 m origin area | Last archived Puyallup docked receipt on that slot before the export minute |
| --- | --- | --- | --- | --- |
| 9:40 p.m. | Kingston → Edmonds | 10:18 p.m. | 10:19:23–10:20:25 p.m. | 10:13:51 p.m. |
| 10:25 p.m. | Edmonds → Kingston | 10:51 p.m. | 10:52:05–10:53:07 p.m. | — |
| 11:10 p.m. | Kingston → Edmonds | 11:20 p.m. | 11:21:16–11:22:17 p.m. | 11:19:01 p.m. |
| 11:45 p.m. | Edmonds → Kingston | 11:51 p.m. | 11:52:40–11:53:42 p.m. | — |

The 500-meter exit intervals measure when Spokane left the terminal area. The departure minute is WSF's own reported clock. NOAA confirms crossing direction and vessel identity independently of WSF telemetry. The sources do not establish passenger boarding or which berth either boat used. Puyallup had no departure in its downloaded VesselWatch CSV in this window. The published 2026 contingency plan lists one vehicle slip at Edmonds and two vehicle slips and a tie-up at Kingston. Its inventory supplies a prior for the simulator. Actual berth availability and service assignments need observation. [WSF Service Contingency Plan, terminal appendix](https://apps.wsdot.wa.gov/sites/default/files/2026-04/WSF-Service-Contingency-Plan-2026.pdf#page=20)

## Use this case in departure evaluation

Keep the earlier Puyallup assignment as information that was present in the live inputs. Use Spokane's attributed VesselWatch row and the independent crossing as a separate outcome source. Preserve the schedule, direction and minute precision. A boarding-time comparison sensitive to that minute needs interval scoring. This case supplies four supplemental outcomes and two assignment conflicts. The archive lacks saved NextFerry board issues for the night, so it measures coverage and supplies a scenario for testing rider forecasts. A docked report on a scheduled sailing alone cannot decide that boat's status or rule out service by a second boat on that route.

In the `shared berth` and `independent berth` simulation slices, use terminal topology as context and retain outage worlds that change which slips are available. An independently confirmed assignment change needs a separate slice from an inbound vessel waiting on an occupied slip. [Berth simulation and results](https://github.com/andrewjoelpeters/nextferry/pull/198)

## Reproduce

Download Spokane and Puyallup's November 25–26, 2025 records through VesselWatch History. The AIS source is November 26 UTC, covering the local evening of November 25. Use the geographic extract containing Spokane (`366709780`) and Puyallup (`366759130`) and both terminal approaches. The command checks the clock window, exact scheduled slot, and unique completed directional crossing. A matching exit bracket starts no more than three minutes before the reported departure minute and ends within five minutes after it. A witness that can match two export slots stays unresolved, including when a competing slot is outside the reported window or its local time repeats during the fall clock change. An indexed row with a plausible local slot and an unresolved clock or vessel is counted separately from a missing row. For the other vessel, require an AIS point on each side of the transit, all sampled points in one terminal area, and no sample gap over three minutes in that interval.

```sh
uv run python -m scripts.audit_vesselwatch_crossings /path/to/seasonal.db \
  /path/to/Spokane.20251125.20251126.csv --vessel Spokane --other-vessel Puyallup \
  --ais /path/to/noaa-2025-11-26-edmonds-kingston.csv \
  --from 2025-11-25T21:30:00-08:00 --to 2025-11-26T00:00:00-08:00
```
