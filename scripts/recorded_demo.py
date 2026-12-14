"""Serve the curated recording viewer on loopback, without gameplay routes."""

import argparse
import json
import webbrowser
from urllib.parse import urlsplit

try:
    from . import frontend, game
except ImportError:
    import frontend
    import game


ASSETS = {
    "/": ("demo.html", "text/html; charset=utf-8"),
    "/demo.js": ("demo.js", "text/javascript; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/playback.css": ("playback.css", "text/css; charset=utf-8"),
    "/workstation.css": ("workstation.css", "text/css; charset=utf-8"),
    "/training.js": ("training.js", "text/javascript; charset=utf-8"),
    "/audio.js": ("audio.js", "text/javascript; charset=utf-8"),
    "/execution-graph.js": ("execution-graph.js", "text/javascript; charset=utf-8"),
    "/playback.js": ("playback.js", "text/javascript; charset=utf-8"),
}


def curated_recordings():
    reader = frontend.FrontendApp(recordings_index_path=frontend.CURATED_RECORDINGS_INDEX)
    rows = []
    for row in reader.recordings():
        if not row["curated_demo"]:
            continue
        capture = reader.recording(row["recording_id"])
        if capture["provenance"] != "VERIFIED_NATIVE_QNX":
            continue
        rows.append({
            "title": game.load_puzzle(row["puzzle_id"])["title"],
            "capture": capture,
        })
    return rows


class RecordedDemo:
    def __init__(self):
        self.recordings = json.dumps({"recordings": curated_recordings()}).encode("utf-8")

    def handle_get(self, path):
        path = urlsplit(path).path
        if path == "/recordings.json":
            return 200, "application/json; charset=utf-8", self.recordings
        if path in ASSETS:
            name, mime = ASSETS[path]
            return 200, mime, (frontend.WEB_ROOT / name).read_bytes()
        raise frontend.FrontendError("This route is unavailable in the recorded demo.", 404)

    def handle_post(self, path, body):
        raise frontend.FrontendError("The recorded demo is read-only.", 405)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, choices=range(65536), metavar="0-65535")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args(argv)
    try:
        with frontend.create_server(RecordedDemo(), port=args.port) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print(f"KERNEL PANIC recorded demonstration: {url}", flush=True)
            print("Historical playback only. Press Ctrl+C to close.", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except OSError:
        print("Could not start the demo. Check the source extraction and try an unused port.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
