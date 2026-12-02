# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright>=1.50,<2"]
# ///
"""Exercise the real board/timetable pollers with a controlled mobile clock."""

import argparse
import json
import re
from datetime import UTC, datetime

from playwright.sync_api import expect, sync_playwright


def check(browser, base, view):
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, service_workers="block"
    )
    page = context.new_page()
    sample = context.request.get(base + "/live/outlook.json?replay=filling").json()
    initial = sample["now"]
    state = {"stamp": initial, "interval": 60, "offline": False}
    board = context.request.get(base + "/next-sailings?replay=filling").text()
    # Freeze the API, but let the app use the same clock and timers as a rider's phone.
    page.add_init_script(
        "Object.defineProperty(window,'NEXTFERRY_REPLAY_NOW',{get:()=>undefined,set:()=>{}})"
    )
    page.clock.install(time=datetime.fromtimestamp(initial, UTC))

    def live_board(route):
        if state["offline"]:
            return route.fulfill(status=503, body="Unavailable")
        body = re.sub('data-replay-now="[^"]*"', "", board)
        for attr, val in [
            ("snapshot-time", state["stamp"]),
            ("poll-seconds", state["interval"]),
        ]:
            body = re.sub(f'data-{attr}="[0-9]+"', f'data-{attr}="{val}"', body)
        route.fulfill(content_type="text/html", body=body)

    page.route("**/next-sailings", live_board)

    def live_outlook(route):
        if state["offline"]:
            return route.fulfill(status=503, body="Unavailable")
        route.fulfill(
            json={**sample, "now": state["stamp"], "interval": state["interval"]}
        )

    page.route("**/live/outlook.json", live_outlook)
    page.goto(base + view + "?replay=filling")
    items = page.locator("#rows" if view == "/drive-on" else "#sailings-content")
    # The board briefly contains both directions during HTMX's settle phase.
    # Wait for the replay's selected direction and track the same departure across swaps.
    selected = items.locator('details[data-terminal="Seattle"]:visible').first
    expect(selected).to_be_visible()
    departure = selected.get_attribute("data-departure")
    card = items.locator(
        f'details[data-terminal="Seattle"][data-departure={json.dumps(departure)}]'
    )
    initial_card = card.element_handle()
    card.locator("summary").click()
    expect(card).to_have_attribute("open", "")
    expect(card.locator(".space-time-departure")).to_be_visible()
    expect(card.locator(".space-time-full")).to_be_visible()
    warning = page.locator(
        "#feed-status" if view == "/drive-on" else "#space-freshness"
    )
    expect(warning).to_be_hidden()
    # No user interaction: ordinary polling receives a newer snapshot.
    state["stamp"] = initial + 30
    with page.expect_response(lambda r: r.url.endswith("/next-sailings")):
        page.clock.fast_forward(31_000)
    if view == "/":
        expect(warning).to_have_attribute("data-snapshot-time", str(initial + 30))
    page.wait_for_function("card => !card.isConnected", arg=initial_card)
    expect(card).to_have_attribute("open", "")
    # Miss two updates. Keep the board usable and mark the old data.
    state["offline"] = True
    page.clock.fast_forward(122_000)
    expect(warning).to_be_visible()
    expect(card).to_have_attribute("open", "")
    expect(card.locator(".space-times")).to_be_hidden()
    expect(card.locator(".space-figure svg")).to_be_visible()
    # Simulate a restored tab. No navigation, pull-to-refresh or reload.
    state.update(stamp=initial + 153, interval=600, offline=False)
    with page.expect_response(lambda r: r.url.endswith("/next-sailings") and r.ok):
        page.evaluate(
            "window.dispatchEvent(new PageTransitionEvent('pageshow',{persisted:true}))"
        )
        page.clock.run_for(10)
    expect(warning).to_be_hidden()
    expect(card).to_have_attribute("open", "")
    expect(card).to_be_visible()
    expect(card.locator(".space-times")).to_be_visible()
    # A minute into an advertised ten-minute idle interval is still fresh.
    page.clock.fast_forward(61_000)
    expect(warning).to_be_hidden()
    context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8773")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        for view in ["/", "/drive-on"]:
            check(browser, args.base.rstrip("/"), view)
        browser.close()
    print("Mobile board and timetable polled, expired and recovered in place.")


if __name__ == "__main__":
    main()
