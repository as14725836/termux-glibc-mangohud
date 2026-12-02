"""Version gating and idempotency for the Wine 11.18+ EVR input-format fix."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("wine_evr_fixes", ROOT / "apply_wine_evr_fixes.py")
FIX = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIX)

FIXTURE = Path(__file__).with_name("fixtures") / "wine-11.23-evr-test-input-type.c"


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)


def make_tree(root, version, source=None):
    root = Path(root)
    (root / "dlls/evr").mkdir(parents=True)
    (root / "VERSION").write_text(f"Wine version {version}\n")
    if source is not None:
        (root / "dlls/evr/evr.c").write_bytes(source)
    assert git(root, "init", "-q").returncode == 0
    return root


class WineEvrFixesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="wine-evr-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_patch_and_script_live_next_to_each_other(self):
        self.assertTrue(FIX.patch_path().is_file())

    def test_parse_version(self):
        self.assertEqual(FIX.parse_version("Wine version 11.18"), (11, 18))
        self.assertEqual(FIX.parse_version("Wine version 11.23-rc1"), (11, 23))
        self.assertEqual(FIX.parse_version("Wine version 12.0"), (12, 0))
        with self.assertRaises(RuntimeError):
            FIX.parse_version("11.23")

    def test_old_versions_are_skipped(self):
        tree = make_tree(Path(self.tmp) / "w", "11.17", FIXTURE.read_bytes())
        message = FIX.apply_fix(tree)
        self.assertIn("skip", message)
        self.assertNotIn("VFW_E_TYPE_NOT_ACCEPTED", (tree / "dlls/evr/evr.c").read_text())

    def test_applies_from_11_18(self):
        for version in ("11.18", "11.19", "11.20", "11.21", "11.22", "11.23"):
            with self.subTest(version=version):
                tree = make_tree(Path(self.tmp) / version, version, FIXTURE.read_bytes())
                message = FIX.apply_fix(tree)
                self.assertIn("applied", message)
                patched = (tree / "dlls/evr/evr.c").read_text()
                self.assertIn('#include "vfwmsgs.h"', patched)
                self.assertIn("VFW_E_TYPE_NOT_ACCEPTED", patched)
                self.assertIn("MFVideoFormat_YUY2", patched)
                self.assertNotIn("Unsupported", patched.split("evr_test_input_type")[1])
                self.assertEqual(git(tree, "status", "--porcelain").returncode, 0)

    def test_second_run_is_idempotent(self):
        tree = make_tree(Path(self.tmp) / "w", "11.23", FIXTURE.read_bytes())
        self.assertIn("applied", FIX.apply_fix(tree))
        once = (tree / "dlls/evr/evr.c").read_bytes()
        self.assertIn("already applied", FIX.apply_fix(tree))
        self.assertEqual(once, (tree / "dlls/evr/evr.c").read_bytes())
        for suffix in (".rej", ".orig", ".bak"):
            self.assertFalse(list(tree.rglob(f"*{suffix}")))

    def test_unknown_layout_in_supported_range_fails(self):
        tree = make_tree(Path(self.tmp) / "w", "11.20", b"int main(void) { return 0; }\n")
        with self.assertRaises(RuntimeError):
            FIX.apply_fix(tree)
        self.assertEqual((tree / "dlls/evr/evr.c").read_bytes(), b"int main(void) { return 0; }\n")

    def test_newer_layout_only_warns(self):
        tree = make_tree(Path(self.tmp) / "w", "12.1", b"int main(void) { return 0; }\n")
        message = FIX.apply_fix(tree)
        self.assertIn("did not match", message)

    def test_missing_evr_source_is_an_error(self):
        tree = make_tree(Path(self.tmp) / "w", "11.23")
        with self.assertRaises(RuntimeError):
            FIX.apply_fix(tree)


if __name__ == "__main__":
    unittest.main()
