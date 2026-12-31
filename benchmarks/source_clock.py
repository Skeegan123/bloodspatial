"""Read the sealed source-frames.json shared by prepared X5 and rendered rooms."""
import hashlib
import json
import re


def seal(value):
    data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def read_clocks(path, source):
    if path is None or not path.is_file():
        raise ValueError("Supply the generated source-frames.json for the clocked recording")
    data = json.loads(path.read_bytes())
    if (not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("clocks"), dict)
            or data.pop("sha256", None) != seal(data)):
        raise ValueError("Invalid or damaged source frame sidecar")
    if not isinstance(source, str) or not re.fullmatch("[0-9a-f]{64}", source) or data.get("source") != source:
        raise ValueError("Source clocks belong to a different recording")
    return data["clocks"]
