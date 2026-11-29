# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright>=1.50,<2"]
# ///
"""Check the generated offline preview in desktop Chrome at a phone viewport."""

import argparse
import re
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("preview", type=Path)
    parser.add_argument("--screenshot", type=Path)
    args = parser.parse_args()
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 390, "height": 844}, offline=True)
        page.goto(args.preview.resolve().as_uri())
        for scenario, selector, label in [
            ("Late boat · archived observations", ".space-trend", "Last report"),
            ("Filling quickly", ".deck-forecast", "Est. full"),
            ("Little room for delay", ".deck-forecast", "Little room for delay"),
            ("Room likely", ".deck-forecast", "Room likely"),
            ("Reported full", ".deck-signal", "0"),
            ("Vessel swap", ".deck-signal", "48"),
            ("Cancelled", ".sailing-cancelled", "Cancelled"),
        ]:
            page.select_option("#replay", scenario)
            expect(page.locator("#rows " + selector).first).to_contain_text(label)
        page.select_option("#replay", "Little room for delay")
        expect(page.locator("#rows details[open] .projection").first).to_contain_text(
            "If delayed: full"
        )
        page.select_option("#replay", "Late boat · archived observations")
        historical = page.locator("#rows details[open] .space-figure").first
        expect(historical).to_contain_text("1 reported")
        expect(historical).not_to_contain_text("1 left")
        for scenario in ("Cancelled", "Display suppressed"):
            page.select_option("#replay", scenario)
            expect(page.locator("#rows details")).to_have_count(0)
        for scenario, label in [
            ("Reported full", "0 spaces left"),
            ("Filling quickly", "12 spaces left"),
        ]:
            page.select_option("#replay", scenario)
            card = page.locator("#rows details[open]").first
            mark = card.locator("summary .deck-signal")
            expect(mark).to_have_text(label)
            expect(mark).to_have_accessible_name(label)
            assert card.inner_text().count(label) == 1
            expect(card.locator(".space-trend")).to_have_text(
                re.compile(r"^Reported at \d")
            )
            expect(page.locator(".deck-key")).to_be_visible()
        page.select_option("#replay", "Display suppressed")
        expect(page.locator("summary .deck-signal")).to_have_count(0)
        expect(page.locator(".deck-key")).to_be_hidden()
        page.select_option("#replay", "Filling quickly")
        figure = page.locator("#rows details[open] .space-figure").first
        expect(figure.get_by_role("img")).to_be_visible()
        expect(figure.locator(".projection")).to_contain_text("Est. full")
        expect(figure).to_contain_text("2.4 spaces/min")
        expect(figure).to_contain_text("Departure 3:00 PM")
        expect(figure).to_contain_text("before the tollbooth")
        if args.screenshot:
            page.screenshot(path=args.screenshot)
        page.locator(".dates button").nth(2).click()
        expect(page.locator("#rows details")).to_have_count(0)
        page.select_option("#route", "8")
        expect(page.locator(".srow").nth(4)).to_be_visible()
        assert page.locator(".srow").count() > 3
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.get_by_role("button", name="Today", exact=True).click()
        page.evaluate("""() => {
            const old = live.day;
            const tomorrow = Object.keys(week).sort().find(d => d > old);
            const before = Date.parse(tomorrow + 'T02:59:59-07:00');
            if (serviceDay(before/1000) !== old || serviceDay((before+1000)/1000) !== tomorrow)
              throw Error('Incorrect Pacific service day');
            week[old] = live.today;  // The old day stays in the calendar as Yesterday.
            delete window.REPLAYS;
            Date.now = () => before + 1000;
            day = old;
            render();
        }""")
        expect(page.locator('.dates [aria-pressed="true"]')).to_have_accessible_name(
            "Today"
        )
        expect(page.locator("#rows .deck-signal")).to_have_count(0)
        assert page.locator(".srow").count() > 0
        browser.close()
    print(
        "Eight replay states, date navigation, direction changes and sailing selection passed."
    )


if __name__ == "__main__":
    main()
