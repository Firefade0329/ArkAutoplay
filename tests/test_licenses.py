"""只核对随附的许可证文本，不调用打包或清理。"""
import runpy
import tempfile
import unittest
from pathlib import Path


class LicenseCopies(unittest.TestCase):
    def test_both_ruler_notices_are_preserved(self):
        root = Path(__file__).resolve().parents[1]
        helpers = runpy.run_path(str(root / "scripts" / "build_exe.py"))
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            helpers["copy_licenses"](out)
            for source, target in (("LICENSE", "LICENSE-ark-dimo-costruler.txt"),
                                   ("LICENSE-ArknightsCostBarRuler", "LICENSE-ArknightsCostBarRuler.txt")):
                expected = (root / "ark-dimo-costruler" / source).read_bytes()
                self.assertTrue(expected)
                self.assertEqual((out / target).read_bytes(), expected)
