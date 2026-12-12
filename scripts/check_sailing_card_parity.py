# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright>=1.50,<2"]
# ///
"""Check both sailing views against the same snapshot from scripts.replay_app."""

import argparse
import re
from datetime import datetime, timedelta

from playwright.sync_api import expect, sync_playwright


def check(page, base, scenario):
    page.goto(f"{base}/?replay={scenario}")
    origin = 3 if scenario == "crossing" else 7
    terminal = page.locator(f'.terminal-card[data-origin="{origin}"]')
    expect(terminal).to_be_visible()
    board_cards = terminal.locator("details.sailing-item:not(.sailing-departed)")
    expect(board_cards).to_have_count(3)
    if scenario == "departed":
        expect(
            terminal.locator('.sailing-departed[data-vessel="Walla Walla"] summary')
        ).to_contain_text("1:10 PM")
    if scenario == "missing":
        map_feed = page.request.get(f"{base}/ferry-data?replay=missing").json()
        boat = next(v for v in map_feed if v["VesselName"] == "Walla Walla")
        assert boat["AtDock"] is False and boat["PredictedDeparture"] is None
    board = board_cards.evaluate_all("(rows) => rows.map(row => row.outerHTML)")
    for summary in board_cards.locator("summary").all():
        summary.press("Enter")
    opened = board_cards.evaluate_all("(rows) => rows.map(row => row.outerHTML)")

    terminal.locator(".full-timetable").click()
    current = page.locator(
        "#rows details.sailing-item[data-departure]:not(.sailing-departed)"
    )
    expect(page.get_by_role("button", name="Yesterday", exact=True)).to_be_visible()
    expect(current.first).to_be_visible()
    assert (
        current.evaluate_all("(rows) => rows.slice(0, 3).map(row => row.outerHTML)")
        == board
    )
    for i in range(3):
        current.nth(i).locator("summary").press("Enter")
    assert (
        current.evaluate_all("(rows) => rows.slice(0, 3).map(row => row.outerHTML)")
        == opened
    )
    assert page.locator("#rows .sailing-item").count() > 3

    page.get_by_role("button", name="Yesterday", exact=True).click()
    expect(page.locator("#rows .sailing-item").first).to_be_visible()
    expect(page.locator("#rows [data-live-space]")).to_have_count(0)
    page.locator(".dates button").nth(2).click()
    future = page.locator("#rows details").first
    future.locator("summary").press("Enter")
    labels = future.locator(".leg-timeline dt").all_text_contents()
    assert (
        len(labels) == 2
        and labels[0].startswith("Departs ")
        and labels[1].startswith("Arrives ")
    )
    assert all(
        t.startswith("Scheduled ")
        for t in future.locator(".leg-timeline dd").all_text_contents()
    )
    page.get_by_role("button", name="Today", exact=True).click()
    expect(current.first).to_be_visible()


def check_boat_at_opposite_terminal(page, base):
    page.goto(f"{base}/?replay=crossing")
    for origin, vessel, dock, destination, docked_at in [
        (12, "Puyallup", "Edmonds", "Kingston", "1:55 PM"),
        (7, "Spokane", "Bainbridge", "Seattle", "1:45 PM"),
    ]:
        terminal = page.locator(f'.terminal-card[data-origin="{origin}"]')
        if not terminal.is_visible():
            page.locator(f'.reverse-direction[data-origin="{origin}"]:visible').click()
        card = terminal.locator(f'details[data-vessel="{vessel}"]').first
        clock = card.locator(".departure-clock strong").inner_text()
        card.locator("summary").press("Enter")
        timeline = card.locator(".leg-timeline")
        expect(timeline.locator("dt")).to_have_text(
            [
                f"Docked {dock}",
                f"Departs {dock}",
                f"Arrives {destination}",
                f"Departs {destination}",
            ]
        )
        expect(timeline.locator(".observed dd").first).to_have_text(docked_at)
        expect(timeline.locator(".departure-event dd")).to_have_text(
            "Scheduled " + clock
        )


