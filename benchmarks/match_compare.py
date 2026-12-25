"""Compare dual-lens sparse track support on a shared source-video clock."""
import argparse
import base64
from array import array
from collections import Counter
from contextlib import contextmanager
from fractions import Fraction
import json
from pathlib import Path
import re
import struct
import zipfile

import numpy as np
from scipy import sparse

from project_reader import Project, require


def incidence(tracks, n):
    """Rows are landmarks. Each rig contributes at most once per landmark."""
    lengths = array("i", [0])
    indices = array("i")
    for row in tracks:
        indices.extend(row)
        lengths.append(len(indices))
    matrix = sparse.csr_matrix((np.ones(len(indices), dtype=np.int32),
                                np.frombuffer(indices, dtype=np.int32),
                                np.frombuffer(lengths, dtype=np.int32)),
                               shape=(len(lengths)-1, n))
    matrix.check_format(full_check=True)
    require(matrix.has_canonical_format, "Repeated or unordered rig in a track")
    return matrix


def blood(project, revision=None):
    with Project(project) as w:
        number = w.latest if revision is None else revision
        archive = w.archive(number)
        samples = w.capture(w.revision(number))["lenses"]
    require(all(len(row) == 2 for row in samples), "Expected a dual-lens capture")
    frames = [row[0]["frame"] for row in samples]
    require(archive.header["registered"] == len(frames) and frames == sorted(set(frames)),
            "Expected distinct registered frames in source order")
    tracks = incidence(archive.positions(), len(frames))
    require(tracks.shape[0] == archive.count, "Track total differs from archive")
    fps = source_rate(samples)
    pairs = archive.header["pairs"]
    verified, unknown = pair_counts(frames, pairs)
    trials = (archive.header.get("walk", {}).get("loops") or {}).get("attempts", [])
    visits = [dict(frames=sorted(frames[t["proposal"][key]] for key in ("a", "b")),
                   accepted=bool(t["accepted"]), reason=t.get("reason", ""), fused=t.get("fused"),
                   strict_crossing=t.get("geometry", {}).get("strict_crossing")) for t in trials]
    return np.asarray(frames), tracks, fps, verified, visits, unknown


def pair_counts(frames, pairs):
    # Local geometry and later revisit refinement have different units.
    # Keep an unmeasured pair distinct from a rejected (zero-inlier) match.
    verified, unknown = [], []
    for row in pairs:
        a, b = sorted((frames[row["a"]], frames[row["b"]]))
        if row.get("verified_inliers") is None:
            unknown.append((a, b))
        else:
            verified.append((a, b, row["verified_inliers"]))
    return verified or None, unknown


@contextmanager
def model_files(path):
    if path.is_dir():
        yield lambda key: (path/key).open("rb")
    else:
        with zipfile.ZipFile(path) as z:
            def member(key):
                names = [p for p in z.namelist() if p == key or p.endswith("/"+key)]
                require(len(names) == 1, f"Expected one {key}")
                return z.open(names[0])
            yield member


def unpack(f, fmt):
    return struct.unpack(fmt, f.read(struct.calcsize(fmt)))


def source_rate(samples):
    """Check the linear clock before mapping frame numbers to elapsed seconds."""
    def time(row):
        return row["pts"] * Fraction(*row["time_base"])

    require(len(samples) >= 2, "Need at least two source frames")
    start, end = samples[0][0], samples[-1][0]
    require(time(end) > time(start), "Invalid frame clock")
    fps = Fraction(end["frame"]-start["frame"]) / (time(end)-time(start))
    require(fps > 0 and all(s["source"] == start["source"] and
            s["frame"] == row[0]["frame"] and
            (time(s)-time(start))*fps == s["frame"]-start["frame"]
            for row in samples for s in row), "Expected one constant-rate recording")
    return fps


def frame_id(name, order):
    m = re.fullmatch(rb"cam([01])/(\d+)(?:\.(?:jpg|jpeg|png))?", name, flags=re.I)
    require(m, "Expected cam0 or cam1 and a numeric frame name")
    sensor, k = map(int, m.groups())
    if order is not None:
        require(k < len(order), "Image outside supplied order")
        k = order[k]
    return sensor, k


