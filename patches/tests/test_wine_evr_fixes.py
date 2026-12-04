"""Coverage and idempotency for the EVR input-format whitelist on every branch."""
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

# A layout the checked-in patch was not generated from: the include block and
# the local declarations differ, so only the anchor injection can handle it.
FOREIGN_SOURCE = '''#include "evr_private.h"
#include "d3d9.h"
#include "mfapi.h"
#include "initguid.h"
static HRESULT evr_test_input_type(struct evr *filter, const AM_MEDIA_TYPE *type, IMFMediaType **ret)
{
    IMFMediaType *media_type;
    HRESULT hr = S_OK;

    if (!filter->presenter)
        hr = evr_initialize(filter, NULL, NULL);
    hr = IMFTransform_SetInputType(filter->mixer, 0, media_type, MFT_SET_TYPE_TEST_ONLY);
    return hr;
}
static HRESULT evr_render(struct evr *filter, IDirect3DSurface9 *surface)
{
    const GUID *subtype = &filter->input_mt->subtype;

    if (IsEqualGUID(subtype, &MFVideoFormat_ARGB32)) return S_OK;
    if (IsEqualGUID(subtype, &MFVideoFormat_RGB32)) return S_OK;
    if (IsEqualGUID(subtype, &MFVideoFormat_YUY2)) return S_OK;
    if (IsEqualGUID(subtype, &MFVideoFormat_NV12)) return S_OK;
    FIXME("Unhandled input type %s.\\n", debugstr_guid(subtype));
    return E_NOTIMPL;
}
'''


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, text=True, capture_output=True)


def make_tree(root, version, source=None):
    root = Path(root)
    (root / "dlls/evr").mkdir(parents=True)
    if version is not None:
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

    def test_known_layout_uses_the_checked_in_patch(self):
        for version in ("11.18", "11.19", "11.20", "11.21", "11.22", "11.23"):
            with self.subTest(version=version):
                tree = make_tree(Path(self.tmp) / version, version, FIXTURE.read_bytes())
                message = FIX.apply_fix(tree)
                self.assertIn("applied", message)
                self.assertIn(FIX.PATCH, message)
                patched = (tree / "dlls/evr/evr.c").read_text()
                self.assertIn('#include "vfwmsgs.h"', patched)
                self.assertIn("VFW_E_TYPE_NOT_ACCEPTED", patched)
                self.assertIn("MFVideoFormat_YUY2", patched)
                self.assertEqual(git(tree, "status", "--porcelain").returncode, 0)

    def test_every_other_branch_gets_the_whitelist(self):
        # Branches outside the 11.18-11.23 window must not be skipped: the
        # workflow builds them all and the black-video bug hits them too.
        for version in ("9.0", "10.0", "11.17", "12.1", "13.0"):
            with self.subTest(version=version):
                tree = make_tree(Path(self.tmp) / version, version, FIXTURE.read_bytes())
                message = FIX.apply_fix(tree)
                self.assertIn("applied", message)
                patched = (tree / "dlls/evr/evr.c").read_text()
                self.assertIn('#include "vfwmsgs.h"', patched)
                self.assertIn("VFW_E_TYPE_NOT_ACCEPTED", patched)

    def test_unknown_version_still_gets_the_fix(self):
        tree = make_tree(Path(self.tmp) / "noversion", None, FIXTURE.read_bytes())
        self.assertIn("applied", FIX.apply_fix(tree))

    def test_foreign_layout_falls_back_to_anchor_injection(self):
        tree = make_tree(Path(self.tmp) / "foreign", "11.20",
                         FOREIGN_SOURCE.encode())
        message = FIX.apply_fix(tree)
        self.assertIn("applied", message)
        self.assertIn("semantic", message)
        patched = (tree / "dlls/evr/evr.c").read_text()
        self.assertEqual(patched.count("Rejecting unsupported input type"), 1)
        self.assertIn('#include "vfwmsgs.h"', patched)
        # The injected check has to inspect the AM_MEDIA_TYPE parameter of the
        # tree and sit after the local declarations, before the old statements.
        body = patched.split("evr_test_input_type")[1]
        self.assertLess(body.index("HRESULT hr = S_OK;"), body.index("VFW_E_TYPE_NOT_ACCEPTED"))
        self.assertIn("&type->subtype", body)
        self.assertEqual(git(tree, "status", "--porcelain").returncode, 0)

    def test_second_run_is_idempotent(self):
        for name, source in (("patched", FIXTURE.read_bytes()),
                             ("semantic", FOREIGN_SOURCE.encode())):
            with self.subTest(tree=name):
                tree = make_tree(Path(self.tmp) / name, "11.23", source)
                self.assertIn("applied", FIX.apply_fix(tree))
                once = (tree / "dlls/evr/evr.c").read_bytes()
                self.assertIn("already applied", FIX.apply_fix(tree))
                self.assertEqual(once, (tree / "dlls/evr/evr.c").read_bytes())
                for suffix in (".rej", ".orig", ".bak"):
                    self.assertFalse(list(tree.rglob(f"*{suffix}")))

    def test_unusable_layout_only_warns(self):
        tree = make_tree(Path(self.tmp) / "junk", "11.20", b"int main(void) { return 0; }\n")
        message = FIX.apply_fix(tree)
        self.assertIn("skip", message)
        self.assertEqual((tree / "dlls/evr/evr.c").read_bytes(),
                         b"int main(void) { return 0; }\n")

    def test_missing_evr_source_only_warns(self):
        tree = make_tree(Path(self.tmp) / "noevr", "11.23")
        self.assertIn("skip", FIX.apply_fix(tree))

    def test_missing_dlls_directory_only_warns(self):
        tree = Path(self.tmp) / "empty"
        tree.mkdir()
        self.assertIn("skip", FIX.apply_fix(tree))


if __name__ == "__main__":
    unittest.main()
