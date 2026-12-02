# Test historical drive-on demand by sailing

Washington State Ferries publishes date, scheduled sailing time, actual vessel, and fare counts by vehicle category. The Edmonds and Kingston departure-terminal exports each cover July 1 through September 30, 2026. Vehicle counts include motorcycles and four vehicle-length categories. WSF assigns fare redemptions to the next sailing using actual departure time and omits counts where fares are not collected. Fare volumes provide a measure of demand. Timestamped space observations remain necessary to measure when WSF first reported a sailing full. [WSF Ridership by Sailing](https://public.tableau.com/views/WSF-Public/RidershipbySailingDashboard)

## Does sailing time predict September fare counts?

Fit the historical median on July and August. Compare on the same September records with an absolute error measured in vehicle fares. A sailing-time group or weekday/weekend subgroup needs at least four training samples. A sparse subgroup falls back to sailing time, then to the departure terminal's median.

| Departure terminal | September sailings | Terminal median | Sailing time | Sailing time and weekday/weekend |
| --- | ---: | ---: | ---: | ---: |
| Edmonds | 672 | 48.97 | 24.59 | 24.36 |
| Kingston | 673 | 44.98 | 29.84 | 25.57 |

Both exports had full date coverage and reconciled to the published vehicle-category totals. At least one vehicle cell was present in 2,114 Edmonds and 2,115 Kingston sailing slots. The audit treats a date and sailing with every vehicle cell blank as unobserved. It also excludes multiple or unnamed vessel assignments for a scheduled slot, including competitors visible only in passenger fare counts.

The September test measures how well earlier dates in the same export predicted the later fare counts. The public crosstabs were first observed by this project in December. This is retrospective demand evidence from one quarter. It has yet to show that the prior improves a future zero-space forecast or transfers into winter.

## Reproduce the benchmark and make a dated prior

On the public dashboard, open **Ridership by Sailing**, set Route Group to **Edmonds-Kingston**, and set Departure Terminal to **Edmonds**. Use **Export Data**, select the **Ridership by Sailing** sheet and CSV. Repeat for **Kingston**, preserving each download. Record the actual public receipt time of the later export. The CSV labels omit the direction filter, so keep the terminal with each file. The audit rejects identical exports and records both source hashes.

```sh
uv run python -m scripts.benchmark_fare_demand build \
  --edmonds edmonds-q3.csv --kingston kingston-q3.csv \
  --received-at 2026-12-02T05:50:26-08:00 --test-start 2026-09-01 \
  > fare-demand-q3.json
```

The output contains the date-split evaluation and a separate profile fitted on all 92 dates. Lookups accept that profile from the recorded receipt time onward, and report the matching group and how many fare records support it. The export's dates follow the sailing's service day. For example, the summer Friday service includes Edmonds' 12:45 a.m. sailing on Saturday morning. Lookups use NextFerry's 3 a.m. Pacific service-day boundary for the weekday/weekend group and keep the civil clock time for the slot. Use the receipt time of your own source exports when building a new profile. [WSF summer timetable](https://wsdot.com/Ferries/Schedule/scheduledetailbyroute.aspx?route=ed-king&schedrouteid=2333)

```sh
uv run python -m scripts.benchmark_fare_demand lookup fare-demand-q3.json \
  --origin kingston --scheduled 2026-12-02T06:25:00-08:00 --issued-at 2026-12-02T05:55:00-08:00
```

Compare this prior alongside the same live count trend on subsequent sailings with verified zeros or room through departure. Keep fare-volume error separate from that fill outcome.
