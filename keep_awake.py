#!/usr/bin/env python3
"""Keep the Streamlit availability checker awake by visiting it in a headless browser.

Streamlit Community Cloud puts an app to sleep after 12 hours without a visitor.
A visitor means a real browser session: the page loads and the Streamlit
websocket stays open for a few seconds. A plain HTTP GET (curl, UptimeRobot,
the old GitHub Actions cron) gets Streamlit's shell page with a 200 whether the
app is awake or asleep, and never resets the timer. That is why none of those
ever worked.

    python keep_awake.py            one visit, one log line
    python keep_awake.py --open     same, then open the live app in the browser

Exit 0 when the Check Date tab rendered, 1 when it did not, 2 when Playwright
is not installed in the venv (pip install playwright; playwright install chromium).

Run every four hours by launchd (com.bigfundj.checker-keepawake.plist, a
StartCalendarInterval job, which fires once on wake if a slot was missed while
the Mac slept; a StartInterval job would skip it) and from the Stream Deck
through wake_checker.scpt. After two failures in a row it pushes one Apple
Reminder to the BIG FUN list, and clears the count on the next success.
"""
import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

URL = "https://dj-availability-checker.streamlit.app"
WAKE_BUTTON_TEXT = "get this app back up"   # Streamlit's sleep notice: "Yes, get this app back up!"
APP_FRAME = "iframe[title='streamlitApp']"
RENDERED_TEXT = "Check Date"                 # the first tab's label
RENDER_TIMEOUT_MS = 180_000                  # a wake-up takes 1 to 3 minutes
FAIL_FILE = Path.home() / ".checker-keepawake-failures"
ALERT_AFTER = 2
REMINDERS = "/opt/homebrew/bin/reminders"


def stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def visit(headless=True):
    """Load the app, wake it if asleep, wait for the first tab.

    Returns (rendered, woke, seconds, buttons): buttons is the outer page's button
    labels when the app did not render, so a renamed wake button shows in the log.
    """
    from playwright.sync_api import sync_playwright

    t0 = time.time()
    woke = False
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()
        try:
            page.goto(URL, wait_until="domcontentloaded", timeout=60_000)

            wake = page.get_by_text(WAKE_BUTTON_TEXT, exact=False).first
            try:
                wake.wait_for(timeout=8_000)
                wake.click()
                woke = True
            except Exception:
                pass  # no sleep notice: the app is awake

            app = page.frame_locator(APP_FRAME)
            try:
                app.get_by_text(RENDERED_TEXT, exact=False).first.wait_for(timeout=RENDER_TIMEOUT_MS)
            except Exception:
                # Record what the outer page offered, so a renamed wake button shows up in the log.
                buttons = [b.strip() for b in page.locator("button").all_inner_texts() if b.strip()]
                return False, woke, time.time() - t0, buttons
            time.sleep(5)  # hold the websocket open so the visit counts
        finally:
            browser.close()
    return True, woke, time.time() - t0, []


def alert(message):
    note = f"{message} Fix: run keep_awake.py in dj-availability-checker; log in ~/Library/Logs/bigfun/checker-keepawake.log"
    try:
        subprocess.run([REMINDERS, "add", "BIG FUN", "Availability checker keep-awake is failing",
                        "--priority", "high", "--notes", note],
                       check=True, capture_output=True, text=True, timeout=30)
        return True
    except Exception as e:  # noqa: BLE001 - the alert is best effort
        print(f"{stamp()} alert not sent: {e}")
        return False


def record_failure(message):
    count = int(FAIL_FILE.read_text().strip() or 0) + 1 if FAIL_FILE.exists() else 1
    FAIL_FILE.write_text(str(count))
    if count == ALERT_AFTER and alert(message):
        print(f"{stamp()} reminder pushed after {count} failures in a row")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--open", action="store_true", help="open the live app in the browser once it has rendered")
    ap.add_argument("--show", action="store_true", help="run with a visible browser window (for a look at what it sees)")
    args = ap.parse_args(argv)

    try:
        import playwright  # noqa: F401
    except ImportError:
        print(f"{stamp()} FAILED: playwright is not installed in this venv")
        record_failure("Playwright is not installed in the checker venv.")
        return 2

    try:
        rendered, woke, seconds, buttons = visit(headless=not args.show)
    except Exception as e:  # noqa: BLE001 - one line in the log, non-zero exit
        print(f"{stamp()} FAILED: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}")
        record_failure(f"The visit crashed: {type(e).__name__}.")
        return 1

    if not rendered:
        print(f"{stamp()} FAILED: app never rendered in {seconds:.0f}s; page buttons: {buttons or 'none'}")
        record_failure("The app never rendered within 3 minutes.")
        return 1

    FAIL_FILE.unlink(missing_ok=True)
    print(f"{stamp()} {'woke' if woke else 'awake'}, rendered in {seconds:.0f}s{' (button, opened)' if args.open else ''}")
    if args.open:
        subprocess.run(["/usr/bin/open", URL], check=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
