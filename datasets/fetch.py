"""Fetch hash-pinned EPFL images and keep reference poses separate."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile


ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / "local"
DEFAULT = "fountain-p11"
SCENES = {DEFAULT: "fountain_dense", "fountain-11": "fountain_dense",
          "herzjesu-8": "herzjesu_dense"}


def digest(path):
    result = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def archive(url, expected):
    path = LOCAL / "archives" / url.rsplit("/", 1)[1]
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
            download = Path(tmp) / path.name
            subprocess.run(["curl", "--fail", "--location", "--retry", "2",
                            "--output", str(download), url], check=True)
            if digest(download) != expected:
                raise ValueError(f"Download checksum mismatch for {url}")
            download.replace(path)
    elif digest(path) != expected:
        raise ValueError(f"Cached archive changed. Move {path} aside before retrying.")
    return path


def fetch(dataset=DEFAULT):
    scene = SCENES[dataset]
    manifest = json.loads((ROOT / f"{dataset}.json").read_text())
    output_root = LOCAL if dataset == DEFAULT else LOCAL / dataset
    for group, suffix in [("images", ""), ("cameras", ".camera"), ("p", ".P")]:
        filename = f"{scene}_{group}.tar.gz"
        path = archive(manifest["url"] + filename, manifest["archives"][filename])
        destination = output_root / ("images" if group == "images" else "reference")
        destination.mkdir(parents=True, exist_ok=True)
        with tarfile.open(path, "r:gz") as data:
            for name, sha in manifest["images"].items():
                output = destination / (name + suffix)
                payload = data.extractfile(f"{scene}/urd/{output.name}").read()
                if group == "images" and hashlib.sha256(payload).hexdigest() != sha:
                    raise ValueError(f"Image checksum mismatch for {output.name}")
                if output.exists():
                    if output.read_bytes() != payload:
                        raise ValueError(f"Refusing to overwrite changed file {output}")
                else:
                    with output.open("xb") as f:
                        f.write(payload)
        print(f"Verified {len(manifest['images'])} files from {filename}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", nargs="?", choices=SCENES, default=DEFAULT)
    fetch(parser.parse_args().dataset)
