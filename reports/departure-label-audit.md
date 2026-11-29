# When a departed ferry reappears at the origin

On the August 2025–March 2026 WSF archive, a docked boat sometimes retained the exact assignment for which an earlier underway poll reported a departure. Before removing these trips from the board, we checked where the boat actually appeared on the later poll.

| Later docked GPS position | Consistent full-history departure stamp | Unresolved departure stamp |
|---|---:|---:|
| Within 500 m of the origin | 83 | 179 |
| Within 500 m of the destination | 0 | 2 |

The 264 docked polls represent 127 assignments and include repeated observations. The earlier underway records had to agree on a single departure second at the time of the docked poll. We accepted reported departures up to five minutes before schedule and required receipt before the docked poll. The full-history label is used only to evaluate the result. The two sources share WSF telemetry. Agreement between reports cannot independently prove a departure, and the reported position can itself be stale.

A rule that hides a sailing on the strength of the earlier departure stamp could remove a boat that still appears at its origin. The 74 seemingly clear cases in which the label preceded the docked poll by over ten minutes all belong to the 83 origin observations. Count conflicting telemetry separately when evaluating model errors. A stronger departure label would require a fresh position sequence showing sustained movement away from the origin. A near-origin reversal merits a separate outcome until independently resolved.

Reproduce the table on the index produced by PR #109 with `python scripts/audit_docked_departures.py /path/to/seasonal.db /path/to/raw/captures`. Distances use a local planar approximation and the published terminal coordinates. [WSDOT Terminal Design Manual, Appendix X, page X-6](https://wsdot.wa.gov/publications/manuals/fulltext/M3082/AppendixX.pdf)
