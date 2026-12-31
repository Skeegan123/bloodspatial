#!/usr/bin/env python3
"""Prepare a single shared set of X5 lens images for a long walk."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import platform
from stat import S_ISREG
import struct
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

from insv import DECODERS, _run, extract
from insv_seek import extract_extra
from insv_selection import extract_indices
from insta360 import calibration
from masking.prepare import check_png, mask_people
from source_frames import frame_count, packet_cache, read_metadata, records, write_metadata, write_sidecar


TABLE = "png-manifest.json"
MASK_BATCH = 512


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _recipe(args):
    tools = Path(__file__).resolve().parent
    version = _run(["ffmpeg", "-version"])
    decode = dict(decoder=args.decoder, side=args.size, scale="lanczos", pixels="rgb24",
                  orientation="encoded", extractor_sha256=_sha256(tools / "insv.py"),
                  ffmpeg=version.splitlines()[0], build_sha256=hashlib.sha256(version.encode()).hexdigest(),
                  ffprobe=_run(["ffprobe", "-version"]).splitlines()[0])
    if args.decoder == "videotoolbox":
        decode["platform"] = platform.platform()
    masks = None
    if args.mask_mode:
        sources = ("person_masks.swift", "masking/X5.swift", "masking/prepare.py")
        masks = dict(mode=args.mask_mode, padding=args.mask_padding, platform=platform.platform(),
                     sources={f: _sha256(tools / f) for f in sources})
    recipe = dict(decode=decode, masks=masks, selector_sha256=_sha256(tools / "insv_selection.py"))
    if args.decoder == "videotoolbox":
        recipe["seek_sha256"] = _sha256(tools / "insv_seek.py")
    return recipe


def _read_table(root, prep, recipe):
    path = root / TABLE
    marked = "preparation_version" in prep or "png_manifest_sha256" in prep
    if not marked and not path.exists() and not path.is_symlink():
        print("Warning: legacy preparation has no PNG hashes or recipe. "
              "Trusting the supplied original and previously prepared pixels.", file=sys.stderr)
        return None
    if prep.get("preparation_version") != 1:
        raise ValueError("Missing or invalid PNG manifest")
    data = read_metadata(path)
    if hashlib.sha256(data).hexdigest() != prep.get("png_manifest_sha256"):
        raise ValueError("Damaged PNG manifest")
    table = json.loads(data)
    previous = table["recipe"]
    if (table["version"] != 1 or previous["decode"] != recipe["decode"] or
            ("seek_sha256" in previous and previous["seek_sha256"] != recipe.get("seek_sha256")) or
            ("selector_sha256" in previous and previous["selector_sha256"] != recipe["selector_sha256"])):
        raise ValueError("Reuse requires the same extraction recipe and FFmpeg build")
    return table


def _previous(root, args, sensors, selected, recipe):
    """Validate before sharing any images. Old preparations trust the caller's original."""
    prep = json.loads(read_metadata(root / "preparation.json"))
    rig = json.loads(read_metadata(root / "rig.json"))
    if (rig["sensors"] != sensors or rig.get("layout", "separate") != "separate" or
            (rig["width"], rig["height"], prep["lens_size"]) != (args.size,)*3 or
            prep["decoder"] != args.decoder):
        raise ValueError("Reuse requires identical calibration, lens dimensions and decoder")
    start, every, count = prep["start"], prep["every"], prep["frames"]
    if (type(start) is not int or start < 0 or count != len(rig["frames"]) or count < 2 or
            (every is not None and (type(every) is not int or every < 1))):
        raise ValueError("Invalid selection in previous preparation")
    skip = range(start, start + count*every, every) if every is not None else None
    table = _read_table(root, prep, recipe)
    sidecar = root / "source-frames.json"
    samples = records(rig, args.source, sidecar=sidecar if table is not None or sidecar.exists() else None)
    masks = False
    if args.mask_mode and prep["mask_mode"] == args.mask_mode:
        info = json.loads(read_metadata(root / "masking.json"))
        masks = info["mode"] == args.mask_mode and info["padding_px"] == args.mask_padding
        if masks and table is not None and table["recipe"]["masks"] != recipe["masks"]:
            raise ValueError("Reuse requires the same mask recipe")
    reuse = {}
    last = -1
    for slot, (frame, pair) in enumerate(zip(rig["frames"], samples, strict=True)):
        index = pair[0]["frame"]
        if index <= last or (slot == 0 and index != start) or (skip is not None and index != skip[slot]):
            raise ValueError("Frame order disagrees with previous preparation")
        last = index
        if index in selected:
            if masks and frame.get("masks") != frame["images"]:
                raise ValueError("Expected original per-lens mask names")
            clocks = [[s["stream"], s["pts"], s["time_base"]] for s in pair]
            reuse[index] = (dict(name=frame["name"], images=frame["images"]), clocks)
    return skip, reuse, masks, table


