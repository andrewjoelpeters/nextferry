# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright>=1.50,<2"]
# ///
"""Verify stalled map updates and resumed dated timetables in a mobile browser."""

import argparse
from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect, sync_playwright


def check_map(context, base):
    page = context.new_page()
    page.clock.install()
    # Simulate a stalled network response while preserving fetch's abort behavior.
    page.add_init_script("""{
        const fetch = window.fetch;
        window.stallMap = true;
        window.fetch = function(url, options) {
            if (url === '/ferry-data' && window.stallMap)
                return new Promise((_, reject) => options.signal.addEventListener('abort',
                    () => reject(options.signal.reason), {once: true}));
            return fetch.call(this, url, options);
        };
    }""")
    page.route("https://tile.openstreetmap.org/**", lambda route: route.abort())
    page.goto(base + "/map?replay=filling")
    status = page.locator("#map-loading [role=status]")
    retry = page.locator("#map-loading button")
    page.clock.fast_forward(15_001)
    expect(status).to_have_text("Vessel positions unavailable")
    expect(retry).to_be_visible()
    page.evaluate("window.stallMap = false")
    retry.click()
    marker = page.locator(".ferry-marker").first
    expect(marker).to_be_visible()
    expect(status).not_to_be_visible()
    page.evaluate(
        "window.stallMap = true; window.dispatchEvent(new Event('nextferry-resume'))"
    )
    page.clock.fast_forward(15_001)
    expect(status).to_have_text("Vessel updates delayed · last positions shown")
    expect(marker).to_be_visible()
    expect(retry).to_be_visible()
    page.close()


def check_stale_positions(context, base):
    page = context.new_page()
    # Keep simulated ferry data while exercising the live clock path.
    page.add_init_script(
        "Object.defineProperty(window,'NEXTFERRY_REPLAY_NOW',{get:()=>undefined,set:()=>{}})"
    )
    page.route("https://tile.openstreetmap.org/**", lambda route: route.abort())
    now = datetime(2026, 12, 12, 17, 36, tzinfo=UTC)
    page.clock.install(time=now)
    reported = now - timedelta(minutes=6)

    def positions(route):
        ferries = route.fetch().json()
        for ferry in ferries:
            ferry["TimeStamp"] = reported.isoformat() if reported else None
        route.fulfill(json=ferries)

    page.route("**/ferry-data", positions)
    page.goto(base + "/map?replay=filling")
    status = page.locator("#map-loading [role=status]")
    retry = page.locator("#map-loading button")
    marker = page.locator(".ferry-marker").first
    expect(status).to_have_text(
        "Vessel positions may be out of date · newest report 9:30 AM"
    )
    expect(marker).to_be_visible()
    expect(retry).to_be_visible()

    reported = now
    retry.click()
    expect(status).not_to_be_visible()
    expect(marker).to_be_visible()

    reported = None
    page.evaluate("window.dispatchEvent(new Event('nextferry-resume'))")
    expect(status).not_to_be_visible()
    expect(marker).to_be_visible()
    page.close()


def check_week(context, base):
    page = context.new_page()
    week = context.request.get(base + "/live/timetable.json?replay=filling").json()
    today = context.request.get(base + "/live/outlook.json?replay=filling").json()[
        "day"
    ]
    attempts = []

    def timetable(route):
        payload = week if attempts else {"days": {today: week["days"][today]}}
        attempts.append(route.request)
        route.fulfill(json=payload)

    page.route("**/live/timetable.json", timetable)
    with page.expect_response(
        lambda response: response.url.endswith("/live/timetable.json")
    ):
        page.goto(base + "/drive-on?replay=filling")
    yesterday = page.get_by_role("button", name="Yesterday")
    expect(yesterday).to_have_count(0)
    with page.expect_response(
        lambda response: response.url.endswith("/live/timetable.json")
    ):
        page.evaluate(
            "window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted:true}))"
        )
    expect(yesterday).to_be_visible()
    assert len(attempts) == 2
    page.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8773")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        context = browser.new_context(
            viewport={"width": 390, "height": 844}, service_workers="block"
        )
        check_map(context, args.base.rstrip("/"))
        check_stale_positions(context, args.base.rstrip("/"))
        check_week(context, args.base.rstrip("/"))
        browser.close()
    print(
        "Stalled and stale map data show a retry and recover. Timetable dates refresh on resume."
    )


if __name__ == "__main__":
    main()
