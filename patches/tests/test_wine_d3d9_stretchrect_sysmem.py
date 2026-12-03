"""Tests for patches/wow64/fix_d3d9_stretchrect_sysmem.py.

d3d9 rejects SYSTEMMEM (CPU access) sources in StretchRect, which forced the EVR
CPU fallback to upload frames with a separate UpdateSurface call. That extra
submit occasionally deadlocked the whole process against the swapchain, so the
check is narrowed to texture level surfaces only.
"""
import importlib.util
import tempfile
import textwrap
import unittest
from pathlib import Path

PATCH = Path(__file__).resolve().parents[1] / "wow64" / "fix_d3d9_stretchrect_sysmem.py"

SOURCE = textwrap.dedent(
    """\
    static HRESULT WINAPI d3d9_device_StretchRect(IDirect3DDevice9Ex *iface,
            IDirect3DSurface9 *src_surface, const RECT *src_rect,
            IDirect3DSurface9 *dst_surface, const RECT *dst_rect, D3DTEXTUREFILTERTYPE filter)
    {
        if (dst_desc.access & WINED3D_RESOURCE_ACCESS_CPU)
        {
            WARN("Destination resource is not in DEFAULT pool.\\n");
            goto done;
        }
        if (src_desc.access & WINED3D_RESOURCE_ACCESS_CPU)
        {
            WARN("Source resource is not in DEFAULT pool.\\n");
            goto done;
        }
        if (dst->texture && !(dst_desc.bind_flags & WINED3D_BIND_RENDER_TARGET))
            goto done;
    }
    """
)


def load_module():
    spec = importlib.util.spec_from_file_location("fix_d3d9_stretchrect_sysmem", PATCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "dlls" / "d3d9").mkdir(parents=True)
        self.target = self.root / "dlls" / "d3d9" / "device.c"
        self.target.write_text(SOURCE)

    def tearDown(self):
        self.tmp.cleanup()

    def patch(self):
        return self.module.patch_device_c(str(self.root))

    def test_patch_applies(self):
        self.assertEqual(self.patch(), "patched")
        self.assertIn("termux_d3d9_stretch_sysmem", self.target.read_text())

    def test_source_check_narrowed(self):
        self.patch()
        text = self.target.read_text()
        self.assertIn("&& src->texture)", text)
        self.assertEqual(text.count("Source resource is not in DEFAULT pool."), 1)

    def test_destination_check_untouched(self):
        self.patch()
        text = self.target.read_text()
        self.assertIn('if (dst_desc.access & WINED3D_RESOURCE_ACCESS_CPU)', text)

    def test_idempotent(self):
        self.assertEqual(self.patch(), "patched")
        once = self.target.read_text()
        self.assertEqual(self.patch(), "already patched")
        self.assertEqual(self.target.read_text(), once)

    def test_anchor_miss_leaves_file_untouched(self):
        self.target.write_text("int main(void) { return 0; }\n")
        self.assertTrue(self.patch().startswith("anchor-miss"))
        self.assertNotIn("termux_d3d9_stretch_sysmem", self.target.read_text())

    def test_missing_file(self):
        self.target.unlink()
        self.assertEqual(self.patch(), "missing dlls/d3d9/device.c")

    def test_no_unterminated_string_literal(self):
        self.patch()
        for number, line in enumerate(self.target.read_text().splitlines(), 1):
            quotes = 0
            i = 0
            while i < len(line):
                char = line[i]
                if char == chr(92):
                    i += 2
                    continue
                if char == chr(34):
                    quotes += 1
                i += 1
            self.assertEqual(quotes % 2, 0, "line %u: %s" % (number, line))


if __name__ == "__main__":
    unittest.main()
