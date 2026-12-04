"""Coverage and idempotency for D2D DrawGeometry stroke-style logging."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "inject_d2d1_draw_geometry_stroke_style",
    ROOT / "inject_d2d1_draw_geometry_stroke_style.py",
)
FONT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FONT)

OLD_BLANK = '''
    if (stroke_style)
        FIXME("Ignoring stroke style %p.\\n", stroke_style);

    if (stroke_style_impl)
    {
        if (stroke_style_impl->desc.transformType == D2D1_STROKE_TRANSFORM_TYPE_FIXED)
            stroke_width /= context->drawing_state.transform.m11;
    }
'''
OLD_TIGHT = OLD_BLANK.replace(";\n\n    if", ";\n    if")


class D2DStrokeStyleTest(unittest.TestCase):
    def _run(self, text):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "dlls" / "d2d1"
            target.mkdir(parents=True)
            (target / "device.c").write_text(text)
            r = subprocess.run(
                [sys.executable, str(ROOT / "inject_d2d1_draw_geometry_stroke_style.py"), str(root)],
                text=True, capture_output=True,
            )
            return r, (target / "device.c").read_text()

    def test_inject_and_idempotent(self):
        for old in (OLD_BLANK, OLD_TIGHT):
            with self.subTest(old=old.startswith("    if (stroke_style)\n        FIXME")):
                r, out = self._run(old)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn("injected", r.stdout)
                self.assertNotIn('FIXME("Ignoring stroke style', out)
                self.assertIn("Ignoring stroke transform type", out)
                r2, out2 = self._run(out)
                self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
                self.assertIn("already", r2.stdout)
                self.assertEqual(out2, out)

    def test_no_match_fails(self):
        r, out = self._run("static void unrelated(void) {}\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no-match", r.stdout)


if __name__ == "__main__":
    unittest.main()