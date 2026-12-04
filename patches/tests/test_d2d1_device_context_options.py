"""Coverage and idempotency for D2D device context options."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "inject_d2d1_device_context_options",
    ROOT / "inject_d2d1_device_context_options.py",
)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)

SAMPLE = '''
static HRESULT d2d_device_context_init(struct d2d_device_context *render_target,
        struct d2d_device *device, IUnknown *outer_unknown, const struct d2d_device_context_ops *ops)
{
    factory = unsafe_impl_from_ID2D1Factory(render_target->factory);
    if (factory->factory_type == D2D1_FACTORY_TYPE_MULTI_THREADED)
        render_target->cs = &factory->cs;
    return S_OK;
}
static void make_rt(void)
{
    d2d_device_context_init(object, device, outer_unknown, ops);
}
static HRESULT create_ctx(D2D1_DEVICE_CONTEXT_OPTIONS options)
{
    if (options)
        FIXME("Options are ignored %#x.\\n", options);
    d2d_device_context_init(object, device, NULL, NULL);
    return S_OK;
}
'''


class DeviceContextOptionsTest(unittest.TestCase):
    def _run(self, text):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "dlls" / "d2d1"
            target.mkdir(parents=True)
            (target / "device.c").write_text(text)
            r = subprocess.run(
                [sys.executable, str(ROOT / "inject_d2d1_device_context_options.py"), str(root)],
                text=True, capture_output=True,
            )
            return r, (target / "device.c").read_text()

    def test_inject_and_idempotent(self):
        r, out = self._run(SAMPLE)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("injected", r.stdout)
        self.assertIn("D2D1_DEVICE_CONTEXT_OPTIONS_ENABLE_MULTITHREADED_OPTIMIZATIONS", out)
        self.assertIn("d2d_device_context_init(object, device, NULL, NULL, options)", out)
        self.assertNotIn('FIXME("Options are ignored', out)
        r2, out2 = self._run(out)
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("already", r2.stdout)
        self.assertEqual(out2, out)

    def test_no_match_fails(self):
        r, _ = self._run("static void unrelated(void) {}\n")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("no-match", r.stdout)


if __name__ == "__main__":
    unittest.main()