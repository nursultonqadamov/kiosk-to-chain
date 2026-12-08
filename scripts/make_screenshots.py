"""Re-create docs/screenshots/*.png.

Optional developer tool (not needed to run the game):
    pip install playwright && playwright install chromium
    python scripts/make_screenshots.py

It starts the server on a throw-away database, plays through the screens with a real
browser (an empty start, a first order, an error, then a scripted demo game) and saves
desktop and mobile shots.
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"
PORT = 8765
BASE = f"http://127.0.0.1:{PORT}"


def manage(env, *args):
    subprocess.run([sys.executable, str(ROOT / "manage.py"), *args], env=env, check=True,
                   stdout=subprocess.DEVNULL)


def wait_for_server():
    for _ in range(60):
        try:
            urllib.request.urlopen(BASE + "/", timeout=1)
            return
        except Exception:
            time.sleep(0.5)
    raise RuntimeError("server did not start")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    data_dir = tempfile.mkdtemp(prefix="kiosk-shots-")
    env = dict(os.environ, SHOP_DATA_DIR=data_dir)
    manage(env, "migrate", "-v0")
    manage(env, "seed_game")
    server = subprocess.Popen([sys.executable, str(ROOT / "manage.py"), "runserver", str(PORT), "--noreload"],
                              env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        wait_for_server()
        with sync_playwright() as p:
            browser = p.chromium.launch()
            desktop = browser.new_context(viewport={"width": 1366, "height": 900}, locale="ru-RU")
            mobile = browser.new_context(viewport={"width": 390, "height": 844}, locale="ru-RU", is_mobile=True,
                                         has_touch=True)
            page, phone = desktop.new_page(), mobile.new_page()

            def shot(pg, name, path=None, full=True):
                if path:
                    pg.goto(BASE + path)
                pg.wait_for_load_state("networkidle")
                pg.screenshot(path=str(OUT / f"{name}.png"), full_page=full)

            # --- fresh game: empty start, error, first order
            shot(page, "01-empty-start", "/")
            shot(phone, "m01-empty-start", "/")
            page.goto(BASE + "/orders/")
            page.fill("input[name^=qty_] >> nth=2", "400")      # milk x 400: far too expensive
            page.screenshot(path=str(OUT / "02-order-warning.png"), full_page=True)
            page.evaluate("document.getElementById('order-form').submit()")
            page.wait_for_load_state("networkidle")
            page.screenshot(path=str(OUT / "03-error-not-enough-money.png"), full_page=True)

            page.goto(BASE + "/orders/")
            for i, qty in enumerate(["24", "20", "16", "12", "12"]):
                page.fill(f"input[name^=qty_] >> nth={i}", qty)
            page.click("#order-submit")
            page.wait_for_load_state("networkidle")
            shot(page, "04-stocked-shelves", "/")
            page.click("text=Продать 1 >> nth=0")
            page.wait_for_load_state("networkidle")
            page.click("header .day-form button")
            page.wait_for_load_state("networkidle")
            shot(page, "05-day-closed")
            shot(phone, "m02-day-closed", "/")

            # --- scripted demo game
            manage(env, "demo_game", "--days", "70")
            shot(page, "06-dashboard-chain", "/")
            shot(page, "07-ledger", "/ledger/?type=sale")
            shot(page, "08-ledger-empty", "/ledger/?q=несуществующий")
            shot(page, "09-reports", "/reports/?range=30")
            shot(page, "10-adaptation", "/adaptation/")
            shot(page, "11-automation", "/automation/")
            shot(page, "12-network", "/network/")
            shot(page, "13-inventory", "/inventory/")
            shot(page, "14-orders", "/orders/")
            shot(phone, "m03-dashboard", "/")
            shot(phone, "m04-ledger", "/ledger/", full=False)
            shot(phone, "m05-orders", "/orders/")
            browser.close()
    finally:
        server.terminate()


if __name__ == "__main__":
    main()