def image_index(f, order, *, visit=None):
    count, = unpack(f, "<Q")
    ids, frames = {}, {}
    for _ in range(count):
        iid, *pose, camera = unpack(f, "<I7dI")
        name = bytearray()
        while (c := f.read(1)) != b"\0":
            require(c and len(name) < 512, "Invalid image name")
            name.extend(c)
        sensor, k = frame_id(name, order)
        sides = frames.setdefault(k, set())
        require(iid not in ids and sensor not in sides, "Duplicated image")
        sides.add(sensor)
        size, = unpack(f, "<Q")
        require(size <= 10_000_000, "Invalid image observation count")
        data = f.read(24*size)
        require(len(data) == 24*size, "Invalid image observations")
        if visit:
            visit((k, sensor), camera, pose, data)
        ids[iid] = (k, size)
    require(not f.read(1) and frames and all(len(s) == 2 for s in frames.values()),
            "Expected a complete dual-lens model")
    slots = {k: i for i, k in enumerate(sorted(frames))}
    return np.array(sorted(frames)), {iid: (slots[k], n) for iid, (k, n) in ids.items()}


def landmarks(f, ids):
    n, = unpack(f, "<Q")
    for _ in range(n):
        size, = unpack(f, "<43xQ")
        require(1 <= size <= len(ids), "Invalid observation count")
        row = unpack(f, f"<{2*size}I")
        slots = set()
        for i in range(0, len(row), 2):
            slot, count = ids[row[i]]
            require(row[i+1] < count, "Observation index outside image")
            slots.add(slot)
        yield sorted(slots)
    require(not f.read(1), "Trailing point data")


def spirula(path, order=None):
    with model_files(path) as member:
        with member("sparse/0/images.bin") as f:
            frames, ids = image_index(f, order)
        with member("sparse/0/points3D.bin") as f:
            return frames, incidence(landmarks(f, ids), len(frames))


def saved_pairs(path, order, registered, *, lenses=None):
    """VKMT v5 pair table. Aggregate verified lens links by source rig pair."""
    keep = set(registered)
    with model_files(path) as member, member("matches.bin") as f:
        magic, version, n = unpack(f, "<4sII")
        require((magic, version) == (b"VKMT", 5), "Expected VKMT v5")
        names = []
        for _ in range(n):
            size, = unpack(f, "<I")
            require(0 < size < 512, "Invalid match image name")
            names.append(frame_id(f.read(size), order))
            unpack(f, "<I")
        require(len(set(names)) == n, "Duplicate match image")
        require({(s, k) for k in keep for s in range(2)} <= set(names),
                "Match file does not cover the registered images")
        count, = unpack(f, "<I")
        totals = Counter()
        for _ in range(count):
            a, b, config, size = unpack(f, "<IIiI")
            require(max(a, b) < n and size <= 10_000_000 and len(f.read(8*size)) == 8*size,
                    "Invalid match pair")
            (s, u), (t, v) = names[a], names[b]
            if v < u:
                u, v, s, t = v, u, t, s
            if config and size and u != v and u in keep and v in keep:
                totals[u, v] += size
                if lenses is not None:
                    lenses.setdefault((u, v), set()).add((s, t))
    return [(u, v, c) for (u, v), c in totals.items()]


def covisibility(frames, tracks):
    # Project the sparse incidence matrix in blocks to bound temporary storage.
    by_frame = tracks.T.tocsr()
    blocks = []
    for i in range(0, len(frames), 512):
        block = (by_frame[i:i+512] @ tracks).tocoo()
        a, b = i+block.row, block.col
        upper = a < b
        blocks.append(np.column_stack((frames[a[upper]], frames[b[upper]], block.data[upper])))
    return np.concatenate(blocks)


def three_view_counts(frames, tracks, cloud):
    """Count support from an additional rig position, keeping the cloud row order."""
    counts = cloud[:, 2].copy()
    two = np.diff(tracks.indptr) == 2
    if len(cloud) and two.any():
        # Every two-position point contributes to just one off-diagonal pair.
        short = tracks[two]
        pairs = short.T @ short
        a, b = np.searchsorted(frames, cloud[:, :2]).T
        counts -= np.asarray(pairs[a, b]).ravel()
        require(counts.min() >= 0 and cloud[:, 2].sum()-counts.sum() == two.sum(),
                "Inconsistent two-position support")
    return counts


