"""Check repository-relative inline links in tracked Markdown from the repo root."""

from functools import lru_cache
from pathlib import Path
import re
import subprocess
from urllib.parse import unquote, urlsplit


# Match plain destinations and paths with spaces in angle brackets.
# Both forms can be followed by a link title.
LINK = re.compile(
    r"""\]\(\s*(?:<([^<>]+)>|([^\s)]+))(?:\s+(?:"[^"]*"|'[^']*'|\([^)]*\)))?\s*\)"""
)


@lru_cache(maxsize=None)
def prose(path):
    # Omit fenced examples without changing line numbers.
    fence = None
    lines = []
    for line in path.read_text(encoding="utf-8").splitlines():
        marker = re.match(r"\s*(`{3,}|~{3,})(.*)", line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = None
            lines.append("")
        elif marker:
            fence = marker[1]
            lines.append("")
        else:
            lines.append(line)
    return lines


@lru_cache(maxsize=None)
def anchors(path):
    ids = set()
    for line in prose(path):
        heading = re.match(r"^#{1,6}\s+(.+)", line)
        if heading:
            slug = re.sub(r"[^\w -]", "", heading[1].lower()).replace(" ", "-")
            name = slug
            suffix = 0
            while name in ids:
                suffix += 1
                name = f"{slug}-{suffix}"
            ids.add(name)
    return ids


def main():
    root = Path.cwd()
    files = subprocess.check_output(["git", "ls-files", "-z", "--", "*.md"]).decode()
    errors = 0
    checked = 0
    for filename in files.split("\0")[:-1]:
        source = root / filename
        for number, line in enumerate(prose(source), 1):
            for bracketed, plain in LINK.findall(line):
                link = bracketed or plain
                url = urlsplit(link)
                if url.netloc or url.scheme:
                    continue
                target = (source.parent / unquote(url.path)).resolve() if url.path else source
                checked += 1
                if (not target.is_relative_to(root) or not target.exists()
                        or (url.fragment and target.suffix == ".md"
                            and unquote(url.fragment) not in anchors(target))):
                    print(f"{filename}:{number} — broken link {link}")
                    errors += 1
    print(f"Checked {checked} local links, {errors} broken")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
