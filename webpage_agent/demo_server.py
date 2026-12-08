"""Tiny static server for the Green Valley Farmers Market demo site."""
import argparse
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from webpage_agent.config import DEMO_SITE_DIR


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        pass


def start_demo_server(port: int = 8000) -> tuple[ThreadingHTTPServer, str]:
    """Serve the demo site on 127.0.0.1 in a daemon thread. port=0 picks a free port."""
    handler = partial(_QuietHandler, directory=str(DEMO_SITE_DIR))
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Serve the demo farmers market site.")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    srv, url = start_demo_server(args.port)
    print(f"Demo site running at {url}  (Ctrl+C to stop)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        srv.shutdown()
