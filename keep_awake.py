#!/usr/bin/env python3
"""Keep the Streamlit apps awake by visiting them in a headless browser.

Two apps: the availability checker and the operations dashboard (bigfun-dashboard).

Streamlit Community Cloud puts an app to sleep after 12 hours without a visitor.
A visitor means a real browser session: the page loads and the Streamlit
websocket stays open for a few seconds. A plain HTTP GET (curl, UptimeRobot,
the old GitHub Actions cron) gets Streamlit's shell page with a 200 whether the
app is awake or asleep, and never resets the timer. That is why none of those
ever worked.

    python keep_awake.py                  visit both apps, one log line each
    python keep_awake.py --app dashboard  visit one app
    python keep_awake.py --open           the checker only, then open it in the browser
                                          (the Stream Deck button; add --app to open another)

Exit 0 when every app rendered, 1 when one did not, 2 when Playwright
is not installed in the venv (pip install playwright; playwright install chromium).

Run every four hours by launchd (com.bigfundj.checker-keepawake.plist, a
StartCalendarInterval job, which fires once on wake if a slot was missed while
the Mac slept; a StartInterval job would skip it) and from the Stream Deck
through wake_checker.scpt. After two failures in a row it emails Paul at
love2tap.com (the nurture sender's SMTP login, smtp_credentials.json), trying again on each later
failure until one goes through (offline, the send fails), and on the next
success emails that the app is back up and clears the count.
"""
import argparse
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

# name: (url, text that shows once the app has rendered, failure-count file)
APPS = {
    "checker": ("https://dj-availability-checker.streamlit.app", "Check Date",       # the first tab's label
                Path.home() / ".checker-keepawake-failures"),
    "dashboard": ("https://bigfun-dashboard.streamlit.app", "Big Fun DJ Operations",  # the page title
                  Path.home() / ".dashboard-keepawake-failures"),
}
LABELS = {"checker": "Availability checker", "dashboard": "Operations dashboard"}
WAKE_BUTTON_TEXT = "get this app back up"   # Streamlit's sleep notice: "Yes, get this app back up!"
APP_FRAME = "iframe[title='streamlitApp']"
RENDER_TIMEOUT_MS = 180_000                  # a wake-up takes 1 to 3 minutes
ALERT_AFTER = 2
ALERT_FROM = "paul@bigfundj.com"
# Not paul@bigfundj.com: iPage keeps bigfundj.com mail it sends in its own mailbox,
# so it never reaches Fastmail (tested 2026-12-17). love2tap.com goes to Fastmail.
ALERT_TO = "paul@love2tap.com"
SMTP_CREDS = Path(__file__).resolve().parent / "smtp_credentials.json"
LOG = "~/Library/Logs/bigfun/checker-keepawake.log"


def stamp():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def visit(url, rendered_text, headless=True):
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
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)

            wake = page.get_by_text(WAKE_BUTTON_TEXT, exact=False).first
            try:
                wake.wait_for(timeout=8_000)
                wake.click()
                woke = True
            except Exception:
                pass  # no sleep notice: the app is awake

            app = page.frame_locator(APP_FRAME)
            try:
                app.get_by_text(rendered_text, exact=False).first.wait_for(timeout=RENDER_TIMEOUT_MS)
            except Exception:
                # Record what the outer page offered, so a renamed wake button shows up in the log.
                buttons = [b.strip() for b in page.locator("button").all_inner_texts() if b.strip()]
                return False, woke, time.time() - t0, buttons
            time.sleep(5)  # hold the websocket open so the visit counts
        finally:
            browser.close()
    return True, woke, time.time() - t0, []


def send_mail(subject, body):
    """Plain-text email to Paul. Raises on any failure."""
    import json
    import smtplib
    from email.mime.text import MIMEText

    creds = json.loads(SMTP_CREDS.read_text())
    msg = MIMEText(body, "plain")
    msg["From"], msg["To"] = ALERT_FROM, ALERT_TO
    msg["Subject"] = subject
    with smtplib.SMTP_SSL(creds["host"], creds.get("port", 465), timeout=30) as server:
        server.login(creds["username"], creds["password"])
        server.sendmail(ALERT_FROM, [ALERT_TO], msg.as_string())


