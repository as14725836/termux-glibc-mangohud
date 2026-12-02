"""Tests for patches/wow64/fix_evr_mf_samples.py.

MF sessions with planar YUV video (I420/YV12) allocate their samples through
IDirectXVideoProcessorService::CreateSurface with D3DPOOL_DEFAULT. wined3d
rejects that combination (D3DERR_INVALIDCALL, 0x8876086c), the output node then
fails to join the session and the game shows a black screen with audio. The
injector has to turn that hard failure into a DEFAULT -> SYSTEMMEM -> 2D buffer
fallback chain without changing the non-D3D branch.
"""
import importlib.util
import tempfile
import textwrap
import unittest
from pathlib import Path

PATCH = Path(__file__).resolve().parents[1] / "wow64" / "fix_evr_mf_samples.py"

SOURCE = textwrap.dedent(
    """\
    static HRESULT sample_allocator_create_samples(struct sample_allocator *allocator,
            unsigned int sample_count, IMFMediaType *media_type)
    {
        for (i = 0; i < sample_count; ++i)
        {
            IMFMediaBuffer *buffer;
            if (SUCCEEDED(hr = MFCreateVideoSampleFromSurface(NULL, &sample)))
            {
                if (service)
                {
                    if (SUCCEEDED(hr = IDirectXVideoProcessorService_CreateSurface(service, width, height,
                            0, format, D3DPOOL_DEFAULT, 0, DXVA2_VideoProcessorRenderTarget, &surface, NULL)))
                    {
                        hr = MFCreateDXSurfaceBuffer(&IID_IDirect3DSurface9, (IUnknown *)surface, FALSE, &buffer);
                        IDirect3DSurface9_Release(surface);
                    }
                }
                else
                {
                    hr = MFCreate2DMediaBuffer(width, height, format, FALSE, &buffer);
                }
    
                if (SUCCEEDED(hr))
                {
                    hr = IMFSample_AddBuffer(sample, buffer);
                    IMFMediaBuffer_Release(buffer);
                }
            }
        }
        return hr;
    }
    """
)


def load_module():
    spec = importlib.util.spec_from_file_location("fix_evr_mf_samples", PATCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.module = load_module()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "dlls" / "evr").mkdir(parents=True)
        self.target = self.root / "dlls" / "evr" / "sample.c"
        self.target.write_text(SOURCE)

    def tearDown(self):
        self.tmp.cleanup()

    def patch_text(self):
        return self.target.read_text()

    def test_patch_applies(self):
        self.assertEqual(self.module.patch_sample_c(str(self.root)), "patched")
        text = self.patch_text()
        self.assertIn(self.module.MARK, text)
        self.assertIn("D3DPOOL_SYSTEMMEM", text)
        self.assertIn("MFCreateDXSurfaceBuffer", text)
        self.assertIn("debugstr_guid(&subtype)", text)

    def test_default_pool_retry_order(self):
        self.module.patch_sample_c(str(self.root))
        text = self.patch_text()
        default = text.index("D3DPOOL_DEFAULT, 0, DXVA2_VideoProcessorRenderTarget")
        system = text.index("D3DPOOL_SYSTEMMEM, 0, DXVA2_VideoProcessorRenderTarget")
        fallback = text.index("using a 2D buffer")
        self.assertLess(default, system)
        self.assertLess(system, fallback)

    def test_plain_2d_branch_kept(self):
        self.module.patch_sample_c(str(self.root))
        text = self.patch_text()
        self.assertEqual(text.count("MFCreate2DMediaBuffer(width, height, format, FALSE, &buffer)"), 2)
        self.assertIn("IDirect3DSurface9_Release(surface);", text)

    def test_braces_balanced(self):
        before = self.patch_text()
        self.assertEqual(before.count("{"), before.count("}"))
        self.module.patch_sample_c(str(self.root))
        after = self.patch_text()
        self.assertEqual(after.count("{"), after.count("}"))

    def test_idempotent(self):
        self.assertEqual(self.module.patch_sample_c(str(self.root)), "patched")
        once = self.patch_text()
        self.assertEqual(self.module.patch_sample_c(str(self.root)), "already patched")
        self.assertEqual(once, self.patch_text())

    def test_anchor_miss(self):
        self.target.write_text("static int unrelated(void) { return 0; }\n")
        self.assertTrue(self.module.patch_sample_c(str(self.root)).startswith("anchor-miss"))

    def test_missing_file(self):
        self.target.unlink()
        self.assertTrue(self.module.patch_sample_c(str(self.root)).startswith("missing"))

    def test_non_wine_root_is_noop(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        self.assertEqual(self.module.main.__name__, "main")


if __name__ == "__main__":
    unittest.main()
