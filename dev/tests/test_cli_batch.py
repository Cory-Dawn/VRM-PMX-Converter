"""Exercise both directions through the command-line entry point."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dev.test_reverse import fixture, write_pmx
from dev.tests.test_outfit_tails import outfit_fixture
from vrm2pmx.cli import main
from vrm2pmx.convert import Converter


class CliBatchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.out = self.folder / "output"
        self.vrm = self.folder / "model.vrm"
        outfit_fixture(self.folder).save(self.vrm)
        self.pmx = self.folder / "demo.PMX"
        write_pmx(fixture(), self.pmx)

    def convert(self, *args):
        buf = StringIO()
        with redirect_stdout(buf):
            result = main([*map(str, args), "-o", str(self.out), "--no-physics"])
        return result, buf.getvalue()

    def test_mixed_default_and_explicit_reverse(self):
        result, log = self.convert(self.pmx, self.vrm, "--overwrite-vrm")
        self.assertEqual(result, 1)
        self.assertIn("--experimental-reverse", log)
        self.assertFalse(list(self.out.rglob("*.vrm")))
        self.assertTrue((self.out / "Switch/Switch.pmx").exists())
        result, log = self.convert(self.pmx, "--experimental-reverse")
        self.assertEqual(result, 0, log)
        target = self.out / "demo/demo.vrm"
        self.assertTrue(target.exists())
        result, log = self.convert(self.pmx, "--experimental-reverse")
        self.assertEqual(result, 1)
        self.assertIn("已存在", log)

    def test_same_title_and_nested_input_protected(self):
        pmx = self.out / "Switch/Switch.pmx"
        pmx.parent.mkdir(parents=True)
        pmx.write_bytes(self.pmx.read_bytes())
        other = self.folder / "copy.vrm"
        other.write_bytes(self.vrm.read_bytes())
        result, log = self.convert(self.vrm, other, pmx, "--experimental-reverse")
        self.assertEqual(result, 0, log)
        self.assertEqual(pmx.read_bytes(), self.pmx.read_bytes())
        for name, suffix in (("Switch(1)", ".pmx"), ("Switch(2)", ".pmx"), ("Switch(3)", ".vrm")):
            self.assertTrue((self.out / name / (name + suffix)).is_file(), log)

    def test_failed_self_check_is_not_success(self):
        with patch("vrm2pmx.cli.validate", return_value=["bad model"]):
            result, log = self.convert(self.vrm)
        self.assertEqual(result, 1)
        self.assertIn("完成 0/1", log)

    def test_reusing_converter_keeps_independent_reports(self):
        converter = Converter()
        good = converter.convert(str(self.vrm))
        bad = converter.convert(str(self.folder / "missing.vrm"))
        self.assertTrue(good.ok and good.out_pmx and not good.errors)
        self.assertFalse(bad.ok)
        self.assertEqual(bad.out_pmx, "")
        self.assertTrue(bad.errors)

    def test_one_failure_does_not_stop_batch(self):
        with patch("vrm2pmx.cli.Converter.convert", side_effect=OSError("blocked")):
            result, log = self.convert(self.vrm, self.pmx, "--experimental-reverse")
        self.assertEqual(result, 1)
        self.assertIn("blocked", log)
        self.assertIn("完成 1/2", log)

    def test_invalid_scale_and_directory_title(self):
        for value in ("0", "-1", "inf", "nan"):
            result, log = self.convert(self.vrm, "--scale", value)
            self.assertEqual(result, 1, log)
            self.assertFalse(self.out.exists())
        for option in ("--pose", "--strength", "--softness"):
            result, log = self.convert(self.vrm, option, "nan")
            self.assertEqual(result, 1, log)
            self.assertFalse(self.out.exists())
        for name in ("..", ".", "  ", "??"):
            self.assertEqual(Path(Converter()._default_out(str(self.vrm), name)),
                             self.folder / "model/model.pmx")
