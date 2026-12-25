"""Prepare a short, ordered equirectangular walk from AIST Living Lab 1."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

from fetch import LOCAL, digest

URL = ("https://drive.usercontent.google.com/download?"
       "id=1d8kADKWBptEqTF7jEVhKatBEdN7g0ikY&export=download&confirm=t")
SHA256 = "566ab0bcb89f605c2838107808df75d8015021e66092443cb0394d60e2984f78"


def prepare():
    root = LOCAL / "walk"
    root.mkdir(parents=True, exist_ok=True)
    archive = root / "aist.zip"
    with tempfile.TemporaryDirectory(dir=root) as folder:
        tmp = Path(folder)
        if not archive.exists():
            download = tmp / archive.name
            subprocess.run(["curl", "-fL", "--retry", "2", "-o", str(download), URL], check=True)
            if digest(download) != SHA256:
                raise ValueError("AIST archive checksum mismatch")
            download.rename(archive)
        elif digest(archive) != SHA256:
            raise ValueError("AIST archive has changed")
        video = tmp / "video.mp4"
        with zipfile.ZipFile(archive) as z, z.open("aist_living_lab_1/video.mp4") as data, video.open("xb") as f:
            shutil.copyfileobj(data, f)
        indices = range(630, 715, 12)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(video),
                        "-vf", r"select=gte(n\,630)*not(mod(n-630\,12))", "-fps_mode", "vfr",
                        "-frames:v", str(len(indices)), str(tmp / "%02d.png")], check=True)
        frames = []
        files = {}
        for i, index in enumerate(indices, 1):
            name = f"{index:04}.png"
            frames.append(dict(name=name, images=[name]))
            files[name] = (tmp / f"{i:02}.png").read_bytes()
        manifest = dict(width=1920, height=960, sensors=[dict(model="equirectangular")],
                        frames=frames, threshold_deg=0.5)
        files["rig.json"] = (json.dumps(manifest, indent=2) + "\n").encode()
        for name, payload in files.items():
            path = root / name
            if path.exists():
                if path.read_bytes() != payload:
                    raise ValueError(f"Refusing to overwrite {path}")
            else:
                with path.open("xb") as f:
                    f.write(payload)
    print(root / "rig.json")


if __name__ == "__main__":
    prepare()