def check_map_timeline(page, base):
    panel = page.locator("#ferry-info-panel")
    for scenario, labels, times in [
        (
            "crossing",
            ["Departed Seattle", "Arrives Bainbridge"],
            ["1:15 PM", "Est. 2:20 PM"],
        ),
        (
            "filling",
            ["Docked Seattle", "Departs Seattle"],
            ["1:50 PM (10m ago)", "Scheduled 2:20 PM"],
        ),
        (
            "overdue",
            ["Docked Seattle", "Departs Seattle"],
            ["1:05 PM (55m ago)", "Est. 2:00 PM"],
        ),
        ("missing", [], []),
    ]:
        page.goto(f"{base}/map?replay={scenario}")
        marker = page.get_by_role("button", name="Walla Walla,", exact=False)
        marker.press("Enter")
        expect(panel).to_be_visible()
        expect(panel.locator("dt")).to_have_text(labels)
        expect(panel.locator("dd")).to_have_text(times)
        if labels:
            expect(panel.locator(".leg-timeline .observed")).to_have_count(1)
        expect(panel.locator("#close-panel")).to_be_focused()
        page.keyboard.press("Escape")
        expect(marker).to_be_focused()

    # The vessel is still underway. Its elapsed ETA cannot describe a future arrival.
    vessel = next(
        v
        for v in page.request.get(f"{base}/ferry-data?replay=crossing").json()
        if v["VesselName"] == "Walla Walla"
    )
    vessel["Eta"] = (
        datetime.fromisoformat(vessel["LeftDock"]) + timedelta(minutes=5)
    ).isoformat()
    page.route("**/ferry-data", lambda route: route.fulfill(json=[vessel]))
    try:
        page.goto(f"{base}/map?replay=crossing")
        page.get_by_role("button", name="Walla Walla, Underway").press("Space")
        expect(panel.locator("dt")).to_have_text(["Departed Seattle"])
        expect(panel.locator(".leg-timeline")).to_have_count(0)
    finally:
        page.unroute("**/ferry-data")


def check_space_readings(page, base):
    def age_snapshot(route):
        response = route.fetch()
        html = re.sub(
            r'data-snapshot-time="(\d+)"',
            lambda m: f'data-snapshot-time="{int(m[1]) - 3600}"',
            response.text(),
        )
        route.fulfill(response=response, body=html)

    for stale in (False, True):
        if stale:
            page.route("**/next-sailings", age_snapshot)
        try:
            for path, selector in [
                ("/?replay=filling", ".terminal-card:visible"),
                ("/drive-on?origin=7&replay=filling", "#rows"),
            ]:
                page.goto(base + path)
                card = (
                    page.locator(selector + " .sailing-item")
                    .filter(has=page.locator(".deck-signal"))
                    .first
                )
                card.locator("summary").press("Enter")
                reading = card.get_by_role("img", name="12 spaces left", exact=True)
                last_report = card.get_by_text(
                    "Last report · 12 spaces at 2:00 PM", exact=True
                )
                if stale:
                    expect(reading).to_have_count(0)
                    expect(last_report).to_be_visible()
                    expect(card.locator(".deck-forecast")).to_be_hidden()
                else:
                    expect(reading).to_be_visible()
                    expect(last_report).to_be_hidden()
                    expect(
                        card.get_by_text("Reported at 2:00 PM", exact=True)
                    ).to_be_visible()
                assert card.inner_text().count("12 spaces") == 1
        finally:
            if stale:
                page.unroute("**/next-sailings")


def check_wenatchee_history(page, base):
    page.goto(f"{base}/?replay=wenatchee")
    terminal = page.locator('.terminal-card[data-origin="3"]')
    expect(terminal.locator(".reverse-direction svg")).to_be_visible()
    for root in [terminal, page.locator("#rows")]:
        if root is not terminal:
            terminal.locator(".full-timetable").click()
        cards = root.locator('details[data-vessel="Wenatchee"]')
        for index, label in enumerate(
            [
                "Reported spaces: 177 at 10:22 PM, 160 at 10:32 PM.",
                "Reported spaces: 197 at 10:22 PM, 188 at 10:49 PM.",
            ]
        ):
            card = cards.nth(index)
            card.evaluate("el => el.open = true")
            chart = card.get_by_role("img", name=label, exact=True)
            expect(chart).to_be_visible()
            if index == 0:
                expect(chart.locator("circle")).to_have_count(2)
        expect(cards.nth(2).locator("space-history .plot")).to_have_count(0)