def statistics(edges, common, fps):
    a, b, count = edges.T
    dt = (b-a)/float(fps)
    result = {}
    for key, keep in (("all", count > 0), ("common", (count > 0) & np.isin(a, common) & np.isin(b, common))):
        chosen = keep & (count >= 20)
        bins = np.histogram(dt[chosen], bins=[0, 1, 5, 10, 60, np.inf])[0]
        # Dense sampling around one door can inflate the pair count.
        # Count each video interval touched by either endpoint once.
        intervals = {}
        for limit in (10, 60):
            rows = edges[chosen & (dt >= limit), :2] // (5*float(fps))
            intervals[f"from_{limit}s"] = len(np.unique(rows))
        # Strong returns can all come from the same short stretch of a walk.
        long_pairs = edges[chosen & (dt >= 60), :2]
        regions = Counter(map(tuple, long_pairs // (5*float(fps))))
        result[key] = dict(positive=int(keep.sum()), at_least_20=bins.tolist(),
                           five_second_intervals=intervals,
                           positions_60s=len(np.unique(long_pairs)),
                           pairs_in_top_five_regions_60s=sum(n for _, n in regions.most_common(5)),
                           max_seconds=float(dt[chosen].max(initial=0)),
                           max_count_60s=int(count[keep & (dt >= 60)].max(initial=0)))
    return result


def summarize(frames, tracks, pairs, common, fps):
    final = covisibility(frames, tracks)
    # A single a ↔ b ↔ c landmark can create three edges. Count it once
    # and measure its full observed time span using the sorted CSR rows.
    three = np.diff(tracks.indptr) >= 3
    shared_support = tracks @ np.isin(frames, common).astype(np.int32)
    first = tracks.indptr[:-1][three]
    last = tracks.indptr[1:][three]-1
    span = (frames[tracks.indices[last]] - frames[tracks.indices[first]]) / float(fps)
    # Long visibility alone need not be a return. Look for a real gap
    # between observations, with two distinct rig times on either side.
    times = frames[tracks.indices]
    gaps = np.flatnonzero(np.diff(times) >= 10*float(fps))
    owners = np.searchsorted(tracks.indptr[1:], gaps, side="right")
    valid = (gaps > tracks.indptr[owners]) & (gaps+2 < tracks.indptr[owners+1])
    seconds = (times[gaps+1] - times[gaps]) / float(fps)
    info = dict(positions=len(frames), landmarks=tracks.shape[0],
                three_positions=len(first), three_common_positions=int((shared_support >= 3).sum()),
                three_spanning_10s=int((span >= 10).sum()),
                three_spanning_60s=int((span >= 60).sum()),
                two_each_side_10s=len(np.unique(owners[valid])),
                two_each_side_60s=len(np.unique(owners[valid & (seconds >= 60)])))
    layers = {"cloud": final}
    if pairs is not None:
        layers["verified"] = np.asarray(pairs, dtype=np.int64).reshape(-1, 3)
    for name, edges in layers.items():
        info[name] = statistics(edges, common, fps)
    return info, layers


def pack(frames, layers):
    result = {"frames": frames.tolist()}
    for key, rows in layers.items():
        require(not rows.size or (rows.min() >= 0 and rows.max() <= 0xffffffff),
                "Report requires unsigned 32-bit frame IDs and pair counts")
        result[key] = base64.b64encode(rows.astype("<u4").tobytes()).decode("ascii")
    return result


def lens_kind(sides):
    # One byte alongside each verified Spirula pair in the offline viewer.
    return int(any(a == b for a, b in sides)) + 2*int(any(a != b for a, b in sides))


def return_overlap(clouds, common, fps, attempts=None, lenses=None):
    """Count both exact frame pairs and distinct pairs of five-second intervals."""
    def links(rows, start, stop, minimum=20):
        a, b, count = rows.T
        dt = (b-a) / float(fps)
        u, v = rows[(count >= minimum) & (dt >= start) & (dt < stop), :2].T
        same = np.isin(u, common) & np.isin(v, common)
        width = 5*float(fps)
        return dict(common_pairs=set(zip(u[same], v[same])),
                    all_interval_pairs=set(zip(u//width, v//width)))

    result = {}
    for key, start, stop in (("10_to_60s", 10, 60), ("at_least_60s", 60, np.inf)):
        left, right = (links(c, start, stop) for c in clouds)
        result[key] = {unit: dict(both=len(left[unit] & right[unit]),
                                  blood_only=len(left[unit] - right[unit]),
                                  spirula_only=len(right[unit] - left[unit])) for unit in left}
        # A pair with 19 landmarks and one with zero both miss the default
        # threshold. Distinguish thin support from an unconnected return.
        profile = {}
        for name, rows, other in (("blood", clouds[0], right), ("spirula", clouds[1], left)):
            a, b, count = rows.T
            dt = (b-a)/float(fps)
            keep = (dt >= start) & (dt < stop) & np.isin(a, common) & np.isin(b, common)
            profile[name] = dict(
                at_least={str(k): int((count[keep] >= k).sum()) for k in (1, 5, 10, 20, 50, 100)},
                connected_against_other_20=len(other["common_pairs"].intersection(zip(a[keep], b[keep]))))
        if attempts is not None:
            # A zero count or missing verifier score still records a search.
            recorded = links(attempts, start, stop, minimum=-1)
            strong = links(attempts, start, stop)
            for unit, counts in result[key].items():
                missing = right[unit] - left[unit]
                counts["spirula_only_with_blood_pair"] = len(missing & recorded[unit])
                counts["spirula_only_with_20_blood_inliers"] = len(missing & strong[unit])
        if lenses is not None:
            # Classify only by positive Spirula records. Camera indices
            # need not correspond to the wearer's direction of travel.
            types = ("no_direct", "same_only", "opposite_only", "both")
            groups = {name: dict(spirula_20=0, both_20=0) for name in types}
            for pair in right["common_pairs"]:
                group = groups[types[lens_kind(lenses.get(pair, ()))]]
                group["spirula_20"] += 1
                group["both_20"] += pair in left["common_pairs"]
            result[key]["common_by_spirula_lens"] = groups
        result[key]["common_support"] = profile
    return result


def direct_support(cloud, pairs, fps, lenses=None):
    """Look up verified edges between the same endpoints as a saved cloud link.

    One or more matches may exist without having contributed a single saved
    observation. A link can also form transitively through other exposures.
    """
    verified = {(a, b) for a, b, count in pairs if count > 0}
    dt = (cloud[:, 1]-cloud[:, 0])/float(fps)
    result = {}
    for key, start, stop in (("10_to_60s", 10, 60), ("at_least_60s", 60, np.inf)):
        a, b = cloud[(cloud[:, 2] >= 20) & (dt >= start) & (dt < stop), :2].T
        direct = verified.intersection(zip(a, b))
        strong = {(u, v) for u, v, count in pairs if count >= 20 and start <= (v-u)/float(fps) < stop}
        bucket = dict(shared_20=len(a), with_direct=len(direct), without_direct=len(a)-len(direct),
                      direct_20=len(strong), both_20=len(direct & strong))
        if lenses is not None:
            bucket["one_lens_pair"] = sum(len(lenses[p]) == 1 for p in direct)
            bucket["only_opposite_lenses"] = sum(all(i != j for i, j in lenses[p]) for p in direct)
        result[key] = bucket
    return result


def report(left, right, fps, visits=(), unknown=(), *, spirula_lenses=None):
    common = np.intersect1d(left[0], right[0])
    require(len(common) >= 2, "Need at least two matching source frame IDs")
    data = dict(fps=float(fps), common=common.tolist(), models=[], visits=visits, unknown=unknown)
    summary = {"fps": str(fps), "common": len(common)}
    clouds, longer = [], []
    for label, model in zip(("blood", "spirula"), (left, right), strict=True):
        info, layers = summarize(*model, common, fps)
        if model[2] is not None:
            info["direct_support"] = direct_support(layers["cloud"], model[2], fps,
                                                    spirula_lenses if label == "spirula" else None)
        clouds.append(layers["cloud"])
        counts = three_view_counts(model[0], model[1], layers["cloud"])
        long = layers["cloud"][counts > 0]
        long[:, 2] = counts[counts > 0]
        longer.append(long)
        info["cloud3"] = statistics(long, common, fps)
        data["models"].append(pack(model[0], dict(layers, cloud3=counts)))
        summary[label] = info
    attempts = None
    if left[2] is not None or unknown:
        rows = list(left[2] or []) + [(a, b, -1) for a, b in unknown]
        attempts = np.asarray(rows, dtype=np.int64).reshape(-1, 3)
    if right[2] is None:
        spirula_lenses = None
    if spirula_lenses is not None:
        codes = bytes(lens_kind(spirula_lenses.get((a, b), ())) for a, b, _ in right[2])
        data["lens_types"] = base64.b64encode(codes).decode("ascii")
    summary["return_overlap"] = return_overlap(clouds, common, fps, attempts, spirula_lenses)
    summary["return_overlap3"] = return_overlap(longer, common, fps, attempts, spirula_lenses)
    summary["blood"]["loop_trials"] = visits
    if left[2] is not None or unknown:
        summary["blood"]["pairs_without_verified_count"] = len(unknown)
    return summary, _PAGE.replace("__DATA__", json.dumps(data, separators=(",", ":")).replace("<", r"\u003c"))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=Path)
    cli.add_argument("spirula", type=Path, help="Dataset folder or zip with sparse/0 and matches.bin")
    cli.add_argument("--html", type=Path, required=True, help="New standalone HTML report")
    cli.add_argument("--revision", type=int, help="Blood project revision (default latest)")
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--source-ids", action="store_true", help="Spirula filenames are source frame numbers")
    group.add_argument("--spirula-order", type=Path, help="Input rig.json for zero-based sequential filenames")
    cli.add_argument("--cloud-only", action="store_true", help="Ignore direct pair data in both models")
    args = cli.parse_args()
    try:
        order = None
        if args.spirula_order:
            rows = json.loads(args.spirula_order.read_bytes())["frames"]
            order = [int(row["name"].removeprefix("frame-")) for row in rows]
            require(order == sorted(set(order)), "Expected distinct source indices in time order")
        frames, tracks, fps, verified, visits, unknown = blood(args.project, args.revision)
        other, cloud = spirula(args.spirula, order)
        lenses = {}
        pairs = None if args.cloud_only else saved_pairs(args.spirula, order, other, lenses=lenses)
        summary, html = report((frames, tracks, None if args.cloud_only else verified),
                               (other, cloud, pairs), fps, visits, () if args.cloud_only else unknown,
                               spirula_lenses=lenses)
        with args.html.open("x", encoding="utf-8") as f:
            f.write(html)
        print(json.dumps(summary, indent=2, allow_nan=False))
    except (OSError, TypeError, ValueError, ZeroDivisionError, KeyError, IndexError, OverflowError,
            struct.error, zipfile.BadZipFile) as exc:
        cli.error(str(exc))


_PAGE = r"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Camera connections · BloodSpatial</title>
<style>
:root{color-scheme:light dark;--fg:light-dark(#182334,#eaf0f5);--subtle:light-dark(#49576b,#aebacf);
--rule:light-dark(#d4dce7,#34404c);--button:light-dark(#e5f0ef,#142f34)}
*{box-sizing:border-box}body{font:14px/1.5 system-ui,sans-serif;max-width:1040px;margin:16px auto;
color:var(--foreground,var(--fg));font-variant-numeric:tabular-nums}
h1{font-size:19px;letter-spacing:-.4px;margin:0}p{margin:4px 0 10px;color:var(--subtle);font-size:12px}
.controls,.key{display:flex;flex-wrap:wrap;gap:9px;align-items:center}
select,button,input{font:inherit;font-size:12px;padding:6px 8px;color:inherit;cursor:pointer;background:transparent;
border:1px solid var(--rule);border-radius:6px}option{color:CanvasText;background:Canvas}
input{width:9ch;cursor:text;font-variant-numeric:tabular-nums}
#lookup{margin:4px 0 8px;font-size:12px;color:var(--subtle)}
#lookup summary{cursor:pointer;width:fit-content}#lookup form{margin:6px 0;color:var(--fg)}
button{background:var(--button)}label{font-size:12px;cursor:pointer}
.maps{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin:13px 0 6px}
.map{min-width:0}strong{font-size:15px}small{display:block;font-size:12px;color:var(--subtle);margin-bottom:5px}
canvas{width:100%;aspect-ratio:1;display:block;cursor:crosshair;touch-action:manipulation;border-radius:5px}
.axis{display:flex;justify-content:space-between;color:var(--subtle);font-size:11px;margin-top:3px}
.windows{font-size:12px;margin:7px 0;color:var(--subtle)}
.windows:empty{display:none}
button:disabled{cursor:default;opacity:.5}
.key{font-size:11px;justify-content:center}
.ramp{height:8px;border-radius:4px;width:150px;background:linear-gradient(90deg,#21486b,#25b9b0,#ffe189)}
#hit{margin:10px 0 7px;font-size:13px;border-block:1px solid var(--rule);padding:8px 0}
table{width:100%;font-size:12px;border-collapse:collapse;text-align:right}
th,td{font-weight:450;padding:4px 2px}th{color:var(--subtle)}th:first-child{text-align:left}td{font-weight:570}
@media(max-width:520px){.maps{gap:8px}.controls{gap:5px}small{font-size:10px}strong{font-size:13px}table{font-size:11px}}
</style>
<h1>Camera connections</h1>
<p>Both axes follow video time. Dots far from the diagonal connect distant moments. Select a dot to compare the exact same two source frames.</p>
<div class="controls">
<select id="layer" aria-label="Connection type"><option value="cloud">Shared 3D points</option>
<option value="verified">Verified matches</option><option value="cloud3">Shared · 3+ positions</option></select>
<select id="scope" aria-label="Frame selection"><option value="all">All positions</option>
<option value="common">Shared timestamps</option><option value="difference">Only one model meets the threshold</option></select>
<select id="minimum" aria-label="Minimum count"><option value="1">1 or more</option>
<option value="5">5 or more</option><option value="10">10 or more</option>
<option selected value="20">20 or more</option><option value="50">50 or more</option><option value="100">100 or more</option></select>
<select id="gap" aria-label="Elapsed time between exposures"><option value="all">All time gaps</option>
<option value="local">Under 10 s</option><option value="mid">10 to 60 s apart</option>
<option value="far">At least 60 s apart</option></select>
<label id="lensLabel" hidden>Spirula links <select id="lenses">
<option value="">All lens combinations</option><option value="1">Same lens only</option>
<option value="2">Opposite lenses only</option><option value="3">Both combinations</option>
<option value="0">No direct record</option></select></label>
<button id="longest">Widest link</button>
<label>Zoom <select id="zoom" aria-label="Time window around selected pair">
<option value="0">Full walk</option><option value="60">60 s</option>
<option value="15">15 s</option><option value="5">5 s</option></select></label>
<button id="center" disabled>Center on pair</button>
</div>
<div class="windows" id="window"></div>
<div class="maps">
<div class="map"><strong>Blood</strong><small id="count0"></small><canvas width="600" height="600" id="map0" aria-label="Blood frame pairs"></canvas><div class="axis"></div></div>
<div class="map"><strong>Spirula</strong><small id="count1"></small><canvas width="600" height="600" id="map1" aria-label="Spirula frame pairs"></canvas><div class="axis"></div></div>
</div>
<div class="key">1 <span class="ramp"></span> 2,000+ · log scale · peak per cell</div>
<div id="hit" aria-live="polite"></div>
<details id="lookup"><summary>Inspect source frames</summary>
<form class="controls" id="jump">
<label>Frame A <input id="first" inputmode="numeric" pattern="[0-9]+" required></label>
<label>Frame B <input id="second" inputmode="numeric" pattern="[0-9]+" required></label>
<button type="submit">Show pair</button><span id="message" role="status"></span>
</form>Enter two original frame numbers. Counts for this pair ignore the map filters.</details>
<table><thead><tr><th>Gap</th><th>&lt;1 s</th><th>1–5 s</th><th>5–10 s</th><th>10–60 s</th><th>≥60 s</th></tr></thead><tbody id="rows"></tbody></table>
<p id="detail"></p>
<div id="visits"></div>
<p>Each region is a pair of five-second time intervals. Many strong links at one doorway can occupy a single region. The difference view requires both endpoints to be registered in both models. Missing links do not tell us whether matching was attempted.</p>
<script>
const D=__DATA__, el=id=>document.getElementById(id), fmt=n=>n.toLocaleString("en-US");
const total=(n,label)=>fmt(n)+" "+label+(n===1?"":"s");
const common=new Set(D.common), models=D.models, side=600, offset=9, bins=side-2*offset;
const names=["Blood","Spirula"], last=Math.max(...models.map(m=>m.frames.at(-1)));
const tick=f=>{
  const t=Math.round(f/D.fps*10);
  return Math.floor(t/600)+"m "+(t%600/10).toFixed(1)+"s";
};
let view=[0,0,last],selected=null;
const bin=(f,axis)=>Math.round((bins-1)*(f-view[axis])/view[2]);
const inside=(a,b)=>a>=view[0]&&b>=view[1]&&a<=view[0]+view[2]&&b<=view[1]+view[2];
function zoom(pair){
  const width=Math.min(last,+el("zoom").value*D.fps);
  const start=f=>Math.max(0,Math.min(last-width,f-width/2));
  view=pair&&width?[start(pair[0]),start(pair[1]),width]:[0,0,last];
  if(view[2]===last)el("zoom").value="0";
  refresh(pair);
}
for(const m of models){
  m.registered=new Set(m.frames);
  for(const key of ["cloud","verified","cloud3"]){
    if(m[key]===undefined)continue;
    const raw=atob(m[key]), bytes=Uint8Array.from(raw,x=>x.charCodeAt(0));
    m[key]=new Uint32Array(bytes.buffer);
  }
  const counts=m.cloud3;
  m.cloud3=m.cloud.slice();
  for(let i=0;i<counts.length;i++)m.cloud3[3*i+2]=counts[i];
}
if(!models.some(m=>m.verified))el("layer").options[1].disabled=true;
const lensPairs=new Map();
if(D.lens_types){
  const codes=atob(D.lens_types), rows=models[1].verified;
  for(let i=0;i<codes.length;i++)lensPairs.set(rows[3*i]+","+rows[3*i+1],codes.charCodeAt(i));
  el("lensLabel").hidden=false;
}
let layer, longest;
function renderModel(m,i){
  const a=m[layer], scope=el("scope").value, start=scope!=="all", threshold=+el("minimum").value, gap=el("gap").value;
  const lenses=el("lenses").value;
  const other=models[1-i][layer], matched=new Set(), regions=new Set();
  if(scope==="difference")for(let j=0;j<other.length;j+=3)if(other[j+2]>=threshold)matched.add(other[j]+","+other[j+1]);
  const img=el("map"+i), ctx=img.getContext("2d",{willReadFrequently:true});
  ctx.fillStyle="#0b1524";ctx.fillRect(0,0,side,side);ctx.fillStyle="#1a283d";
  for(let d=0;d<=4;d++){
    let p=offset+Math.round(d*(bins-1)/4);
    ctx.fillRect(offset,p,bins,1);ctx.fillRect(p,offset,1,bins);
  }
  m.idx=new Int32Array(bins*bins);m.idx.fill(-1);
  const row=el("rows").insertRow();row.insertCell().textContent=names[i];const counts=[0,0,0,0,0];
  let sum=0,shown=0;
  if(a)for(let j=0;j<a.length;j+=3){
    const x=a[j],y=a[j+1],v=a[j+2],dt=(y-x)/D.fps;
    if(v<threshold||(start&&!(common.has(x)&&common.has(y))))continue;
    if(gap!=="all" && gap!==(dt<10?"local":dt<60?"mid":"far"))continue;
    if(lenses!=="" && (lensPairs.get(x+","+y)||0)!==+lenses)continue;
    if(scope==="difference"&&matched.has(x+","+y))continue;
    regions.add(Math.floor(x/(5*D.fps))+","+Math.floor(y/(5*D.fps)));
    counts[dt<1?0:dt<5?1:dt<10?2:dt<60?3:4]++;sum++;
    if(!longest||y-x>longest[1]-longest[0])longest=[x,y];
    if(!inside(x,y))continue;
    shown++;
    const k=bin(x,0)*bins+bin(y,1);
    if(m.idx[k]<0||a[m.idx[k]+2]<v)m.idx[k]=j;
  }
  for(const count of counts)row.insertCell().textContent=a?fmt(count):"—";
  const count=view[2]<last?fmt(shown)+" of "+total(sum,"pair")+" in view":
    [total(start?common.size:m.frames.length,"position"),total(sum,"pair"),total(regions.size,"region")].join(" · ");
  el("count"+i).textContent=a?count:"Pair data unavailable";
  let hits=[];
  for(const j of m.idx)if(j>=0)hits.push(j);
  hits.sort((j,k)=>a[j+2]-a[k+2]);
  for(const j of hits){
    const t=Math.min(1,Math.log(a[j+2])/Math.log(2000)), u=Math.min(1,2*t),v=Math.max(0,2*t-1);
    ctx.fillStyle="rgb("+[33+4*u+218*v,72+113*u+40*v,107+69*u-39*v].map(Math.round).join(",")+")";
    const x=bin(a[j],0)+offset,y=bin(a[j+1],1)+offset;
    const size=view[2]<last?6:3, half=Math.floor(size/2);
    ctx.fillRect(x-half,y-half,size,size);
    if(view[2]===last)ctx.fillRect(y-1,x-1,3,3);
  }
  if(!hits.length){ctx.fillStyle="#afbdd4";ctx.textAlign="center";ctx.font="32px system-ui";
    ctx.fillText(a?"No matching pairs":"Counts unavailable",side/2,side/2)}
  m.image=ctx.getImageData(0,0,side,side);
}
function focusPair(pair){
  selected=pair;
  el("message").textContent="";
  if(pair){el("first").value=pair[0];el("second").value=pair[1]}
  el("center").disabled=!pair||view[2]===last;
  el("zoom").disabled=!pair&&view[2]===last;
  el("longest").disabled=!longest;
  let text=pair?pair.map(tick).join(" ↔ ")+" · Frames "+pair.join(" ↔ ")+" · "+((pair[1]-pair[0])/D.fps).toFixed(1)+" s apart":"No pair selected";
  models.forEach((m,i)=>{
    const ctx=el("map"+i).getContext("2d",{willReadFrequently:true});ctx.putImageData(m.image,0,0);
    if(!pair)return;
    const [a,b]=pair,x=offset+bin(a,0),y=offset+bin(b,1);
    function count(arr){
      for(let j=0;j<arr.length;j+=3)if(arr[j]===a&&arr[j+1]===b)return arr[j+2];
      return null;
    }
    text+="  ·  "+names[i]+" ";
    if(!m.registered.has(a)||!m.registered.has(b))text+="missing frame";
    else{
      text+=fmt(count(m.cloud)??0)+" shared ("+fmt(count(m.cloud3)??0)+" at 3+ positions)";
      if(m.verified){
        const n=count(m.verified);
        text+=", "+(n!=null?fmt(n)+" verified":i===1?"no saved match":
          D.unknown.some(([u,v])=>u===a&&v===b)?"no count stored":"no direct record");
        const kind=i===1&&lensPairs.get(a+","+b);
        if(kind)text+=" ("+["","same lens only","opposite lenses only","both combinations"][kind]+")";
      }
    }
    if(!inside(a,b))return;
    ctx.strokeStyle="#ff8c72";ctx.lineWidth=2.5;
    for(const [u,v] of view[2]===last?[[x,y],[y,x]]:[[x,y]]){ctx.beginPath();ctx.arc(u,v,7,0,Math.PI*2);ctx.stroke()}
  });
  el("hit").textContent=text;
}
function refresh(pair=null){
  const [x,y,width]=view;
  el("window").textContent=width===last?"":
    "Across "+tick(x)+" – "+tick(x+width)+" · Down "+tick(y)+" – "+tick(y+width)+
    ". Earlier exposure across, later exposure down. Table covers the full walk.";
  for(const axis of document.querySelectorAll(".axis"))
    axis.innerHTML=[x,x+width/2,x+width].map(f=>"<span>"+tick(f)+"</span>").join("");
  layer=el("layer").value;
  const scope=el("scope");
  scope.options[0].disabled=el("lenses").value!=="";
  if(scope.options[0].disabled&&scope.value==="all")scope.value="common";
  scope.options[2].disabled=!models.every(m=>m[layer]);
  if(scope.options[2].disabled&&scope.value==="difference")scope.value="common";
  el("rows").replaceChildren();longest=null;models.forEach(renderModel);focusPair(pair||longest);
  el("detail").textContent={
    cloud:"Distinct saved landmarks observed at both times, including links through other views. One landmark counts once per rig pair.",
    cloud3:"Shared landmarks also observed at a third rig position in that model. Two lenses at the same time count as one position.",
    verified:"Spirula sums verified lens matches per rig pair. Blood reports its strongest direct verification across attempts. Matching two groups of tracks can add saved links without a direct verification record for these frames."
  }[layer];
  if(layer==="verified"&&D.unknown.length)el("detail").textContent+=" Blood has "+fmt(D.unknown.length)+" recorded pairs without a verification count, excluded here.";
  if(scope.options[0].disabled)el("detail").textContent+=" Both maps are restricted to shared timestamps and grouped by positive direct records in Spirula, independent of which landmarks survived.";
}
models.forEach((m,i)=>{const c=el("map"+i);c.onclick=e=>{
  const r=c.getBoundingClientRect(),p=[(e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height];
  if(view[2]===last)p.sort((a,b)=>a-b);
  const x=p[0]*side-offset,y=p[1]*side-offset;
  const radius=Math.max(9,Math.ceil(8*side/r.width));
  let best=radius**2,pair=null;
  for(let u=Math.max(0,Math.floor(x)-radius);u<=Math.min(bins-1,x+radius);u++)
    for(let v=Math.max(0,Math.floor(y)-radius);v<=Math.min(bins-1,y+radius);v++){
      const j=m.idx[u*bins+v],dist=(u-x)**2+(v-y)**2;
      if(j>=0&&dist<best){pair=[m[layer][j],m[layer][j+1]];best=dist}
    }
  if(pair)focusPair(pair);
}});
if(D.visits.length){
  const box=el("visits");
  box.append("Blood loop checks · "+D.visits.length+" tested · "+D.visits.filter(t=>t.accepted).length+" used for poses");
  if(D.visits.some(t=>t.fused!=null))box.append(" · "+D.visits.filter(t=>t.fused).length+" fused into the cloud");
  const p=document.createElement("p");
  p.textContent="Each check covers two groups of frames. A loop can constrain poses without merging points across visits. Select a proposal to inspect its two proposed frames, even outside the filter.";
  box.append(p);
  const list=document.createElement("details"),title=document.createElement("summary");
  title.textContent="Inspect checked pairs";list.append(title);box.append(list);
  for(const t of D.visits){
    const row=document.createElement("p"), b=document.createElement("button");
    b.textContent=t.frames.join(" ↔ ");b.onclick=()=>zoom(t.frames);
    row.append(b,t.accepted?"  Used for poses":"  No pose change");
    if(t.fused!=null)row.append(t.fused?" · Points fused":" · Fusion rejected");
    if(t.strict_crossing!=null)row.append(" · "+fmt(t.strict_crossing)+" strict tracks across visits");
    if(t.reason)row.append(" · "+t.reason);
    list.append(row);
  }
}
for(const id of ["layer","scope","minimum","gap","lenses"])el(id).onchange=()=>refresh(view[2]<last?selected:null);
el("longest").onclick=()=>zoom(longest);
el("zoom").onchange=el("center").onclick=()=>zoom(selected);
el("jump").onsubmit=e=>{
  e.preventDefault();
  const pair=[+el("first").value,+el("second").value].sort((x,y)=>x-y);
  if(pair[0]===pair[1]||pair.some(k=>!models.some(m=>m.registered.has(k)))){
    el("message").textContent="Choose two different frame numbers present in the models.";
    return;
  }
  if(view[2]===last)el("zoom").value="15";
  zoom(pair);
};
refresh();
</script></html>"""


if __name__ == "__main__":
    main()
