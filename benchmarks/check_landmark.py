"""From the repo root, run python3 benchmarks/check_landmark.py BASE chromium [browser flags].

Compare BASE and the working tree in headless Chromium. Report the median of
seven batches marking frames and resetting pick mode, without drawing or layout.
"""
import base64
import json
from pathlib import Path
import re
import subprocess
import sys


SOURCE = "apps/pack/src/script.blood"
PROBE = """
const film = document.createElement("div"), canvas = document.createElement("canvas");
document.body.append(film);
const preview = document.createElement("canvas"), nodes = {};
const get = id => nodes[id] ??= document.createElement("button");
const number = String, points = 2, unit = " px";
let picking, point, track, frames = [], selected = 0, current;
const viewer = {
    select(id) { current = id; return id >= 0 && id < points; },
    rows() { return tracks[current].map(i => ({i, error: 0})); }
};
function select(i) { selected = i; }
function renderPhoto() {}
function redraw() {}
// LANDMARK

const results = [], tracks = [];
for (const n of [256, 2000, 10000, 20000]) {
    while (film.children.length < n) film.append(document.createElement("button"));
    film.children[1].className = "rejected";
    film.children[2].className = "inserted";
    const middle = n / 2, sparse = [0, middle, n-1];
    tracks[0] = [0, middle, middle, n-1];
    tracks[1] = [2, middle];
    function check(expected, enabled = true) {
        if (picking !== enabled || String(frames) !== String(expected)) throw Error("selection");
        if (!expected.length && (point !== -1 || track.length)) throw Error("stale point");
        const marked = new Set(expected);
        for (let i = 0; i < n; i++) {
            const base = i === 1 ? "rejected" : i === 2 ? "inserted" : "";
            const want = (base + (marked.has(i) ? " in-track" : "")).trim();
            if (film.children[i].className !== want) throw Error("thumbnail " + i);
        }
    }
    pickMode(true); check([]);
    choose(0); check(sparse);
    choose(0); check(sparse);
    choose(1); check([2, middle]);
    choose(-1); check([]);
    choose(1); check([2, middle]);
    choose(2); check([]);
    choose(0); get("landmark-close").click(); check([], false);

    const all = Array.from({length: n}, (_, i) => i);
    for (const marked of [sparse, all]) {
        const samples = [], count = marked === all ? 3 : 25;
        for (let k = 0; k < 7; k++) {
            const start = performance.now();
            for (let j = 0; j < count; j++) {
                frames = marked;
                for (const i of frames) film.children[i].classList.add("in-track");
                pickMode(j % 2 === 0);
            }
            samples.push((performance.now() - start) / count);
            check([]);
        }
        results.push([n, marked.length, samples.sort((a,b) => a-b)[3]]);
    }
}
document.body.innerHTML = "<pre>" + JSON.stringify(results) + "</pre>";
"""


def run(source, browser):
    start = source.index("function pickMode")
    end = source.index("function pickInPhoto", start)
    script = PROBE.replace("// LANDMARK", source[start:end])
    page = f'<!doctype html><body><script>"use strict";{script}</script>'
    url = "data:text/html;charset=utf-8;base64," + base64.b64encode(page.encode()).decode()
    result = subprocess.run([*browser, "--headless", "--disable-background-networking",
                             "--disable-gpu", "--dump-dom", url], capture_output=True,
                            text=True, timeout=90, check=True)
    match = re.search(r"<pre>(\[.*?\])</pre>", result.stdout)
    if not match:
        raise SystemExit("Landmark replay failed\n" + result.stderr)
    return json.loads(match[1])


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    base, *browser = sys.argv[1:]
    before = subprocess.check_output(["git", "show", "--end-of-options", f"{base}:{SOURCE}"], text=True)
    print("views  marked  before_ms  after_ms")
    for old, new in zip(run(before, browser), run(Path(SOURCE).read_text(), browser), strict=True):
        print(f"{old[0]:5}  {old[1]:6}  {old[2]:9.3f}  {new[2]:8.3f}")