def check_overnight_service_day(page, base):
    overnight = '[data-departure="2026-12-02T00:55:00-08:00"]'
    morning = '[data-departure="2026-12-02T04:45:00-08:00"]'
    page.goto(f"{base}/?replay=overnight")
    terminal = page.locator('.terminal-card[data-origin="3"]')
    expect(terminal.locator(overnight)).to_be_visible()
    expect(terminal.locator(morning)).to_be_visible()
    terminal.locator(".full-timetable").click()
    expect(page.locator("#rows " + overnight)).to_be_visible()
    expect(page.locator("#rows " + morning)).to_have_count(0)

    def without_bainbridge(route):
        response = route.fetch()
        data = response.json()
        data["today"] = [trip for trip in data["today"] if trip["origin"] != 3]
        route.fulfill(response=response, json=data)

    page.route("**/live/outlook.json", without_bainbridge)
    try:
        page.goto(f"{base}/drive-on?replay=overnight&origin=3")
        expect(page.locator("#rows " + overnight)).to_be_visible()
        expect(page.locator("#rows " + morning)).to_have_count(0)
        page.get_by_role("button", name=re.compile(r"^Earlier sailings")).click()
        expect(page.locator("#rows")).to_contain_text("11:30 PM")
        page.route(
            "**/next-sailings",
            lambda route: route.fulfill(body="", content_type="text/html"),
        )
        page.goto(f"{base}/drive-on?replay=crossing&origin=3")
        expect(page.get_by_text("No published sailings for this date.")).to_be_visible()
        expect(page.locator("#rows .sailing-item")).to_have_count(0)
    finally:
        page.unroute("**/live/outlook.json")
        page.unroute("**/next-sailings")


def check_schedule_reset(page, base):
    page.goto(f"{base}/?replay=schedule-reset")
    cards = page.locator('.terminal-card[data-origin="7"] details.sailing-item')
    expect(cards).to_have_count(6)
    expect(cards.locator(".departure-clock strong")).to_have_text(
        [
            "3:40 PM",
            "4:25 PM",
            "5:10 PM",
            "Scheduled 12:00 PM",
            "Scheduled 2:10 PM",
            "Scheduled 2:55 PM",
        ]
    )
    for index in range(6):
        reminder = cards.nth(index).get_by_role("button", name="Remind me")
        expect(reminder).to_have_count(int(index < 3))
    expect(cards.get_by_text("Cancelled", exact=True)).to_have_count(3)


def check_loading_projection(page, base):
    page.goto(f"{base}/drive-on?origin=7&replay=filling")
    card = (
        page.locator('#rows details[data-vessel="Walla Walla"]')
        .filter(has=page.locator("space-history .space-time-full"))
        .first
    )
    card.locator("summary").press("Enter")
    expect(card.locator("space-history .plot")).to_be_visible()
    expect(card.locator(".space-time-departure dt")).to_have_text("Estimated departure")
    expect(card.locator(".space-time-full dt")).to_have_text("Projected full")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8765")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        for width in (320, 390, 1100):
            page = browser.new_page(
                viewport={"width": width, "height": 850}, service_workers="block"
            )
            page.set_default_timeout(7000)
            for scenario in ("crossing", "filling", "overdue", "departed", "missing"):
                check(page, args.base.rstrip("/"), scenario)
            check_wenatchee_history(page, args.base.rstrip("/"))
            check_overnight_service_day(page, args.base.rstrip("/"))
            check_boat_at_opposite_terminal(page, args.base.rstrip("/"))
            check_map_timeline(page, args.base.rstrip("/"))
            check_space_readings(page, args.base.rstrip("/"))
            check_schedule_reset(page, args.base.rstrip("/"))
            check_loading_projection(page, args.base.rstrip("/"))
            page.close()
        browser.close()
    print(
        "Sailing card HTML matched on the board and timetable, collapsed and expanded."
    )


if __name__ == "__main__":
    main()
