"""只核对随附的许可证文本，不调用打包或清理。"""
import runpy
import tempfile
import unittest
from pathlib import Path


class LicenseCopies(unittest.TestCase):
    def test_every_notice_is_shipped(self):
        root = Path(__file__).resolve().parents[1]
        helpers = runpy.run_path(str(root / "scripts" / "build_exe.py"))
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            helpers["copy_licenses"](out)
            for source, target in (("ark-dimo-costruler/LICENSE", "LICENSE-ark-dimo-costruler.txt"),
                                   ("ark-dimo-costruler/LICENSE-ArknightsCostBarRuler", "LICENSE-ArknightsCostBarRuler.txt"),
                                   ("src/arkautoplay/data/LICENSE-Arknights-Tile-Pos.txt", "LICENSE-Arknights-Tile-Pos.txt")):
                expected = (root / source).read_bytes()
                self.assertTrue(expected)
                self.assertEqual((out / target).read_bytes(), expected)
