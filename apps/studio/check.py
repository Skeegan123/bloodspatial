#!/usr/bin/env python3
"""Optional end-to-end safety check against tools/evaluate/doorway.py."""
import argparse
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Thread

from buffers import track
from project import Project
from serve import Studio


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def check(args):
    project = Project(args)
    try:
        with Studio(project, 0) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                def post(data, expected=400, **overrides):
                    conn = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                    headers = {"Content-Type": "application/json", "Origin": "http://" + server.host,
                               "Host": server.host, "X-BloodSpatial": "Studio", **overrides}
                    conn.request("POST", server.prefix+"jobs", json.dumps(data), headers)
                    reply = conn.getresponse()
                    body = json.loads(reply.read())
                    conn.close()
                    assert reply.status == expected, body
                    return body

                repair = dict(kind="repair", source=0, first=9, last=16, overlap=5, window=5,
                              detector="default", backend="cpu", threads=1, reuse=True)
                post(repair, 403, Host="example.org")
                post(repair, 403, Origin="null")
                post(repair, 403, **{"X-BloodSpatial": ""})
                post(dict(repair, path="../../outside"))
                post(dict(repair, first=1))
                assert not project.state()["jobs"], "A rejected request changed the project"

                def solve(source):
                    number = post(dict(repair, source=source), 202)["id"]
                    project.worker.join(timeout=120)
                    job = project.state()["jobs"][-1]
                    assert job["status"] == "done" and job["registered"] == 24, job
                    return number, job

                original = digest(args.spec)
                first, _ = solve(0)
                report = project.run(first) / "run.json"
                accepted = digest(report)
                # Independent count of tracks spanning the left edge of the gap.
                raw = json.loads(report.read_bytes())
                tracks = [set(o["i"] for o in point["obs"]) for point in raw["points"]]
                crossing = sum(min(track) < 8 <= max(track) for track in tracks)
                cloud, samples = server.scene(first)
                # The point picker must identify the exact supporting photos,
                # including the observations on both sides of a repaired cut.
                index = next(i for i, t in enumerate(tracks) if min(t) < 8 <= max(t) and len(t) >= 3)
                expected = sorted(raw["points"][index]["obs"], key=lambda x: x["i"])
                for got, obs in zip(track(samples, index), expected, strict=True):
                    assert (got["i"], got["sensor"]) == (obs["i"], obs["sensor"])
                    assert max(abs(got[key] - obs[key]) for key in ("x", "y", "u", "v")) < .001
                assert struct.unpack_from("<i", cloud, 7*4)[0] == crossing > 0
                support = sum(len(t) >= 3 and min(t) < 8 <= max(t) for t in tracks)
                assert server.summary(first)["crossing3"][7] == support > 0

                # A brush edit before the gap must invalidate only the left
                # section. The old cloud and original inputs must still open.
                mask = bytearray(b"\xff" * (project.width * project.height))
                mask[:project.width] = b"\0" * project.width
                revision = project.paint(0, 4, bytes(mask))
                second, job = solve(revision)
                assert job["sides"] == {"left": "computed", "right": "saved"}
                assert project.run(first) != project.run(second)
                # Inspecting a comparison should leave the current run's
                # frame overlays and counts intact.
                server.summary(second)
                assert server.scene(first)[0] is cloud
                assert server.summary(first)["crossing3"][7] == support
                assert digest(report) == accepted and digest(args.spec) == original
            finally:
                server.shutdown()
                thread.join()
    finally:
        project.close()

    reopened = Project(args)
    try:
        assert digest(reopened.run(first) / "run.json") == accepted
        assert reopened.source(revision)[0]["frames"][3]["masks"]
        assert (reopened.run(second) / "run.json").is_file()
    finally:
        reopened.close()

    # Independent rooms share a textured print. A bad join here can have
    # hundreds of low-error tracks. Neither output may be published.
    args.spec = args.images / "repeated.json"
    args.project = args.project.parent / "unrelated"
    unrelated = Project(args)
    try:
        number = unrelated.start(repair)
        unrelated.worker.join(timeout=120)
        job = unrelated.state()["jobs"][-1]
        assert job["sides"] == {"left": "computed", "right": "computed"}, job
        assert job["status"] == "failed" and not job.get("run"), job
        output = unrelated._path(number) / "output"
        assert not (output / "run.json").exists() and not (output / "cloud.ply").exists()
    finally:
        unrelated.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", type=Path, help="Generated doorway directory with full.json")
    parser.add_argument("--binary", type=Path, default=Path("bin/bsfm"))
    args = parser.parse_args()
    with TemporaryDirectory(prefix="studio-check-") as temp:
        args.project = Path(temp).resolve() / "connected"
        args.spec = args.images / "full.json"
        args.run = args.cache = args.left = args.right = None
        check(args)
    print("Studio passed request guards, doorway repair, false join rejection, mask edits and run recovery.")
