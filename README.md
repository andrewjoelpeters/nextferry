# Next Ferry

Next Ferry is a simple web app that provides real-time information and delay prediction for Washington State Ferries. It's mostly written in Python and uses a FastAPI backend, and HTMX for the front-end. Check it out at [here]([url](https://whens-the-ferry-production.up.railway.app/)).

## Features

- **Real-time Sailing Information**: Get up-to-the-minute departure and arrival times for all Washington State Ferry routes.
- **Live Vessel Tracking**: View the real-time locations of all active ferries on an interactive map.
- **Data Caching**: The application caches sailing data to provide a fast and responsive user experience, even during peak hours.
- **Data Collection**: The application collects and stores historical vessel data for analysis.

## Getting Started

### Prerequisites

- Python 3.13 or higher
- [uv](https://github.com/astral-sh/uv) - An extremely fast Python package installer and resolver.

### Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/andrewjoelpeters/nextferry.git
   cd nextferry
   ```

2. **Install dependencies:**
   This project uses `uv` for package management. To install the dependencies, run:
   ```bash
   uv pip install -e .
   ```

3. **Set up environment variables:**
   Create a `.env` file by copying the example file:
   ```bash
   cp .env.example .env
   ```
   You will need to add your WSDOT API key to the `.env` file. You can get a free API key from the [WSDOT Developer Portal](https://www.wsdot.wa.gov/traffic/api/).
   ```
   WSDOT_API_KEY="YOUR_KEY_FROM_WSDOT"
   ```

## Usage

Once the installation is complete, you can start the application by running the following command in the root of the project directory:

```bash
uvicorn backend.main:app --reload
```

This will start the FastAPI development server. You can then access the application by opening your web browser and navigating to `http://127.0.0.1:8000`.

The main page will display the current sailing information. You can switch between the "Sailings" and "Map" tabs to see the next sailings or the live vessel map.

### Static live collector

The collector builds the live JSON/HTML fragments that can be served from Cloudflare R2 instead of running the full web app continuously. It writes local copies by default:

```bash
uv run python -m backend.collector --once --output-dir live --no-upload
```

To publish to R2, set the `R2_*` variables from `.env.example` and run it without `--no-upload`:

```bash
uv run python -m backend.collector
```

The collector polls every minute during crossings, near departures, or when a route schedule is unavailable. During gaps in service it polls every ten minutes, waking ten minutes before the next scheduled departure or the 3 AM Pacific service-day change. Use `--interval SECONDS` to force a fixed cadence. SQLite history is sampled on the first poll and then on the first poll after five minutes have elapsed.

### Cloudflare deployment

The Worker serves the static app shell and maps the existing frontend endpoints to the R2 live objects:

- `/next-sailings` → `live/next-sailings.html`
- `/ferry-data` → `live/ferry-data.json`
- `/live/*` → the matching R2 object

Build the static assets, create the R2 bucket, and deploy:

```bash
uv run python scripts/build_static_site.py
npx wrangler r2 bucket create nextferry-live
npx wrangler deploy
```

Set `R2_BUCKET=nextferry-live` for the collector. Update the bucket name in `wrangler.toml` if you use a different one.

## Deployment

This application is configured for deployment on [Railway](https://railway.app/). The `railway.toml` file contains the build and deploy configuration.

To deploy this application to Railway, you will need to:

1. **Create a new project on Railway.**
2. **Link your GitHub repository to the project.**
3. **Add the `WSDOT_API_KEY` as a secret in your Railway project.**

Railway will then automatically build and deploy the application. The `startCommand` in the `railway.toml` file is configured to run the application using `uvicorn`, and the repository-level `nixpacks.toml` pins the `uv` version needed for Nixpacks builds.

### Drive-on outlook and replay

Start the full rider app with simulated sailings, vehicle-space observations, delay predictions and vessel positions. The preview uses a temporary database and needs no WSDOT key.

```sh
uv run python -m scripts.replay_app
```

Open [the local app](http://127.0.0.1:8765/). Use the replay selector at the bottom, or open the [November 28 Wenatchee reconstruction](http://127.0.0.1:8765/?replay=wenatchee) at 10:49 PM. That case includes only its recorded service date. The case carries across Sailings and Map. Open **Timetable** beside the route to browse available service dates. The basemap uses online tiles.

With desktop Chrome installed and the replay server running, exercise the board, timetable and map through polling, outages and tab restoration.

```sh
uv run scripts/check_sailing_card_parity.py --base http://127.0.0.1:8765
uv run scripts/check_mobile_refresh.py --base http://127.0.0.1:8765
uv run scripts/check_map_timetable_resume.py --base http://127.0.0.1:8765
```

For wording and placement of counts, estimates and historical readings, see the [rider copy guide](docs/rider-copy.md).

To inspect an individual drive-on replay offline:

```sh
uv run python -m scripts.preview_drive_on --output /tmp/nextferry-drive-on-preview.html
open /tmp/nextferry-drive-on-preview.html
```

The scenario selector includes a late Wenatchee sailing based on archived observations from June 21, 2026. Its last recorded reading was one space at 2:59 PM Pacific for the 3 PM sailing. The boat departed at 3:22 PM. The sample timetable and other six scenarios are illustrative. Controls for direction, sailing and date use the same outlook page.

The collector publishes `live/outlook.json` each cycle and refreshes `live/timetable.json` hourly on a background thread. The timetable contains seven WSDOT trip dates starting at the Pacific 3 AM service-day boundary. The live count uses the direction, sailing time and vessel. A solid line follows reported observations; a dashed line projects a fill time from the median recent depletion slope. That estimate requires three readings spanning five minutes, and resets on an upward revision or a long gap. A missing or withheld count suspends the forecast. The last valid count retains its observation time.

With history enabled, SQLite records the numerical inputs, published forecasts and model version. Compressed outlook and timetable snapshots are retained for 90 days so investigators can replay cases across the 28-day health chart and compare models on later service dates. The window grows with new collection after deployment. At one 3 KiB outlook per minute, 90 days uses about 380 MiB for compressed outlook payloads, plus timetable payloads and SQLite overhead. Use an ISO timestamp with offset:

```sh
uv run python -m scripts.preview_drive_on --database data/ferry.db --at '2026-11-28T17:20:00-08:00'
uv run python -m scripts.backtest_drive_on data/ferry.db --source published --since 2026-11-28
uv run python -m scripts.backtest_drive_on data/ferry.db --source candidate --since 2026-11-28
```

The published report scores the recorded forecast; candidate mode runs the current fill function on observations available at the same cutoff. Both use subsequently recorded actual departures and evaluate at 5, 15 and 30 minutes before scheduled departure. For a pre-upgrade database, use `--source archive` to evaluate from legacy space observations using scheduled departure as the forecast horizon. Those records omit the WSDOT display flag and historical prediction outputs. An observed zero before actual departure counts as a fill. Scoring an open sailing requires positive readings through the final 90 seconds with gaps of at most seven minutes. Unresolved outcomes and abstentions are counted separately. Fill-time error is measured against the first observed zero.

With desktop Chrome installed, run the offline mobile interaction checks and save the rendered screen:

```sh
uv run --script scripts/check_drive_on_preview.py /tmp/nextferry-drive-on-preview.html --screenshot /tmp/nextferry-drive-on-mobile.png
```

In continuous collection the previous completed service day's scores are written once to `backtests/YYYY-MM-DD.json` alongside the SQLite database. The report runs on the timetable worker, outside the live polling loop.

The static build includes the full timetable at `/drive-on`. Each route on Sailings links to its selected direction. Update the collector before publishing the Worker so the two R2 objects exist for the first visit. To serve the same page locally with FastAPI, set `NEXTFERRY_LIVE_DIR` to the collector output directory (default `live/`). FastAPI shows the timetable links when a collector outlook is available.

### Reading prediction health

In each daily backtest, `sailings` counts observed sailing assignments at that lead. Coverage uses the eligible assignments after excluding boats that departed by the cutoff. A scheduled trip absent from all history is outside this denominator. `issued_fraction` measures the share with a room, filling or conditional delay warning prediction, including those whose outcome remains unresolved. `scored_fraction` counts only forecasts with a resolved outcome. The monitor shows resolved and issued conditional warnings for each lead alongside false room calls. Older reports without these counters display dashes. Compare coverage and the mix of calls when judging a model change. Already-full observations and abstentions are counted separately.

`false_room_fraction` is the share of resolved room calls followed by a reported zero. `false_full_fraction` is the share of resolved filling calls followed by observed space through departure. A null rate means there were no qualifying calls. Departure bias is predicted minus actual minutes. The over-ten-minute early and late counts use the same resolved assignments as departure MAE. A forecast more than ten minutes later than actual is particularly costly for riders trying to catch the boat.

Run the developer monitor on the collector's backtests directory, or on a downloaded copy:

```sh
uv run python -m scripts.forecast_health data/backtests --output /tmp/forecast-health.html --check
```

The standalone dashboard plots 28 completed Pacific service days, shows raw outcome denominators at each lead, and leaves gaps for missing results. Pass `--through YYYY-MM-DD` to replay a historical report. With `--check` the command returns a nonzero status when the latest day has missing reports, no departure or drive-on outcomes, or a false-room or costly-late rate above every comparable previous day. The rate comparison needs at least ten calls per day and seven prior measured days in the displayed window. Alerts identify cases to inspect; multiple polls and sailings in the same disruption are correlated.

Add `--shadow-db /path/to/collector.db` to compare saved overdue-dock estimates on the same polls by direction. The 28-day window uses the scheduled Pacific service date. The comparison shows resolved and issued polls, unique sailings, forecasts issued after a reported departure, mean absolute error and costly late estimates. An older export without shadow predictions shows an empty comparison.

### Counting sailings missing from drive-on history

For each 5-, 15- and 30-minute cutoff, the daily collector report also checks the latest retained dated timetable received by that cutoff, up to 24 hours old. Each listed direction and departure time is one slot, even if the vessel assignment is ambiguous. The dashboard compares these slots with calls in the latest saved outlook generated by cutoff, up to six minutes old. A slot absent from that outlook differs from a cutoff with no recent outlook at all. The JSON also counts already-full readings, cancellations, uncertain assignments and abstentions. A boat that departed early can still be a listed slot.

The separate direction-minute fraction measures how much of the service day had timetable evidence. A direction counts when its available dated timetable contains at least one sailing for that service date. Partial coverage makes the slot denominator a lower bound. The collector measures generation time; it cannot establish exactly when an individual rider received an outlook. Legacy reports without these fields display dashes. A latest-day published report with missing timetable telemetry triggers a monitor warning.

The older archives illustrate the gap. Of 18,967 distinct labeled vessel/direction/schedule assignments in the Aug–Mar index, 347 had no matching valid drive-up count anywhere in the archive. In June–July the analogous count was 5 of 1,244. These are observed departures with unmatched counts. Neither archive preserves the dated timetable revisions needed to count all scheduled slots as of each forecast cutoff.

### Kingston queue observations

During continuous live collection with history enabled, a separate worker samples six public WSDOT SR 104 views at most every five minutes (less often during idle polling). Images and failed polls are stored locally in `kingston-cameras.db` beside the main database for 14 days. At four new 70 KB images and two 28 KB images every five minutes, payloads use about 1.35 GB for two weeks before SQLite overhead. Collection skips the entire batch when the shared volume has less than 2 GiB free. Expired rows are pruned before inserting a new batch. SQLite reuses free pages after expiration. The archive can be joined to the numerical sailing history on receipt time. To replay a forecast, use only polls received by its issue time. A poll timestamp describes receipt and can repeat the same image.

To inspect pilot coverage by camera, run this SQL on the archive:

```sql
SELECT camera, count(*) AS polls, count(digest) AS successful,
       count(DISTINCT digest) AS distinct_frames, max(received_at) AS last_poll_epoch
FROM camera_polls GROUP BY camera;
```

A missing digest records a failed poll or the known WSDOT outage image. Barber returned that outage image with HTTP 200 in the December 2 spot check. Lindvog showed the divided approach, the tollbooth view showed the downtown approach, and the terminal view showed the holding lanes. Ferry Sign East and West add two views from farther west along SR 104. Both returned current images before dawn in the spot check, when darkness and headlight glare prevented a reliable queue reading. Use these two views as context until daylight review establishes which landmarks and lanes are visible. Equal digests identify identical image bytes. Read the printed capture time and review successive images before treating a JPEG as queue evidence. [WSDOT camera layer](https://data.wsdot.wa.gov/arcgis/rest/services/TravelInformation/TravelInfoCamerasWeather/FeatureServer/0).

The same history worker polls the official WSF schedule alerts feed. It stores all-route bulletins and those scoped to routes 5 and 6 in `wsf-bulletins.db`. Each successful poll points to the content revision available at receipt. A successful empty list records withdrawal; a failed poll has a null revision. Use `bulletins_at(connection, issue_ms)` to replay the last successful bulletin list at a forecast issue time and inspect its receipt age. WSF publication times are retained inside the payload. [WSF alert fields](https://www.wsdot.wa.gov/ferries/api/schedule/rest/help/operations/GetAllAlerts)

The worker also collects first-seen post revisions from the official public WSF Bluesky account into `wsf-service-posts.db`. One request retrieves up to 50 recent entries per poll. Historical posts first seen at startup enter the archive at that receipt. Replay requires both the collector receipt and the public index clock at or before the cutoff. It returns observed messages, source freshness, and a bulletin ID when the post links to one official Schedule Bulletin. This ID can join the same announcement across sources. A post can describe past events, other routes, or replaced advice. [WSF communications channels](https://apps.wsdot.wa.gov/travel/washington-state-ferries/about-us)

```sh
uv run python -m scripts.replay_service_posts data/wsf-service-posts.db \
  --since 2026-12-02T07:00:00-08:00 --at 2026-12-02T09:00:00-08:00
```
### Two-vessel disruption stress test

Run `uv run python -m scripts.stress_route_forecasts` to exercise the live delay and assigned-sailing predictors on 4,000 synthetic decisions (800 parameter combinations at five issue times). One vessel is held 0, 15, 45, 120 or 240 minutes. The other is inbound. Its return either uses an independent berth or waits until the held vessel vacates the only compatible berth. The predictor gets the observed dock state and a crossing ETA. The scorer alone knows the release time, compatible berth and realized crossing/turnaround durations. A case is reproducible with the direction, delay, shared-slip flag, seed and minute passed to `run_case`.

Use the split results to detect regressions and inspect ambiguous next-boat ordering. These are constructed operating regimes. Their frequency and aggregate errors do not estimate real route performance. The current exercise covers the held departure and the inbound vessel's immediate return; its decision times occur before the inbound vessel reaches the terminal.
