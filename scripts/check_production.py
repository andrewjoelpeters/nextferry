# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright>=1.50,<2"]
# ///
"""Check release identity, published data, and the map and timetable in Chrome."""

import argparse
import math
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo


def read_json(request, url):
    response = request.get(url, timeout=15_000)
    try:
        if not response.ok:
            raise ValueError(f"{url} returned HTTP {response.status}")
        return response.json()
    finally:
        response.dispose()


def verify_outlook(outlook, sha, after, now):
    if not isinstance(outlook, dict):
        raise ValueError("Expected a public outlook object")
    if not isinstance(outlook.get("sailings"), list):
        raise ValueError("Public outlook is missing its sailings array")
    if sha and outlook.get("release_sha") != sha:
        raise ValueError("Public outlook does not match the expected release SHA")
    issue = outlook["now"]
    interval = outlook["interval"]
    if type(issue) is not int or type(interval) is not int or interval <= 0:
        raise ValueError("Invalid outlook issue time or polling interval")
    if sha or after or "generated_at" in outlook:
        stamp = datetime.fromisoformat(outlook["generated_at"])
        if stamp.utcoffset() is None or int(stamp.timestamp()) != issue:
            raise ValueError("Outlook generation time does not match the issue key")
        if after and stamp <= after:
            raise ValueError(
                f"Public outlook has not advanced past {after.isoformat()}"
            )
    age = now.timestamp() - issue
    if not -60 <= age <= 2 * interval + 60:
        raise ValueError(f"Stale outlook ({age:.0f} seconds old)")


def verify_snapshot(request, base, sha, after):
    from playwright.sync_api import Error as PlaywrightError

    deadline = time.monotonic() + 16 * 60
    while True:
        try:
            if sha and read_json(request, f"{base}/release.json").get("sha") != sha:
                raise ValueError("Worker release does not match the expected SHA")
            meta = read_json(request, f"{base}/live/meta.json")
            if sha and meta.get("release_sha") != sha:
                raise ValueError("Collector release does not match the expected SHA")
            stamp = datetime.fromisoformat(meta["generated_at"])
            if stamp.utcoffset() is None:
                raise ValueError("Snapshot timestamp has no time zone")
            if after and stamp <= after:
                raise ValueError(
                    f"Collector snapshot has not advanced past {after.isoformat()}"
                )
            outlook = read_json(request, f"{base}/live/outlook.json")
            verify_outlook(outlook, sha, after, datetime.now(UTC))
            if meta["vessel_count"] <= 0 or meta["route_count"] <= 0:
                raise ValueError("No vessels or routes in the collector snapshot")
            return stamp
        except (KeyError, TypeError, ValueError, PlaywrightError) as error:
            if not (sha or after) or time.monotonic() >= deadline:
                raise
            print(f"Waiting for release publication: {error}", flush=True)
            time.sleep(15)


