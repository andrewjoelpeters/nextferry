"""Run against a disposable Play-enabled Android emulator and local Wrangler 4.

Build the site, start wrangler dev --local --port 8789 with fresh persistence,
and open Chrome on the emulator. With adb on PATH run:

    uv run --with playwright python -m scripts.check_android_arrival_alert emulator-5554

Allow Chrome and the site to show notifications when prompted. Pass
--screenshots DIR to capture the sailing, picker and Android notification shade.
The local R2 explorer bridges the collector's S3 calls to Wrangler's test bucket.
"""

import argparse
import io
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import quote

import requests
from playwright.sync_api import sync_playwright

from backend.arrival_alerts import dispatch, public_key, signing_key
from backend.collector import _artifact_body, collect_once
from backend.database import init_db
from backend.replay import PT, activate_replay
from tests.scenarios import scenario_en_route_delayed

BASE = "http://localhost:8789"
OBJECTS = BASE + "/cdn-cgi/local/explorer/api/r2/buckets/nextferry-live/objects"


class LocalBucket:
    def get_paginator(self, operation):
        assert operation == "list_objects_v2"
        return self

    def paginate(self, *, Prefix, **kwargs):
        response = requests.get(OBJECTS, params={"prefix": Prefix}, timeout=5)
        response.raise_for_status()
        rows = response.json()["result"]
        return [{"Contents": [{"Key": r["key"], "Size": r["size"]} for r in rows]}]

    def get_object(self, *, Key, **kwargs):
        response = requests.get(OBJECTS + "/" + quote(Key, safe=""), timeout=5)
        response.raise_for_status()
        return {
            "ETag": response.headers.get("etag"),
            "Body": io.BytesIO(response.content),
        }

    def put_object(self, *, Key, Body, **kwargs):
        response = requests.put(
            OBJECTS + "/" + quote(Key, safe=""),
            data=Body,
            headers={"content-type": "application/octet-stream"},
            timeout=5,
        )
        response.raise_for_status()


def run(serial, folder, screenshots):
    if not re.fullmatch(r"emulator-\d+", serial):
        raise ValueError("Use a disposable Android emulator")

    def adb(*args):
        return subprocess.check_output(["adb", "-s", serial, *args])

    def capture(name):
        if screenshots:
            screenshots.mkdir(exist_ok=True, parents=True)
            (screenshots / name).write_bytes(adb("exec-out", "screencap", "-p"))

    os.environ["RAILWAY_VOLUME_MOUNT_PATH"] = str(folder)
    init_db()
    key = signing_key()
    bucket = LocalBucket()
    publisher = SimpleNamespace(client=bucket, prefix="live", bucket="nextferry-live")
    raw = scenario_en_route_delayed()
    now = datetime.now(PT)
    shift = int(
        now.timestamp() - datetime.fromisoformat(raw["captured_at"]).timestamp()
    )
    raw = json.loads(
        re.sub(
            r"(/Date\()(\d+)",
            lambda m: m[1] + str(int(m[2]) + 1000 * shift),
            json.dumps(raw),
        )
    )
    path = folder / "scenario.json"

    def snapshot():
        raw["captured_at"] = datetime.now(PT).isoformat()
        path.write_text(json.dumps(raw))
        activate_replay(str(path))
        return collect_once(persist_history=False)

    artifacts = snapshot()
    meta = artifacts["meta.json"]
    meta["push_key"] = public_key(key)
    for name, content in artifacts.items():
        bucket.put_object(Key="live/" + name, Body=_artifact_body(content))
    trip = next(t for t, row in meta["alert_trips"].items() if row["eta"])
    adb("reverse", "tcp:8789", "tcp:8789")
    adb("forward", "tcp:9339", "localabstract:chrome_devtools_remote")
    with sync_playwright() as driver:
        browser = driver.chromium.connect_over_cdp("http://127.0.0.1:9339")
        page = browser.contexts[0].new_page()
        page.goto(BASE, wait_until="domcontentloaded")
        page.evaluate("""async () => {
          const registration = await navigator.serviceWorker.ready;
          for (const notification of await registration.getNotifications()) notification.close();
        }""")
        row = page.locator(f'details[data-trip="{trip}"]:visible')
        row.locator("summary").click()
        page.wait_for_timeout(400)
        capture("01-sailing.png")
        bell = row.get_by_role("button", name="Set arrival alert")
        edit = row.get_by_role("button", name="Edit arrival alert")
        bell.click()
        picker = page.get_by_role("dialog")
        picker.wait_for()
        page.wait_for_timeout(400)
        capture("02-picker.png")
        picker.get_by_role("button", name="Set alert").click()
        edit.wait_for(timeout=90000)
        edit.click()
        picker.locator("input").fill("8")
        picker.get_by_role("button", name="Update alert").click()
        picker.wait_for(state="detached")
        edit.click()
        assert picker.locator("input").input_value() == "8"
        picker.get_by_role("button", name="Remove alert").click()
        bell.click()
        picker.get_by_role("button", name="Set alert").click()
        edit.wait_for()
        page.reload(wait_until="domcontentloaded")
        row.locator("summary").click()
        edit.wait_for()
        page.close()
    adb("shell", "input", "keyevent", "223")
    for _ in range(20):
        if b"mWakefulness=Asleep" in adb("shell", "dumpsys", "power"):
            break
        time.sleep(0.25)
    else:
        raise AssertionError("Emulator did not go to sleep")
    eta = datetime.now(PT)
    raw["vessels"][0]["Eta"] = f"/Date({int((eta.timestamp() + 240) * 1000)}{eta:%z})/"
    meta = snapshot()["meta.json"]

    def records():
        return bucket.paginate(Prefix=f"private-alerts/live/{trip}/")[0]["Contents"]

    assert sum(r["Size"] > 0 for r in records()) == 1
    dispatch(publisher, key, meta, time.time)
    assert all(r["Size"] == 0 for r in records())
    dispatch(publisher, key, meta, time.time)
    for _ in range(30):
        if b"android.title=String (Walla Walla approaching Bainbridge Island)" in adb(
            "shell", "dumpsys", "notification", "--noredact"
        ):
            break
        time.sleep(1)
    else:
        raise AssertionError("Android did not display the push")
    adb("shell", "input", "keyevent", "224")
    adb("shell", "cmd", "statusbar", "expand-notifications")
    adb("shell", "uiautomator", "dump", "/sdcard/arrival-screen.xml")
    assert b"Expected at the dock in about 4 min." in adb(
        "shell", "cat", "/sdcard/arrival-screen.xml"
    )
    capture("03-delivered.png")
    print(
        "Verified registration, update, cancellation, reload and closed-tab Android delivery."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as folder:
        run(args.serial, Path(folder), args.screenshots)
