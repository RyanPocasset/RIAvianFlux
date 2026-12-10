"""Render the built site headlessly (desktop light, desktop dark, phone) and report console errors.

    python tests/render_check.py _site out_dir
"""
import functools
import http.server
import pathlib
import sys
import threading

from playwright.sync_api import sync_playwright


def main(site, out):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=site)
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
        for name, opts in {"desktop": {"viewport": {"width": 1280, "height": 900}},
                           "dark": {"viewport": {"width": 1280, "height": 900}, "color_scheme": "dark"},
                           "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2}}.items():
            ctx = b.new_context(**opts)
            pg = ctx.new_page()
            pg.on("console", lambda m, n=name: m.type in ("error", "warning") and errors.append(f"{n}: {m.text}"))
            pg.on("pageerror", lambda e, n=name: errors.append(f"{n}: {e}"))
            pg.goto(url, wait_until="networkidle")
            pg.wait_for_selector("#species-table table", timeout=15000)
            pg.screenshot(path=str(out / f"{name}_top.png"), full_page=False)
            pg.click("#habitat-table tr.click >> nth=0")                   # open a habitat's movers
            pg.click("#species-table tr.click >> nth=0")                   # pick a species: panel and map
            pg.wait_for_timeout(800)
            pg.screenshot(path=str(out / f"{name}_full.png"), full_page=True)
            pg.locator("#map-sec").screenshot(path=str(out / f"{name}_map.png"))
            pg.select_option("#week", index=1)
            pg.wait_for_timeout(600)
            ctx.close()
        b.close()
    srv.shutdown()
    print("\n".join(errors) if errors else "no console errors")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
