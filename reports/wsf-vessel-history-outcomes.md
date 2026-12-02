# Validate public departure outcomes with WSF Vessel History

The public history endpoint records named vessels, scheduled departures and actual departures. An observer can look up the outcome after a fleet poll misses its departure clock. Use the original board capture for the forecast and rider cutoff. The history receipt contributes an outcome. [WSF Vessel History API](https://www.wsdot.wa.gov/ferries/api/vessels/rest/help/operations/GetVesselHistory)

```sh
uv run python -m scripts.capture_wsf_departure_history 2026-12-02 2026-12-03 \
  Tacoma Wenatchee Spokane 'Walla Walla' > wsf-history.ndjson
uv run python -m scripts.score_public_predictions board.ndjson \
  --lead 15 --wsf-history wsf-history.ndjson
uv run python -m scripts.score_public_next_departure board.ndjson \
  --wsf-history wsf-history.ndjson
```

Use the vessels that appeared in the deployment's outlook and fleet capture and include both Pacific calendar dates if the capture crosses midnight. The WSF endpoint takes inclusive dates. Request recent dates again after the history feed has had time to settle. Each output line retains its request dates, receipt clock and either the response payload or the failure. A failed request exits nonzero after recording all results. A successful empty result provides no evidence about whether a sailing operated.

The join uses vessel name, terminal direction and the exact whole-second scheduled timestamp. A fractional scheduled timestamp cannot label a different whole-second slot. Fractional actual departure clocks are preserved. WSF calls Seattle `Colman` in the history feed and uses `WallaWalla` in requests and responses. History IDs can differ from fleet IDs and can change between sailings. Distinct actual clocks, an incompatible live assignment or a departure clock shared by multiple slots remain ambiguous. A later history receipt can score the timing of a departure that occurred after the capture ended. Historical events cannot fill a gap in the fleet receipts used to certify next-departure order or supply a missing terminal-space observation.

## Outcome evidence

| December 2, 2026, 209 public polls across four windows | Live clocks | Live clocks and Vessel History |
| --- | ---: | ---: |
| Distinct sailings scoreable at one or more of 5, 15 and 30 minutes before schedule | 12 | 12 |
| Same captures with matching live departure clocks deliberately blanked | 1 | 12 |
| Paired five-minute next-departure decisions on the original captures | 60 | 60 |

The untouched fleet feeds and history agreed on all 20 overlapping slots. The censored scenario measures recovery when the history feed has a matching record. Both versions evaluated the same saved board. For the fourth window, the fleet evidence came from the clocked direct WSF capture.

For August 8, 2025 through March 13, 2026, a separate audit matched eight vessels' history responses against retained seasonal `sailing_events` using direction, name and scheduled epoch second. It found 18,649 unique exact agreements, 913 assignments present only in history, 312 present only in the local index, and six with different actual clocks. One Seattle-to-Bainbridge Tacoma slot had a 32-minute-40-second difference. The extra history assignments include 85 with a unique clock at least 30 minutes late and four at least an hour late. None had a unique clock two hours late. These are candidate outcomes for replay wherever an eligible forecast or original inputs exist. Neither a history-only clock nor a gap in the history feed establishes that a competing trip was cancelled.
