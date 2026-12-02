"""Tests for patches/wow64/fix_evr_dxva2.py.

The EVR/DXVA2 helper turns YUV frames into RGB32 on the CPU before StretchRect,
so a mistake there means wrong colours or a crash in every video. The harness in
wine_evr_convert_harness.h compiles the injected helper against a minimal d3d9
shim and dumps the converted pixels, which are compared against the reference
integer maths below.
"""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

PATCH = Path(__file__).resolve().parents[1] / "wow64" / "fix_evr_dxva2.py"
HARNESS = Path(__file__).with_name("wine_evr_convert_harness.h")
HELPER_START = 'DVXA_HELPER = r"""'


def extract_helper():
    text = PATCH.read_text()
    begin = text.index(HELPER_START) + len(HELPER_START)
    return text[begin:text.index('"""', begin)]


def convert(luma, u, v):
    c = luma - 16
    d = u - 128
    e = v - 128
    r = (298 * c + 409 * e + 128) >> 8
    g = (298 * c - 100 * d - 208 * e + 128) >> 8
    b = (298 * c + 516 * d + 128) >> 8
    r = max(0, min(255, r))
    g = max(0, min(255, g))
    b = max(0, min(255, b))
    return (r << 16) | (g << 8) | b


class Harness:
    """Compiles and runs the injected helper once per test session."""

    def __init__(self, output):
        self.cases = {}
        self.results = {}
        self.stats = ""
        current = None
        for line in output.splitlines():
            if line.startswith("CASE "):
                current = line.split()[1]
                self.cases[current] = []
            elif line.startswith("RESULT "):
                self.results[current] = int(line.split()[1], 16)
                current = None
            elif line.startswith("REJECT "):
                self.results["reject"] = int(line.split()[1], 16)
                current = None
            elif line.startswith("STATS "):
                self.stats = line
                current = None
            elif current and line.strip():
                values = line.split()
                if all(len(value) == 6 for value in values):
                    self.cases[current].append([int(value, 16) for value in values])

    def rows(self, name):
        return self.cases[name]


def build_harness():
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "harness.c"
        binary = Path(tmp) / "harness"
        source.write_text(HARNESS.read_text().replace("/* HELPER */", extract_helper()))
        subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O1",
                        "-o", str(binary), str(source)], check=True)
        output = subprocess.run([str(binary)], check=True, capture_output=True, text=True).stdout
    return Harness(output)


@unittest.skipUnless(shutil.which("cc"), "a C compiler is required")
class TestVideoProcessorConversion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.harness = build_harness()

    def test_yv12_matches_reference(self):
        rows = self.harness.rows("yv12")
        self.assertEqual(len(rows), 6)
        for y in range(6):
            for x in range(8):
                luma = (y * 8 + x) * 7 + 16 & 0xFF
                index = (y // 2) * 4 + x // 2
                v = (index * 11 + 40) & 0xFF
                u = (index * 17 + 90) & 0xFF
                self.assertEqual(rows[y][x], convert(luma, u, v), (x, y))

    def test_i420_reads_u_plane_first(self):
        rows = self.harness.rows("i420")
        for y in range(6):
            for x in range(8):
                luma = (y * 8 + x) * 7 + 16 & 0xFF
                index = (y // 2) * 4 + x // 2
                u = (index * 11 + 40) & 0xFF
                v = (index * 17 + 90) & 0xFF
                self.assertEqual(rows[y][x], convert(luma, u, v), (x, y))

    def test_yuy2_pairs_share_chroma(self):
        rows = self.harness.rows("yuy2")
        self.assertEqual(len(rows), 4)
        for y in range(4):
            for x in range(8):
                base = y * 16 + (x & ~1) * 2
                luma = (base + (2 if x & 1 else 0)) * 5 + 3 & 0xFF
                u = (base + 1) * 5 + 3 & 0xFF
                v = (base + 3) * 5 + 3 & 0xFF
                self.assertEqual(rows[y][x], convert(luma, u, v), (x, y))

    def test_uyvy_sub_rect_only_touches_requested_area(self):
        rows = self.harness.rows("uyvy_rect")
        self.assertEqual(len(rows), 4)
        for y in range(4):
            for x in range(8):
                if not (2 <= x < 6 and 1 <= y < 3):
                    self.assertEqual(rows[y][x], 0, (x, y))
                    continue
                base = y * 16 + (x & ~1) * 2
                luma = (base + (3 if x & 1 else 1)) * 5 + 3 & 0xFF
                u = (base + 0) * 5 + 3 & 0xFF
                v = (base + 2) * 5 + 3 & 0xFF
                self.assertEqual(rows[y][x], convert(luma, u, v), (x, y))

    def test_nv12_reads_interleaved_chroma(self):
        rows = self.harness.rows("nv12")
        self.assertEqual(len(rows), 6)
        for y in range(6):
            for x in range(8):
                luma = (y * 8 + x) * 3 + 20 & 0xFF
                index = (y // 2) * 8 + (x // 2) * 2
                u = (index * 9 + 60) & 0xFF
                v = ((index + 1) * 9 + 60) & 0xFF
                self.assertEqual(rows[y][x], convert(luma, u, v), (x, y))

    def test_non_yuv_source_is_rejected(self):
        self.assertEqual(self.harness.results["reject"], 0x80004001)

    def test_conversion_surface_is_cached_between_frames(self):
        # 5 conversions over 3 distinct sizes must not create 5 surfaces.
        self.assertIn("creates=3", self.harness.stats)
        self.assertIn("frames=5", self.harness.stats)
        self.assertIn("refs=2", self.harness.stats)


class TestPatchScript(unittest.TestCase):
    def test_helper_is_table_driven_and_cached(self):
        helper = extract_helper()
        for marker in ("EVR_YUV_LUT_SIZE", "evr_convert_get_surface",
                       "EVR_CONVERT_LOG_INTERVAL", "evr_yuv_to_rgb32"):
            self.assertIn(marker, helper)

    def test_helper_keeps_patch_marker(self):
        self.assertIn("@@MARK@@", extract_helper())

    def test_script_skips_non_wine_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(["python3", str(PATCH), tmp], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertIn("跳过", result.stderr + result.stdout)


if __name__ == "__main__":
    unittest.main()
