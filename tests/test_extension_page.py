"""page_tools.js run the way the extension runs it: chrome.scripting.executeScript from the extension's service
worker, in the ISOLATED world. Needs Microsoft Edge (Windows refuses Playwright's own unsigned Chromium, and
Google Chrome no longer loads unpacked extensions from the command line); skipped where it can't start."""
import functools
import http.server
import json
import re
import shutil
import threading
from pathlib import Path

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

EXTENSION = Path(__file__).resolve().parent.parent / "extension"

_PAGE = """<!doctype html><title>Mock</title>
<button id="create" aria-haspopup="menu" aria-label="Create">+</button>
<button id="more" aria-haspopup="menu" aria-label="More options for Feather">...</button>
<script>
  const menu = (label) => {
    const m = document.createElement("ul");
    m.setAttribute("role", "menu");
    m.style = "position:fixed;top:60px;left:10px";
    m.innerHTML = '<li><button role="menuitem">' + label + '</button></li>';
    document.body.appendChild(m);
  };
  // drawn 900 ms after the click, with nothing changing before
  document.getElementById("create").addEventListener("click", () => setTimeout(() => menu("Playlist"), 900));
  // opens on pointerdown only
  document.getElementById("more").addEventListener("pointerdown", () => menu("Add to playlist"));
</script>"""

# The function background.js callPage() runs in the page, called the same way.
_CALL = """async ([tabUrl, name, args]) => {
  const [tab] = await chrome.tabs.query({ url: tabUrl });
  const inj = { target: { tabId: tab.id }, world: "ISOLATED" };
  const [{ result: has }] = await chrome.scripting.executeScript({ ...inj, func: () => typeof window.__agent?.snapshot === "function" });
  if (!has) await chrome.scripting.executeScript({ ...inj, files: ["page_tools.js"] });
  const until = Date.now() + 20000;
  const [r] = await chrome.scripting.executeScript({ ...inj, args: [name, args, until], func: (n, a, u) => {
    if (Date.now() > u) return { __late: true };
    return typeof window.__agent?.snapshot === "function" ? window.__agent[n](...a) : { __missing: true };
  } });
  return r.result;
}"""


def _id(snapshot: str, needle: str) -> int:
    m = re.search(r"^\[(\d+)\] " + re.escape(needle), snapshot, re.M)
    assert m, f"{needle!r} not in:\n{snapshot}"
    return int(m.group(1))


@pytest.fixture
def site(tmp_path):
    (tmp_path / "index.html").write_text(_PAGE, encoding="utf-8")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join()


@pytest.fixture
def extension_call(tmp_path, site):
    ext = tmp_path / "ext"
    shutil.copytree(EXTENSION, ext, ignore=shutil.ignore_patterns("tests", "node_modules"))
    manifest = json.loads((ext / "manifest.json").read_text(encoding="utf-8"))
    manifest["host_permissions"] = ["http://127.0.0.1/*"]  # this copy only: lets the worker script the test page
    (ext / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(
                str(tmp_path / "profile"), channel="msedge", headless=True,
                args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}"])
        except PlaywrightError as e:
            pytest.skip(f"Microsoft Edge could not start here: {str(e).splitlines()[0]}")
        try:
            worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker")
            ctx.new_page().goto(site + "/")
            yield lambda name, *args: worker.evaluate(_CALL, [site + "/*", name, list(args)])
        finally:
            ctx.close()


def test_in_the_extension_a_late_menu_and_a_pointerdown_menu_are_in_the_page_read_after_the_click(extension_call):
    snap = extension_call("snapshot", 8000)["text"]
    assert extension_call("click", _id(snap, 'button "Create"')) == {"ok": True}
    after = extension_call("snapshot", 8000)["text"]  # executeScript waits for the reader's promise
    assert re.search(r'^\[1\] menuitem "Playlist"', after, re.M)
    assert extension_call("click", _id(after, 'button "More options for Feather"')) == {"ok": True}
    assert 'menuitem "Add to playlist"' in extension_call("snapshot", 8000)["text"]
