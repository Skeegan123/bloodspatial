"""Keep nested Markdown examples out of the local link check."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from check_docs import prose


class DocsTest(unittest.TestCase):
    def test_only_matching_fence_closes_an_example(self):
        with TemporaryDirectory() as directory:
            for marker, other in (("~", "`"), ("`", "~")):
                file = Path(directory) / f"{marker}.md"
                lines = [marker*4 + "markdown", marker*3, "shorter fence", other*4,
                         "other marker", marker*4 + "info", "[example](absent.md)",
                         marker*5 + "  ", "[real](target.md)"]
                file.write_text("\n".join(lines))
                self.assertEqual(prose(file), [""]*(len(lines)-1) + [lines[-1]])


if __name__ == "__main__":
    unittest.main()