def _share(dst, rows, roots, mask=False):
    for index, src in roots.items():
        frame, _ = rows[index]
        for name in frame["images"]:
            (dst / name).hardlink_to(src / name)
        if mask:
            frame["masks"] = frame["images"].copy()


def _png_identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def _rig(size, sensors, frames):
    return dict(width=size, height=size, sensors=sensors, layout="separate", frames=frames,
                high_detail=False, raw_tracks=False, revisits=True)


def _masked_selection(args, out, selected, sensors, consume=None):
    """Overlap decoding with masking and hashing the preceding verified batch."""
    frames, clocks = [], []
    reports = []
    fingerprints = {}
    masking = hashing = overlap = 0.
    with TemporaryDirectory(dir=out) as tmp, ExitStack() as stack:
        root = Path(tmp)
        result = root / "frames"
        (result / "masks").mkdir(mode=0o700, parents=True)

        push = stack.enter_context(consume(result, _rig(args.size, sensors, []))) if consume else None
        masks = stack.enter_context(ThreadPoolExecutor(max_workers=1))

        def finish(images, batch, times):
            begin = perf_counter()
            mask_people(images, batch, args.size, args.mask_mode, args.mask_padding, sensors)
            masked = perf_counter()
            for frame in batch:
                for name in frame["images"]:
                    for leaf in (name, "masks/" + name):
                        path = (images / leaf).rename(result / leaf)
                        fingerprints[leaf] = (_png_identity(path.stat()), _sha256(path))
            if push:
                push(batch, times, {name: fingerprints[name][1] for f in batch for name in f["images"]})
            return begin, masked, perf_counter(), json.loads(read_metadata(images.parent / "masking.json"))

        def collect(pending, begin=0., end=0.):
            nonlocal masking, hashing, overlap
            started, masked, hashed, report = pending.result()
            overlap += max(0., min(end, hashed) - max(begin, started))
            masking += masked - started
            hashing += hashed - masked
            reports.append(report)

        pending = None
        while len(frames) < len(selected):
            start = len(frames)
            folder = root / str(start)
            folder.mkdir()
            # Amortize keyframe pre-roll on long inputs. Taper the final
            # batches so most of their masking can still overlap decoding.
            # One local section is enough to start the solver.
            limit = min(MASK_BATCH, 192) if push else MASK_BATCH
            count = min(limit, max(32, 2*(len(selected)-start)//3))
            indices = selected[start:start+count]
            begin = perf_counter()
            batch, times = extract_extra(args.source, folder / "images", indices, args.size, args.decoder,
                                         parallel=True)
            end = perf_counter()
            if pending is not None:
                collect(pending, begin, end)
            pending = masks.submit(finish, folder / "images", batch, times)
            frames.extend(batch)
            clocks.extend(times)
            print(f"Decoded {len(frames)}/{len(selected)} positions", file=sys.stderr, flush=True)
        collect(pending)
        # Finish all readers of the temporary tree before renaming it.
        wait_start = perf_counter()
        stack.close()
        join = perf_counter() - wait_start
        elapsed = sum(report["elapsed_s"] for report in reports)
        report = dict(reports[0], frames=len(frames), images=2*len(frames), elapsed_s=elapsed)
        write_metadata(out / "masking.json", json.dumps(report, indent=2).encode()+b"\n")
        result.rename(out / "frames")
    return frames, clocks, fingerprints, dict(masking_s=masking, hashing_s=hashing, overlap_s=overlap,
                                              mask_batches=len(reports), section_wait_s=join if push else 0.)


def prepare(args, out, *, consume=None, require_manifest=False):
    started = perf_counter()
    if args.indices is not None:
        selected = json.loads(read_metadata(args.indices))
        # FFmpeg's frame predicates use doubles, so reject integers that can
        # alias a neighboring source index.
        if (not isinstance(selected, list) or len(selected) < 2 or
                any(type(i) is not int or not 0 <= i < 2**53 for i in selected) or
                any(a >= b for a, b in zip(selected, selected[1:]))):
            raise ValueError("Expected at least two strictly increasing nonnegative integer indices below 2^53")
    else:
        count = args.limit
        if count is None or args.reuse:
            available = len(range(args.start, frame_count(args.source), args.every))
            count = available if count is None else min(count, available)
        if count < 2:
            raise ValueError("Selection has fewer than two source frames")
        selected = range(args.start, args.start + count*args.every, args.every)
    sensors = calibration(args.source, args.size)
    recipe = _recipe(args)
    skip, reused, verified = range(0), {}, {}
    image_roots, mask_roots = {}, {}
    legacy = set()
    sources = set()
    wanted = selected if isinstance(selected, range) else set(selected)
    for root in args.reuse:
        if require_manifest:
            if not (root / TABLE).is_file():
                raise ValueError("Walk reuse requires a verified PNG manifest")
            if root.stat().st_dev != out.stat().st_dev:
                raise ValueError("Walk reuse requires both runs on the same filesystem")
        prior, matches, share_masks, previous = _previous(root, args, sensors, wanted, recipe)
        if require_manifest and (previous is None or matches.keys() & set(previous["legacy_frames"])):
            raise ValueError("Walk reuse requires a verified PNG manifest for every shared frame")
        # Only a single uniform preparation has one range that extract can skip.
        skip = prior if len(args.reuse) == 1 else None
        if matches:
            sources.add("sidecar" if previous else "caller-supplied legacy original")
            legacy.update(matches.keys() & set(previous["legacy_frames"]) if previous else matches)
        # Reject damaged input before starting the potentially expensive decode.
        for index, row in matches.items():
            if reused.setdefault(index, row) != row:
                raise ValueError(f"Conflicting frame names or timestamps for source index {index}")
            frame, _ = row
            image_roots.setdefault(index, root / "frames")
            if share_masks:
                mask_roots.setdefault(index, root / "frames/masks")
            for name in frame["images"]:
                for leaf in (name, "masks/" + name) if share_masks else (name,):
                    path = root / "frames" / leaf
                    if path.resolve() != path.absolute():
                        raise ValueError("Refusing linked input paths")
                    check_png(path, args.size, mask=leaf != name)
                    checksum = _sha256(path)
                    if previous is not None and previous["sha256"].get(leaf) != checksum:
                        raise ValueError(f"Prepared PNG changed: {leaf}")
                    if verified.setdefault(leaf, checksum) != checksum:
                        raise ValueError(f"Conflicting prepared PNGs: {leaf}")
    images = out / "frames"
    pipeline = {}
    fingerprints = {}
    if (args.decoder == "videotoolbox" and args.mask_mode == "x5" and args.indices is not None
            and not args.reuse and len(selected) > min(128, MASK_BATCH)):
        fresh, clocks, fingerprints, pipeline = _masked_selection(args, out, selected, sensors, consume)
    elif args.indices is None and skip is not None:
        clocks = []
        fresh = extract(args.source, images, every=args.every, limit=len(selected), size=args.size,
                        start=args.start, decoder=args.decoder, clocks=clocks, skip=skip)
    else:
        missing = [i for i in selected if i not in reused]
        fresh, clocks = extract_indices(args.source, images, missing, args.size, args.decoder)
    _share(images, reused, image_roots)
    rows = dict(reused)
    for frame, pair in zip(fresh, clocks, strict=True):
        rows[int(frame["name"].split("-")[1])] = (frame, pair)
    ordered = sorted(rows)
    if len(rows) < 2 or ordered != list(selected[:len(rows)]):
        raise ValueError("Expected at least two synchronized frames with no holes")
    frames, clocks = zip(*(rows[i] for i in ordered))
    decoded = perf_counter()
    spec = _rig(args.size, sensors, list(frames))
    write_sidecar(out / "source-frames.json", spec, args.source, clocks)
    if args.mask_mode and not pipeline:
        todo = [rows[i][0] for i in ordered if i not in mask_roots]
        if todo:
            mask_people(images, todo, args.size, args.mask_mode, args.mask_padding, sensors)
        if mask_roots:
            masks = images / "masks"
            masks.mkdir(mode=0o700, exist_ok=True)
            _share(masks, reused, mask_roots, mask=True)
        if not todo:
            report = dict(mode=args.mask_mode, padding_px=args.mask_padding, frames=0, images=0,
                          elapsed_s=0, workers=0)
            (out / "masking.json").write_text(json.dumps(report, indent=2) + "\n")
    masked = perf_counter()
    expected = {name for frame in frames for name in frame["images"]}
    if args.mask_mode:
        if any(frame.get("masks") != frame["images"] for frame in frames):
            raise ValueError("Missing prepared mask pair")
        expected |= {"masks/" + name for name in expected}
    hashes = {}
    sizes = []
    for path in images.rglob("*.png"):
        leaf = path.relative_to(images).as_posix()
        stat = path.lstat()
        if not S_ISREG(stat.st_mode) or leaf not in expected:
            raise ValueError(f"Unexpected prepared PNG: {leaf}")
        if pipeline:
            # Only private, newly created PNGs can have a staged hash.
            # Reject any change before publishing it in the manifest.
            fingerprint = fingerprints.pop(leaf, None)
            if fingerprint is None or fingerprint[0] != _png_identity(stat):
                raise ValueError(f"Prepared PNG changed during extraction: {leaf}")
            hashes[leaf] = fingerprint[1]
        else:
            hashes[leaf] = _sha256(path)
        if leaf in verified and verified[leaf] != hashes[leaf]:
            raise ValueError(f"Prepared PNG changed during extraction: {leaf}")
        sizes.append(stat)
    if fingerprints or hashes.keys() != expected:
        raise ValueError("Missing prepared PNG after extraction")
    # A fingerprint taken today cannot retroactively establish the recipe of a legacy exposure.
    table = dict(version=1, recipe=recipe, legacy_frames=sorted(legacy), sha256=hashes)
    data = json.dumps(table, sort_keys=True, separators=(",", ":")).encode()
    write_metadata(out / TABLE, data)
    stats = dict(preparation_version=1, decoder=args.decoder, frames=len(frames), lens_size=args.size,
                 start=selected[0], every=args.every, extraction_s=decoded-started,
                 mask_mode=args.mask_mode, masking_s=masked-decoded if args.mask_mode else 0,
                 hashing_s=perf_counter()-masked, png_manifest_sha256=hashlib.sha256(data).hexdigest(),
                 reused_frames=len(reused), reused_mask_pairs=len(mask_roots),
                 reused_source=" + ".join(sorted(sources)) or None,
                 legacy_frames=len(legacy),
                 new_png_bytes=sum(s.st_size for s in sizes if s.st_nlink == 1),
                 shared_png_bytes=sum(s.st_size for s in sizes if s.st_nlink > 1),
                 preparation_s=perf_counter()-started)
    if pipeline:
        # Count the full stage durations, including the final manifest pass.
        stats["extraction_s"] -= pipeline["masking_s"] + pipeline["hashing_s"] + pipeline["section_wait_s"] - pipeline["overlap_s"]
        pipeline["hashing_s"] += stats["hashing_s"]
        stats.update(pipeline)
    write_metadata(out / "rig.json", (json.dumps(spec, allow_nan=False, separators=(",", ":")) + "\n").encode())
    (out / "preparation.json").write_text(json.dumps(stats, indent=2) + "\n")
    return stats


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    sampling = parser.add_mutually_exclusive_group(required=True)
    sampling.add_argument("--every", type=int, help="Uniform source frame interval")
    sampling.add_argument("--indices", type=Path,
                          help="JSON list of all desired zero-based source indices in strictly increasing order")
    parser.add_argument("--start", type=int, help="First frame for --every (default 0)")
    parser.add_argument("--limit", type=int, help="Maximum positions for --every (default through end of input)")
    parser.add_argument("--size", type=int, default=1024)
    parser.add_argument("--decoder", choices=DECODERS, default="cpu")
    parser.add_argument("--mask-mode", choices=("x5", "fast", "balanced", "accurate"))
    parser.add_argument("--mask-padding", type=int)
    parser.add_argument("--reuse", type=Path, action="append", default=[],
                        help="Hardlink matching frames of this video. Repeat to combine preparations.")
    args = parser.parse_args(argv)
    if args.indices is not None and (args.start is not None or args.limit is not None):
        parser.error("Use --start and --limit only with --every")
    args.start = args.start or 0
    if (args.start < 0 or (args.every is not None and args.every < 1) or
            (args.limit is not None and args.limit < 2) or not 256 <= args.size <= 3840):
        parser.error("Use nonnegative start, positive interval, at least two positions and 256–3840 pixels per lens")
    if args.mask_padding is not None and (not args.mask_mode or not 0 <= args.mask_padding <= 128):
        parser.error("Mask padding requires a mode and 0–128 pixels")
    out = args.output
    if out.exists() or out.is_symlink() or any(root.resolve() in out.resolve().parents for root in args.reuse):
        parser.error("Choose a new output directory outside the previous preparation")
    try:
        out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=out.parent) as tmp, packet_cache():
            work = Path(tmp) / "preparation"
            work.mkdir(mode=0o700)
            stats = prepare(args, work)
            work.rename(out)
        print(json.dumps(stats, indent=2))
    except (ValueError, OSError, struct.error, KeyError, TypeError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    os.umask(0o077)
    main()
