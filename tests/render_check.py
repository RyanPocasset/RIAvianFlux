"""Render the built site headlessly (desktop light, desktop dark, phone), work the species search and the guild
picker, and report console errors.

    python tests/render_check.py _site out_dir            # a site with weekly data
    python tests/render_check.py _site out_dir --empty    # the page before the first bird data
"""
import functools
import http.server
import pathlib
import sys
import threading

from playwright.sync_api import sync_playwright


def main(site, out, empty=False):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    handler = functools.partial(Quiet, directory=site)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    errors, checks = [], []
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
            if empty:
                pg.wait_for_selector("#tiles .tile", timeout=15000)
                pg.select_option("#guild", "tidal_marsh")
                checks.append(f"{name}: search disabled {pg.is_disabled('#find')}, {pg.locator('#guild option').count()} "
                              f"guild options; tidal marsh -> '{pg.inner_text('#map-caption')[:80]}'")
                pg.screenshot(path=str(out / f"{name}_empty.png"), full_page=True)
                ctx.close()
                continue
            pg.wait_for_selector("#species-table table", timeout=15000)
            pg.screenshot(path=str(out / f"{name}_top.png"), full_page=False)
            pg.click("#habitat-table tr.click >> nth=0")                   # open a habitat's movers
            # species search: alpha code, then pick with Enter
            pg.click("#find")
            pg.wait_for_selector("#find-list li[data-i]", timeout=5000)     # focus shows the most widespread
            pg.fill("#find", "sals")
            pg.wait_for_timeout(200)
            first = pg.locator("#find-list li[data-i] .nm").first.inner_text()
            pg.locator("#map-sec").screenshot(path=str(out / f"{name}_search.png"))
            pg.keyboard.press("Enter")
            pg.wait_for_timeout(500)
            checks.append(f"{name}: 'sals' -> {first}; box now '{pg.input_value('#find')}'; "
                          f"caption '{pg.inner_text('#map-caption')[:60]}'; url {pg.url.split('?')[1]}")
            pg.locator("#map-sec").screenshot(path=str(out / f"{name}_species.png"))
            pg.fill("#find", "salt spar")
            pg.wait_for_timeout(150)
            checks.append(f"{name}: 'salt spar' -> {pg.locator('#find-list li[data-i] .nm').first.inner_text()}")
            pg.keyboard.press("Escape")
            # guild picker
            pg.select_option("#guild", "waterfowl")
            pg.wait_for_timeout(600)
            n_rows = pg.locator("#species-table tbody tr").count()
            checks.append(f"{name}: guild waterfowl -> caption '{pg.inner_text('#map-caption')[:70]}'; "
                          f"species list {n_rows} rows; guild panel shown {pg.is_visible('#guild-panel')}")
            pg.locator("#map-sec").screenshot(path=str(out / f"{name}_guild.png"))
            pg.screenshot(path=str(out / f"{name}_full.png"), full_page=True)
            pg.click("#guild-panel tr.click >> nth=0")                     # a species in the guild
            pg.wait_for_timeout(400)
            checks.append(f"{name}: guild member -> caption '{pg.inner_text('#map-caption')[:50]}'")
            pg.click("#map-caption [data-act=guild]")                     # back to the guild
            pg.wait_for_timeout(300)
            pg.select_option("#week", index=1)
            pg.wait_for_timeout(600)
            checks.append(f"{name}: week 2 keeps guild {pg.input_value('#guild')!r}")
            ctx.close()
        b.close()
    srv.shutdown()
    print("\n".join(checks))
    print("\n".join(errors) if errors else "no console errors")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], "--empty" in sys.argv[3:])
