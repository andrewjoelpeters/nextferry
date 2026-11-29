# /// script
# requires-python = ">=3.13"
# dependencies = ["playwright>=1.50,<2"]
# ///
"""Check the generated offline preview in desktop Chrome at a phone viewport."""

import argparse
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
        cases = {
            "Late boat · archived observations": "Current space unknown",
            "Filling quickly": "Expected full around",
            "Room likely": "Space likely at departure",
            "Reported full": "Reported full",
            "Display suppressed": "Current space unknown",
            "Vessel swap": "Forecast pending",
            "Cancelled": "Cancelled",
        }
        for scenario, heading in cases.items():
            page.select_option("#replay", scenario)
            expect(page.locator(".signal")).to_contain_text(heading)
        page.select_option("#replay", "Filling quickly")
        if args.screenshot:
            page.screenshot(path=args.screenshot)
        page.locator(".dates button").nth(2).click()
        expect(page.locator(".signal")).to_have_text("Scheduled sailing")
        page.select_option("#route", "8")
        page.locator(".srow").nth(4).click()
        expect(page.locator(".srow").nth(4)).to_have_attribute("aria-pressed", "true")
        assert page.locator(".srow").count() > 3
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        browser.close()
    print(
        "Seven replay states, date navigation, direction changes and sailing selection passed."
    )


if __name__ == "__main__":
    main()
