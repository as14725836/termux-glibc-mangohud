"""Coverage and idempotency for the win32u grayscale font default."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "inject_wine_font_grayscale", ROOT / "inject_wine_font_grayscale.py"
)
FONT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FONT)

WINE11 = '''
static BOOL is_hinting_enabled(void)
{
    static int enabled = -1;
    if (enabled == -1)
    {
        const char *sgi;
        if ((sgi = getenv("SteamGameId")) && !strcmp(sgi, "563560")) enabled = FALSE;
        else
        {
            FT_TrueTypeEngineType type = pFT_Get_TrueType_Engine_Type(library);
            enabled = (type == FT_TRUETYPE_ENGINE_TYPE_PATENTED);
        }
        TRACE("hinting is %senabled\\n", enabled ? "" : "NOT ");
    }
    return enabled;
}
static BOOL is_subpixel_rendering_enabled( void )
{
    static int enabled = -1;
    if (enabled == -1)
    {
        if (FT_SimpleVersion >= FT_VERSION_VALUE(2, 8, 1))
            enabled = TRUE;
        else if (pFT_Library_SetLcdFilter( NULL, 0 ) != FT_Err_Unimplemented_Feature)
            enabled = TRUE;
        else enabled = FALSE;
    }
    return enabled;
}
MAKE_FUNCPTR(FT_Get_TrueType_Engine_Type);
    LOAD_FUNCPTR(FT_Get_TrueType_Engine_Type)
'''

WINE9 = '''
static BOOL is_subpixel_rendering_enabled( void )
{
    if (pFT_Library_SetLcdFilter( NULL, 0 ) != FT_Err_Unimplemented_Feature)
        return TRUE;
    return FALSE;
}
static BOOL is_hinting_enabled(void)
{
    FT_TrueTypeEngineType type = pFT_Get_TrueType_Engine_Type(library);
    return type == FT_TRUETYPE_ENGINE_TYPE_PATENTED;
}
'''


class FontGrayscaleTest(unittest.TestCase):
    def _inject(self, text):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "dlls" / "win32u"
            target.mkdir(parents=True)
            (target / "freetype.c").write_text(text)
            import subprocess, sys
            r = subprocess.run(
                [sys.executable, str(ROOT / "inject_wine_font_grayscale.py"), str(root)],
                text=True, capture_output=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            return (target / "freetype.c").read_text(), r.stdout

    def test_wine11_inject_and_idempotent(self):
        out, stdout = self._inject(WINE11)
        self.assertIn("return FALSE;", out)
        self.assertNotIn("pFT_Get_TrueType_Engine_Type", out)
        self.assertIn("injected", stdout)
        out2, stdout2 = self._inject(out)
        self.assertEqual(out2, out)
        self.assertIn("already", stdout2)

    def test_wine9_inject_and_idempotent(self):
        out, stdout = self._inject(WINE9)
        self.assertIn("return FALSE;", out)
        self.assertNotIn("return TRUE;", out)
        self.assertIn("injected", stdout)
        out2, stdout2 = self._inject(out)
        self.assertEqual(out2, out)
        self.assertIn("already", stdout2)

    def test_missing_anchors_fail_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target = root / "dlls" / "win32u"
            target.mkdir(parents=True)
            (target / "freetype.c").write_text("static void unrelated(void) {}\n")
            import subprocess, sys
            r = subprocess.run(
                [sys.executable, str(ROOT / "inject_wine_font_grayscale.py"), str(root)],
                text=True, capture_output=True,
            )
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("no-match", r.stdout)


if __name__ == "__main__":
    unittest.main()