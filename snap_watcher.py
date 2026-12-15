"""
Eurostar Snap watcher
Opens snap.eurostar.com, enters your route, opens the calendar and checks whether
your travel date is selectable (greyed-out = no Snap tickets). When the date becomes
selectable it sends a push notification via the free ntfy app.

Usage:
  python3 snap_watcher.py --test    # send a test notification to your phone
  python3 snap_watcher.py --debug   # one check with visible browser + debug files
  python3 snap_watcher.py --once    # one check, invisible browser
  python3 snap_watcher.py           # keep checking every CHECK_EVERY_MIN minutes
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

# ---------- SETTINGS: change these ----------
URL = "https://snap.eurostar.com/nl-nl"
ORIGIN = "Rotterdam"
DESTINATION = "Parijs"            # what gets typed into the "Naar" field
ORIGIN_MATCH = "rotterdam"        # used to check the route direction on the page
DEST_MATCH = "paris"
# One or more dates (YYYY-MM-DD), separated by commas, e.g. "2026-12-20,2026-12-22"
TRAVEL_DATE = os.environ.get("TRAVEL_DATE") or "2026-12-20"
NTFY_TOPIC = os.environ.get("NTFY_TOPIC") or "longname1324bye"   # must match your ntfy app
CHECK_EVERY_MIN = 10
# --------------------------------------------

TRAVEL_DATES = [x for x in re.split(r"[,\s]+", TRAVEL_DATE) if x]
MONTHS_NL = ["januari", "februari", "maart", "april", "mei", "juni", "juli",
             "augustus", "september", "oktober", "november", "december"]
STATE_FILE = Path(__file__).with_name("snap_state.json")


def notify(title, message):
    req = urllib.request.Request(
        f"https://ntfy.sh/{NTFY_TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": title, "Click": URL, "Priority": "high"},
    )
    urllib.request.urlopen(req, timeout=15)


def load_state():
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {"available": False}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state))


def accept_cookies(page):
    """Dismiss the cookie pop-up (Didomi). Declines cookies if possible."""
    try:
        page.wait_for_selector("#didomi-host [role=dialog]", timeout=8000)
    except Exception:
        return  # no pop-up appeared
    selectors = [
        "#didomi-notice-disagree-button",
        "#didomi-notice-agree-button",
    ]
    for sel in selectors:
        try:
            page.locator(sel).first.click(timeout=2000)
            page.wait_for_timeout(800)
            return
        except Exception:
            continue
    for name in [r"weiger", r"alleen noodzakelijk", r"akkoord", r"accepteer", r"accept", r"sluiten"]:
        try:
            page.locator("#didomi-host").get_by_role(
                "button", name=re.compile(name, re.I)).first.click(timeout=1500)
            page.wait_for_timeout(800)
            return
        except Exception:
            continue
    # last resort: hide the pop-up so it can't block clicks
    page.add_style_tag(content="#didomi-host{display:none !important}")


def fill_station(page, field_name, value):
    field = page.locator(f"input[name={field_name}]")
    field.click(timeout=5000)
    field.fill(value)
    page.wait_for_timeout(1000)
    try:
        page.get_by_role("option").first.click(timeout=3000)
    except Exception:
        field.press("Enter")
    page.wait_for_timeout(500)


def ensure_direction(page):
    o = page.locator("input[name=origin]").input_value().lower()
    d = page.locator("input[name=destination]").input_value().lower()
    print(f"Route on page: '{o}' -> '{d}'")
    if ORIGIN_MATCH in d and DEST_MATCH in o:
        print("Route is reversed, swapping...")
        page.locator("button:has([aria-label*='Wissel'])").first.click(timeout=3000)
        page.wait_for_timeout(500)


def dump_page_info(page):
    try:
        page.screenshot(path="debug.png", full_page=True)
        try:
            snap = page.locator("body").aria_snapshot()
        except Exception as e:
            snap = f"(no aria snapshot: {e})"
        Path("debug_inputs.txt").write_text(snap, encoding="utf-8")
        print("Saved debug.png and debug_inputs.txt")
    except Exception as e:
        print("Could not save debug info:", e)


def check(page, debug=False):
    """Returns True if the travel date is selectable in the calendar."""
    try:
        page.goto(URL, wait_until="networkidle")
        accept_cookies(page)
        fill_station(page, "origin", ORIGIN)
        fill_station(page, "destination", DESTINATION)
        ensure_direction(page)
        page.locator("button[aria-label*='Kalender openen']").first.click(timeout=5000)
        page.wait_for_timeout(1500)

        enabled = []
        for b in page.locator("[role=grid] button").all():
            if b.is_enabled():
                enabled.append(b.get_attribute("aria-label") or b.inner_text())
        print("Dates with Snap tickets right now:", enabled if enabled else "none")

        found = []
        for ds in TRAVEL_DATES:
            d = date.fromisoformat(ds)
            rx = re.compile(rf"\b{d.day} {MONTHS_NL[d.month - 1]} {d.year}")
            btn = page.get_by_role("button", name=rx)
            if btn.count() == 0:
                print(f"{ds}: not shown in the calendar yet.")
            elif btn.first.is_enabled():
                found.append(ds)
        if debug:
            page.screenshot(path="debug.png", full_page=True)
            print("Saved debug.png")
        return found
    except Exception:
        dump_page_info(page)
        raise


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--test", action="store_true")
    args = ap.parse_args()

    if args.test:
        notify("Snap watcher test", "If you can read this, notifications work.")
        print("Test notification sent. Check your phone.")
        return

    while True:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=not args.debug,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                ctx = browser.new_context(
                    locale="nl-NL",
                    timezone_id="Europe/Amsterdam",
                    viewport={"width": 1280, "height": 900},
                    user_agent=("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
                )
                page = ctx.new_page()
                available = check(page, debug=args.debug)
                browser.close()
            state = load_state()
            print(f"[{stamp}] watching {TRAVEL_DATES} -> available: {available if available else 'none'}")
            on_github = bool(os.environ.get("GITHUB_ACTIONS"))
            new = [d for d in available if d not in state.get("dates", [])]
            if available and (on_github or new):
                Path("found.txt").write_text("found")
                notify("Snap tickets available!",
                       f"{ORIGIN} -> {DESTINATION}: {', '.join(available)} now selectable. Tap to open.")
            save_state({"dates": available})
        except Exception as e:
            print(f"[{stamp}] check failed:", file=sys.stderr)
            print("\n".join(str(e).splitlines()[:6]), file=sys.stderr)
            if args.debug:
                raise
            if args.once:
                sys.exit(1)
        if args.once or args.debug:
            break
        time.sleep(CHECK_EVERY_MIN * 60)


if __name__ == "__main__":
    main()