def check_views(page, base):
    from playwright.sync_api import expect

    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "response",
        lambda r: (
            errors.append(f"HTTP {r.status}: {r.url}") if r.status >= 400 else None
        ),
    )
    page.on(
        "requestfailed",
        lambda r: (
            errors.append(f"{r.failure}: {r.url}")
            if r.failure != "net::ERR_ABORTED"
            else None
        ),
    )
    with page.expect_response(f"{base}/next-sailings") as load:
        page.goto(f"{base}/", wait_until="domcontentloaded")
    if not load.value.ok or load.value.request.headers.get("hx-request") != "true":
        raise ValueError("The home board did not load its HTMX sailing fragment")
    board = page.locator("#sailings-content")
    terminals = board.locator(".terminal-card:visible")
    expect(terminals.first).to_be_visible()
    for terminal in terminals.all():
        expect(terminal.locator(".route-heading h2")).to_be_visible()
        summary = terminal.locator(".sailing-summary").first
        if summary.count():
            expect(summary).to_be_visible()
            if not summary.inner_text().strip():
                raise ValueError("The sailing board rendered an empty summary")
        else:
            expect(terminal.locator(".no-sailings")).to_have_text(
                "No upcoming sailings"
            )
    print(f"Home board rendered {terminals.count()} route directions through HTMX.")
    page.get_by_role("link", name="Map", exact=True).click()
    expect(page).to_have_url(f"{base}/map")
    fleet = read_json(page.request, f"{base}/ferry-data")
    names = {
        vessel["VesselName"]
        for vessel in fleet
        if all(
            isinstance(vessel[key], (int, float)) and math.isfinite(vessel[key])
            for key in ("Latitude", "Longitude")
        )
        and (vessel["Latitude"] or vessel["Longitude"])
    }
    marker = page.locator(".ferry-marker").first
    expect(marker).to_be_attached()
    marker.press("Enter")
    expect(page.locator("#ferry-name")).to_be_visible()
    name = page.locator("#ferry-name").inner_text()
    if name not in names:
        raise ValueError(f"Map vessel {name!r} does not match the public fleet")
    page.wait_for_function(
        """() => {
      const tiles = [...document.querySelectorAll('#map .leaflet-tile')];
      return tiles.length && tiles.every(tile => tile.complete && tile.naturalWidth === 256
        && tile.naturalHeight === 256);
    }""",
        timeout=30_000,
    )
    hosts = set(
        page.locator("#map .leaflet-tile").evaluate_all(
            "(tiles) => tiles.map(tile => new URL(tile.src).hostname)"
        )
    )
    if hosts != {"tile.openstreetmap.org"}:
        raise ValueError(f"Unexpected tile provider: {hosts}")
    print(
        f"Map rendered {page.locator('.ferry-marker').count()} vessel markers and OpenStreetMap tiles."
    )

    page.get_by_role("link", name="Sailings", exact=True).click()
    expect(terminals.first).to_be_visible()
    origin = int(terminals.first.get_attribute("data-origin"))
    terminals.first.get_by_role("link", name="Full timetable", exact=False).click()
    expect(page).to_have_url(f"{base}/drive-on?origin={origin}")
    expect(page.locator("#route")).to_have_value(str(origin))
    week = read_json(page.request, f"{base}/live/timetable.json")["days"]
    # A future service day has published rows even after today's last sailing.
    pacific = ZoneInfo("America/Los_Angeles")
    today = (datetime.now(pacific) - timedelta(hours=3)).date().isoformat()
    for day, trips in sorted(week.items()):
        departures = [t for t in trips if t["origin"] == origin]
        if day > today and departures:
            break
    else:
        raise ValueError(f"No future published sailings from terminal {origin}")
    page.locator(f'.dates [data-focus-key="{day}"]').click()
    rows = page.locator("#rows .sailing-item")
    expect(rows).to_have_count(len(departures))
    first = min(trip["scheduled"] for trip in departures)
    expected_time = (
        datetime.fromtimestamp(first, pacific).strftime("%I:%M %p").lstrip("0")
    )
    expect(rows.first.locator(".departure-clock")).to_contain_text(expected_time)
    if errors:
        raise ValueError(f"Browser errors: {errors}")
    print(f"Timetable rendered {len(departures)} published departures for {day}.")


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--sha", help="Expected Worker and collector Git SHA")
    parser.add_argument(
        "--after",
        type=datetime.fromisoformat,
        help="Require a collector snapshot strictly after this ISO timestamp",
    )
    args = parser.parse_args()
    if args.after and args.after.utcoffset() is None:
        parser.error("--after requires a time zone")
    base = args.url.rstrip("/")
    if urlsplit(base).scheme not in {"http", "https"}:
        parser.error("--url requires an http or https URL")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(
            viewport={"width": 390, "height": 844}, service_workers="block"
        )
        page.set_default_timeout(30_000)
        stamp = verify_snapshot(page.request, base, args.sha, args.after)
        check_views(page, base)
        print(
            f"Verified snapshot {stamp.isoformat()}"
            + (f" at {args.sha}" if args.sha else "")
        )
        browser.close()


if __name__ == "__main__":
    main()
