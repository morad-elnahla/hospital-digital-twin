"""Measure packaged Chromium navigation with an isolated copy of a built QA database."""
import json
import secrets
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app


def main():
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp)/"runtime"
        runtime.mkdir()
        shutil.copy2(ROOT/"runtime/hdt.sqlite",runtime/"hdt.sqlite")
        server = app.make_server(ROOT/"data",0,runtime=runtime,policy_dir=Path(tmp)/"policies")
        password = secrets.token_urlsafe(24)
        app.Handler.app.auth.rotate_manager(password)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch()
                page = browser.new_page()
                page.add_init_script("localStorage.setItem('lang','en')")
                origin = f"http://127.0.0.1:{server.server_address[1]}"
                page.goto(origin+"/#/overview")
                page.locator("[autocomplete=username]").fill("manager")
                page.locator("[autocomplete=current-password]").fill(password)
                page.locator("[autocomplete=current-password]").press("Enter")
                page.locator("main h3").first.wait_for(timeout=90000)
                for name, endpoint in (("capacity","capacity"),("overview","overview")):
                    start = time.perf_counter()
                    observed = []
                    def record(response):
                        if "/api/"+endpoint in response.url:
                            observed.append(response.status)
                    page.on("response",record)
                    page.evaluate("(name) => location.hash = '#/' + name",name)
                    page.wait_for_url("**/#/"+name)
                    heading = "Overview" if name == "overview" else "Beds"
                    page.locator("main h1").filter(has_text=heading).wait_for()
                    page.locator("main h3").first.wait_for()
                    page.remove_listener("response",record)
                    print(json.dumps({"route":name,"ms":round((time.perf_counter()-start)*1000),
                                      "api_responses":observed}),flush=True)
                start = time.perf_counter()
                with page.expect_response(lambda r: "/api/overview" in r.url and "2026-10-16" in r.url,timeout=90000) as change:
                    page.locator("header input[type=datetime-local]").fill("2026-10-16T08:00")
                change.value.finished()
                print(json.dumps({"change_replay_hour_ms":round((time.perf_counter()-start)*1000),
                                  "http":change.value.status}),flush=True)
                browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)

if __name__=="__main__":
    main()