def alert(name, message, count):
    url = APPS[name][0]
    body = (f"The keep-awake visit to the {LABELS[name].lower()} has failed {count} times in a row.\n"
            f"Last failure: {message}\n\n"
            f"Open {url} and see what it shows.\n\n"
            "If it sits on \"waking up\" or \"taking longer than normal\", the app is failing to start. "
            "Sign in at https://share.streamlit.io, open Manage app (bottom right of the app) and read the log.\n\n"
            "If the page loads fine, the problem is on the Mac side (no internet, or the visit itself). "
            f"Log on the Mac: {LOG}\n")
    try:
        send_mail(f"{LABELS[name]} is DOWN", body)
        return True
    except Exception as e:  # noqa: BLE001 - the alert is best effort; retried on the next failure
        print(f"{stamp()} alert not sent: {type(e).__name__}: {e}")
        return False


def all_clear(name, seconds):
    """After an alert went out, say the app is back. Best effort, one try."""
    try:
        send_mail(f"{LABELS[name]} is back up",
                  f"The {LABELS[name].lower()} loaded again at {stamp()} (rendered in {seconds:.0f}s).\n"
                  f"{APPS[name][0]}\n")
        print(f"{stamp()} {name}: back-up email sent")
    except Exception as e:  # noqa: BLE001
        print(f"{stamp()} back-up email not sent: {type(e).__name__}: {e}")


def record_failure(name, message):
    fail_file = APPS[name][2]
    # File holds "<count>" or "<count> alerted"; retry the alert until one is sent.
    parts = fail_file.read_text().split() if fail_file.exists() else []
    count = (int(parts[0]) if parts else 0) + 1
    alerted = "alerted" in parts
    if count >= ALERT_AFTER and not alerted and alert(name, message, count):
        alerted = True
        print(f"{stamp()} {name}: alert emailed after {count} failures in a row")
    fail_file.write_text(f"{count} alerted" if alerted else str(count))


def check(name, open_after, headless):
    url, rendered_text, fail_file = APPS[name]
    try:
        rendered, woke, seconds, buttons = visit(url, rendered_text, headless=headless)
    except Exception as e:  # noqa: BLE001 - one line in the log, non-zero exit
        print(f"{stamp()} {name}: FAILED: {type(e).__name__}: {str(e).splitlines()[0] if str(e) else ''}")
        record_failure(name, f"The visit crashed: {type(e).__name__}.")
        return 1

    if not rendered:
        print(f"{stamp()} {name}: FAILED: app never rendered in {seconds:.0f}s; page buttons: {buttons or 'none'}")
        record_failure(name, "The app never rendered within 3 minutes.")
        return 1

    was_alerted = fail_file.exists() and "alerted" in fail_file.read_text().split()
    fail_file.unlink(missing_ok=True)
    if was_alerted:
        all_clear(name, seconds)
    print(f"{stamp()} {name}: {'woke' if woke else 'awake'}, rendered in {seconds:.0f}s{' (button, opened)' if open_after else ''}")
    if open_after:
        subprocess.run(["/usr/bin/open", url], check=False)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--app", choices=sorted(APPS), help="visit one app (default: all; with --open: checker)")
    ap.add_argument("--open", action="store_true", help="open the live app in the browser once it has rendered")
    ap.add_argument("--show", action="store_true", help="run with a visible browser window (for a look at what it sees)")
    args = ap.parse_args(argv)

    names = [args.app] if args.app else (["checker"] if args.open else list(APPS))

    try:
        import playwright  # noqa: F401
    except ImportError:
        print(f"{stamp()} FAILED: playwright is not installed in this venv")
        for name in names:
            record_failure(name, "Playwright is not installed in the checker venv.")
        return 2

    results = [check(name, args.open, headless=not args.show) for name in names]
    return max(results)


if __name__ == "__main__":
    sys.exit(main())
