#!/usr/bin/env python3
"""Run BloodSpatial Studio locally on one ordered, calibrated rig manifest."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
from threading import Lock

from buffers import regular, track
from project import Project, bounded, require

HERE = Path(__file__).resolve().parent
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'none'; base-uri 'none'")


def shell():
    page = (HERE / "index.html").read_text()
    page = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>', "", page)
    page = page.replace("<style>/* STYLES */</style>", '<link rel="stylesheet" href="studio.css">')
    page = page.replace("<body>", '<body class="live loading">').replace("<!-- DATA -->", "null")
    return page.replace("<script>/* SCRIPT */</script>",
                        '<script src="cloud.js"></script><script src="point.js"></script>'
                        '<script src="pulse.js"></script><script src="studio.js"></script>'
                        '<script src="brush.js"></script><script src="paths.js"></script><script src="review.js"></script>'
                        '<script src="session.js"></script>').encode()


class Studio(ThreadingHTTPServer):
    request_queue_size = 32

    def __init__(self, project, port):
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.prefix = "/" + secrets.token_urlsafe(32) + "/"
        self.project = project
        self.page = shell()
        self.loaded = None
        self.summaries = {}
        self.index_lock = Lock()

    def scene(self, run):
        # Retain just one compact scene. A second tab may still read the old
        # buffer safely while another run is indexed.
        with self.index_lock:
            if self.loaded != run:
                cloud, samples, self.summaries[run] = self.project.geometry(run)
                self.geometry = cloud, samples
                self.loaded = run
            return self.geometry

    def summary(self, run):
        # A comparison should never evict the active scene or index a
        # second point cloud in memory. These small summaries are immutable.
        if hasattr(self.project, "archive"):
            return self.project.geometry(run, summary_only=True)[2]
        with self.index_lock:
            if run not in self.summaries:
                self.summaries[run] = self.project.geometry(run, summary_only=True)[2]
            return self.summaries[run]


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def log_message(self, *args):
        # Do not print capability URLs, filenames or private project details.
        pass

    def reply(self, data, mime="application/json", status=200):
        if not isinstance(data, (bytes, bytearray)):
            data = json.dumps(data, allow_nan=False, separators=(",", ":")).encode()
        self.headers_for(mime, len(data), status)
        self.wfile.write(data)

    def headers_for(self, mime, size, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()

    def dispatch(self, post):
        expected = "http://" + self.server.host
        path = self.path.partition("?")[0]
        if (self.headers.get_all("Host") != [self.server.host] or not path.startswith(self.server.prefix)
                or self.headers.get_all("Origin", [] if post else [expected]) != [expected]
                or self.headers.get("Sec-Fetch-Site", "none") not in ("same-origin", "none")
                or post and self.headers.get("X-BloodSpatial") != "Studio"):
            return self.reply({"error": "Open the local session URL printed by Studio."}, status=403)
        route = path[len(self.server.prefix):]
        try:
            if post:
                return self.mutate(route)
            return self.fetch(route)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except (ValueError, KeyError, TypeError, OSError, IndexError, OverflowError) as error:
            self.reply({"error": str(error)}, status=400)

    def do_GET(self):
        self.dispatch(False)

    def do_POST(self):
        self.dispatch(True)

    def fetch(self, route):
        project = self.server.project
        if not route:
            return self.reply(self.server.page, "text/html; charset=utf-8")
        if route in ("studio.css", "cloud.js", "point.js", "pulse.js", "studio.js", "brush.js", "paths.js", "review.js", "session.js"):
            mime = "text/css" if route.endswith(".css") else "text/javascript"
            return self.reply((HERE / route).read_bytes(), mime + "; charset=utf-8")
        if route == "state":
            return self.reply(project.state())
        if hasattr(project, "archive") and (match := re.fullmatch(r"preview/(\d+)", route)):
            return self.reply(project.archive(int(match[1])).preview(), "application/octet-stream")
        if match := re.fullmatch(r"(manifest|report|points|summary)/(\d+)", route):
            number = int(match[2])
            if match[1] == "manifest":
                return self.reply(project.source(number)[0])
            if match[1] == "report":
                report = project.report(number)
                if not hasattr(project, "archive"):
                    # Legacy jobs already need the whole cloud to open. Sample
                    # its packed display points without decoding the JSON twice.
                    from buffers import _POINT
                    from ground import estimate
                    data = self.server.scene(number)[0]
                    start = 4*len(report["views"])
                    stride = _POINT.size
                    step = max(1, (len(data)-start)//stride//24000 + 1)
                    rows = (_POINT.unpack_from(data, i) for i in range(start, len(data), stride*step))
                    report["ground"] = estimate(report, [p[:3] for p in rows if p[8] >= 3])
                return self.reply(report)
            if match[1] == "summary":
                return self.reply(self.server.summary(number))
            return self.reply(self.server.scene(number)[0], "application/octet-stream")
        if match := re.fullmatch(r"track/(\d+)/(\d+)", route):
            if hasattr(project, "archive"):
                return self.reply(project.archive(int(match[1])).point(int(match[2]))["obs"])
            return self.reply(track(self.server.scene(int(match[1]))[1], int(match[2])))
        if match := re.fullmatch(r"(samples|photo)/(\d+)/(\d+)", route):
            number = int(match[2])
            frame = bounded(int(match[3]), 0, project.count-1, "Frame")
            if match[1] == "samples":
                return self.reply(self.server.scene(number)[1][frame], "application/octet-stream")
            return self.image(project.run(number) / f"view-{frame}.jpg")
        if match := re.fullmatch(r"(images|masks)/(\d+)/(\d+)/(\d+)", route):
            frame = bounded(int(match[3]), 0, project.count-1, "Frame")
            return self.image(project.media(int(match[2]), frame, int(match[4]), match[1]))
        return self.reply({"error": "Unknown resource"}, status=404)

    def image(self, path):
        with regular(path) as stream:
            size = os.fstat(stream.fileno()).st_size
            require(0 < size <= 256 << 20, "Image exceeds 256 MiB")
            signature = stream.read(8)
            png = signature == b"\x89PNG\r\n\x1a\n"
            require(png or signature.startswith(b"\xff\xd8\xff"), "Use PNG or JPEG images")
            self.headers_for("image/png" if png else "image/jpeg", size)
            self.wfile.write(signature)
            shutil.copyfileobj(stream, self.wfile)

    def mutate(self, route):
        project = self.server.project
        require(not self.headers.get_all("Transfer-Encoding") and len(self.headers.get_all("Content-Length", [])) == 1,
                "Expected one Content-Length")
        length = int(self.headers["Content-Length"])
        mime = self.headers.get_content_type()
        if match := re.fullmatch(r"paint/(\d+)/(\d+)", route):
            require(mime == "application/octet-stream" and length == project.width*project.height,
                    "Send one working-resolution mask")
            number = project.paint(int(match[1]), int(match[2]), self.rfile.read(length))
            return self.reply({"id": number})
        require(mime == "application/json" and 0 < length <= 2048, "Expected a small JSON request")
        settings = json.loads(self.rfile.read(length))
        if route == "jobs":
            return self.reply({"id": project.start(settings)}, status=202)
        if route == "cancel":
            require(isinstance(settings, dict) and list(settings) == ["id"], "Expected a job number")
            project.cancel(settings["id"])
            return self.reply({"cancelled": True})
        return self.reply({"error": "Unknown action"}, status=404)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path, help="Spatial project directory, or legacy ordered rig JSON")
    parser.add_argument("images", type=Path, nargs="?", help="Legacy input image directory")
    parser.add_argument("project", type=Path, nargs="?", help="Legacy Studio working directory")
    parser.add_argument("--revision", type=int, help="Open the selected saved solution or mask revision")
    parser.add_argument("--binary", type=Path, default=HERE.parents[1] / "bin/bsfm", help="Path to bsfm")
    parser.add_argument("--run", type=Path, help="Initial saved rig run using this frame order")
    parser.add_argument("--name", help="Project title in the run picker (default project directory name)")
    parser.add_argument("--left", type=Path, help="Saved prefix component")
    parser.add_argument("--right", type=Path, help="Saved suffix component")
    parser.add_argument("--cache", type=Path, help="Private solver cache (default PROJECT/cache)")
    parser.add_argument("--port", type=int, default=0, help="Loopback port (default automatic)")
    parser.add_argument("--open", action="store_true", help="Open the private loopback URL in your browser")
    parser.add_argument("--backend", choices=("auto", "cpu", "metal", "vulkan"), default="auto",
                        help="Initial compute selection")
    parser.add_argument("--window", type=int, help="Initial match window, from 1 to 63")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        bounded(args.port, 0, 65535, "Port")
        if args.window is not None:
            bounded(args.window, 1, 63, "Match window")
        if args.images is None:
            from spatial_session import SpatialSession
            require(not (args.run or args.left or args.right or args.cache), "Use the project's saved inputs and cache")
            project = SpatialSession(args)
        else:
            require(args.project is not None and args.revision is None, "Use a project or all three legacy paths")
            project = Project(args)
        try:
            with Studio(project, args.port) as studio:
                signal.signal(signal.SIGTERM, signal.default_int_handler)
                url = f"http://{studio.host}{studio.prefix}"
                print(f"Open {url}", flush=True)
                print("Keep this local URL private. Press Ctrl+C to stop Studio and cancel any running job.", flush=True)
                if args.open:
                    import webbrowser
                    webbrowser.open(url)
                studio.serve_forever()
        finally:
            project.close()
    except KeyboardInterrupt:
        pass
    except (ValueError, KeyError, TypeError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
