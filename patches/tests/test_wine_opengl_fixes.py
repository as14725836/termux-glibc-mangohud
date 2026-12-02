"""Version selection and compiled regressions for the Wine 11.18+ OpenGL fixes."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("wine_opengl_fixes", ROOT / "apply_wine_opengl_fixes.py")
FIX = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FIX)

FIXTURES = Path(__file__).with_name("fixtures")
FIXTURE = FIXTURES / "wine-11.23-create-opengl-swapchain.c"
THREAD_FIXTURE = FIXTURES / "wine-11.23-get-thread-context.c"
INIT_FIXTURE = FIXTURES / "wine-11.23-opengl-context-init.c"
LEGACY_FIXTURE = FIXTURES / "wine-11.19-make-thread-context-current.c"


def patch(filename):
    return next(fix.path for fix in FIX.FIXES if fix.filename == filename)


def original_source():
    return INIT_FIXTURE.read_bytes() + b"\n" + THREAD_FIXTURE.read_bytes() + b"\n" + FIXTURE.read_bytes()


def layered_source():
    """Every layout the fixes know about, so each version picks only its own."""
    return (LEGACY_FIXTURE.read_bytes() + b"\n" + original_source())


HARNESS = r"""
#include <assert.h>
#include <stdlib.h>
#include <string.h>
typedef int BOOL;
typedef unsigned int UINT;
typedef unsigned int GLuint;
typedef unsigned int D3DKMT_HANDLE;
typedef void *HWND;
typedef struct { int cx, cy; } SIZE;
struct list { int unused; };
struct opengl_drawable { SIZE virtual_size; };
struct opengl_swapchain {
    struct opengl_drawable *drawable;
    D3DKMT_HANDLE local, global;
    struct list entry;
};
typedef struct { struct list opengl_swapchains; } WND;
struct wgl_pixel_format { struct { int dwFlags, iPixelType, cColorBits; } pfd; };
#define WND_DESKTOP ((WND *)1)
#define WND_OTHER_PROCESS ((WND *)2)
#define TRUE 1
#define PFD_SUPPORT_OPENGL 1
#define PFD_TYPE_RGBA 0
#define GL_TEXTURE_2D 0
#define GL_RGBA8 1
#define WINE_OPENGL_DRIVER_VERSION 1
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define TRACE(...) ((void)0)
#define WARN(...) ((void)0)
static int formats_count = 1;
static struct wgl_pixel_format pixel_formats[] = {{{1, 0, 24}}};
static int helper_active, activation_fails, fail_export_at;
static int export_calls, live_textures, restores;
static struct opengl_drawable drawable = {{1280, 720}};
static WND window;
static BOOL make_thread_context_current(void *root, struct opengl_drawable *draw)
{
    if (activation_fails) return 0;
    helper_active = 1;
    return 1;
}
static void make_client_context_current(void) { helper_active = 0; restores++; }
static void gen_textures(int count, GLuint *texture)
{
    assert(helper_active);
    live_textures += count;
    *texture = 17;
}
static void delete_textures(int count, const GLuint *texture)
{
    assert(helper_active);
    live_textures -= count;
}
static void bind_texture(int target, GLuint texture) { assert(helper_active); }
static void texture_storage(int target, int levels, int format, int width, int height)
{
    assert(helper_active);
}
struct opengl_funcs {
    void (*p_glGenTextures)(int, GLuint *);
    void (*p_glBindTexture)(int, GLuint);
    void (*p_glTexStorage2D)(int, int, int, int, int);
    void (*p_glDeleteTextures)(int, const GLuint *);
};
static const struct opengl_funcs funcs = {
    gen_textures, bind_texture, texture_storage, delete_textures
};
static const struct opengl_funcs *__wine_get_opengl_driver(int version) { return &funcs; }
static D3DKMT_HANDLE texture_export(GLuint texture, D3DKMT_HANDLE *global)
{
    assert(helper_active);
    export_calls++;
    if (export_calls == fail_export_at) return 0;
    *global = 29;
    return 23;
}
static const struct { D3DKMT_HANDLE (*p_texture_export)(GLuint, D3DKMT_HANDLE *); }
    driver = {texture_export}, *driver_funcs = &driver;
static struct opengl_drawable *get_window_unused_drawable(HWND hwnd, int format, BOOL unused)
{
    return &drawable;
}
static int d3dkmt_swapchain_create(HWND top, HWND hwnd, SIZE size, D3DKMT_HANDLE *resources,
                                 D3DKMT_HANDLE *local, D3DKMT_HANDLE *global)
{
    assert(!helper_active);
    *local = 31;
    *global = 37;
    return 0;
}
static WND *get_win_ptr(HWND hwnd) { return &window; }
static void list_add_tail(struct list *head, struct list *entry) {}
static void release_win_ptr(WND *win) {}
static void free_opengl_swapchain(struct opengl_swapchain *swapchain) { free(swapchain); }
/* WINE_FUNCTION */
int main(int argc, char **argv)
{
    D3DKMT_HANDLE result;
    assert(argc == 2);
    if (!strcmp(argv[1], "activation")) activation_fails = 1;
    else if (!strncmp(argv[1], "export", 6)) fail_export_at = atoi(argv[1] + 6);
    result = create_opengl_swapchain((HWND)3, (HWND)4);
    if (activation_fails) {
        assert(!result && !export_calls && !restores);
    } else if (fail_export_at) {
        assert(!result && export_calls == fail_export_at && restores == 1);
    } else {
        assert(result == 37 && export_calls == 3 && restores == 1);
    }
    assert(!helper_active && !live_textures);
    return 0;
}
"""


class VersionGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.source = Path(self.temp.name)
        self.target = self.source / "dlls/win32u/opengl.c"
        self.target.parent.mkdir(parents=True)
        self.original = layered_source()
        self.target.write_bytes(self.original)

    def version(self, value):
        (self.source / "VERSION").write_text(value + "\n")

    def applied_text(self):
        return self.target.read_text()

    def test_older_versions_are_untouched(self):
        for version in ("10.15", "11.0", "11.16", "11.17"):
            with self.subTest(version=version):
                self.target.write_bytes(self.original)
                self.version("Wine version " + version)
                self.assertTrue(FIX.apply_fix(self.source).startswith("skip:"))
                self.assertEqual(self.target.read_bytes(), self.original)

    def test_11_18_has_no_applicable_layout(self):
        self.version("Wine version 11.18")
        self.assertTrue(FIX.apply_fix(self.source).startswith("skip:"))
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_11_18_skips_even_without_source(self):
        self.version("Wine version 11.18")
        self.target.unlink()
        self.assertTrue(FIX.apply_fix(self.source).startswith("skip:"))

    def test_11_19_to_11_21_apply_only_the_legacy_helper_fix(self):
        for version in ("11.19", "11.20", "11.21"):
            with self.subTest(version=version):
                self.target.write_bytes(self.original)
                self.version("Wine version " + version)
                self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))
                text = self.applied_text()
                self.assertIn("get_thread_context( attrs ), drawable )", text)
                expected_guard = version == "11.21"
                self.assertEqual("GL_MESA_map_buffer_client_pointer entry points are missing" in text, expected_guard)
                self.assertNotIn("Restore the client context before falling back", text)

    def test_11_22_applies_thread_flags_and_client_pointer_only(self):
        self.version("Wine version 11.22")
        self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))
        text = self.applied_text()
        self.assertIn("attrs.flags = 0;", text)
        self.assertIn("GL_MESA_map_buffer_client_pointer entry points are missing", text)
        self.assertNotIn("Restore the client context before falling back", text)

    def test_11_23_applies_every_fix(self):
        self.version("Wine version 11.23")
        self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))
        text = self.applied_text()
        self.assertIn("attrs.flags = 0;", text)
        self.assertIn("GL_MESA_map_buffer_client_pointer entry points are missing", text)
        self.assertIn("Restore the client context before falling back", text)

    def test_suffix_versions_are_supported(self):
        for version in ("11.22-staging", "11.23-staging-tkg", "11.21+deb"):
            with self.subTest(version=version):
                self.target.write_bytes(self.original)
                self.version("Wine version " + version)
                self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))

    def test_applying_twice_is_idempotent(self):
        for version in ("11.21", "11.22", "11.23"):
            with self.subTest(version=version):
                self.target.write_bytes(self.original)
                self.version("Wine version " + version)
                self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))
                changed = self.target.read_bytes()
                self.assertTrue(FIX.apply_fix(self.source).startswith("already applied:"))
                self.assertEqual(self.target.read_bytes(), changed)
                self.assertFalse(list(self.source.rglob("*.bak")))
                self.assertFalse(list(self.source.rglob("*.orig")))
                self.assertFalse(list(self.source.rglob("*.rej")))

    def test_changed_source_is_rejected_without_partial_write(self):
        self.version("Wine version 11.23")
        self.target.write_text("unsupported source layout\n")
        before = self.target.read_bytes()
        with self.assertRaises(RuntimeError):
            FIX.apply_fix(self.source)
        self.assertEqual(self.target.read_bytes(), before)

    def test_missing_source_is_rejected(self):
        self.version("Wine version 11.22")
        self.target.unlink()
        with self.assertRaises(RuntimeError):
            FIX.apply_fix(self.source)

    def test_unknown_version_is_rejected(self):
        self.version("unknown")
        with self.assertRaises(RuntimeError):
            FIX.apply_fix(self.source)
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_existing_older_fix_set_is_upgraded(self):
        self.version("Wine version 11.23")
        for name in ("wine-11.23-opengl-context-flags.patch",
                     "wine-11.23-opengl-swapchain-context.patch"):
            subprocess.run(["git", "apply", str(patch(name))], cwd=self.source,
                           check=True, capture_output=True)
        self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))
        self.assertIn("GL_MESA_map_buffer_client_pointer entry points are missing", self.applied_text())
        self.assertTrue(FIX.apply_fix(self.source).startswith("already applied:"))

    def test_legacy_helper_already_applied_is_accepted(self):
        self.version("Wine version 11.21")
        subprocess.run(["git", "apply", str(patch("wine-opengl-context-flags-legacy.patch"))],
                       cwd=self.source, check=True, capture_output=True)
        self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))
        self.assertTrue(FIX.apply_fix(self.source).startswith("already applied:"))

    def test_newer_versions_are_best_effort(self):
        self.version("Wine version 12.0")
        self.assertTrue(FIX.apply_fix(self.source).startswith("applied:"))


class CompiledRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("cc"):
            raise RuntimeError("A C compiler is required for the OpenGL regression checks")
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        (cls.directory / "VERSION").write_text("Wine version 11.23\n")
        target = cls.directory / "dlls/win32u/opengl.c"
        target.parent.mkdir(parents=True)
        target.write_bytes(original_source())
        sources = {"original": target.read_text()}
        FIX.apply_fix(cls.directory)
        sources["fixed"] = target.read_text()
        cls.binaries = {}
        for name, function in sources.items():
            code = cls.directory / (name + ".c")
            function = function[function.index("D3DKMT_HANDLE create_opengl_swapchain("):]
            code.write_text(HARNESS.replace("/* WINE_FUNCTION */", function))
            binary = cls.directory / name
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-parameter", "-o", str(binary), str(code)],
                           check=True, capture_output=True, text=True)
            cls.binaries[name] = binary

    def run_case(self, revision, case):
        return subprocess.run([str(self.binaries[revision]), case],
                              capture_output=True, text=True, timeout=10).returncode

    def test_original_reproduces_glx_export_failure(self):
        self.assertNotEqual(self.run_case("original", "export1"), 0)

    def test_original_reproduces_failed_context_activation(self):
        self.assertNotEqual(self.run_case("original", "activation"), 0)

    def test_fixed_restores_context_and_deletes_texture_on_export_failure(self):
        for case in ("export1", "export2", "export3"):
            with self.subTest(case=case):
                self.assertEqual(self.run_case("fixed", case), 0)

    def test_fixed_does_not_issue_gl_commands_after_activation_failure(self):
        self.assertEqual(self.run_case("fixed", "activation"), 0)

    def test_success_path_is_preserved(self):
        for revision in ("original", "fixed"):
            with self.subTest(revision=revision):
                self.assertEqual(self.run_case(revision, "success"), 0)


class FlagsRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        (cls.directory / "VERSION").write_text("Wine version 11.23\n")
        target = cls.directory / "dlls/win32u/opengl.c"
        target.parent.mkdir(parents=True)
        target.write_bytes(original_source())
        sources = {"original": target.read_text()}
        FIX.apply_fix(cls.directory)
        sources["fixed"] = target.read_text()
        harness = Path(__file__).with_name("wine_11_23_flags_harness.h").read_text()
        cls.binaries = {}
        for name, source in sources.items():
            start = source.index("static struct opengl_context *get_thread_context(")
            end = source.index("\n}\n", start) + 3
            code = cls.directory / (name + "_flags.c")
            code.write_text(harness.replace("/* WINE_FUNCTION */", source[start:end]))
            binary = cls.directory / (name + "_flags")
            subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                            "-Wno-unused-parameter", "-o", str(binary), str(code)],
                           check=True, capture_output=True, text=True)
            cls.binaries[name] = binary

    def run_case(self, revision, case):
        return subprocess.run([str(self.binaries[revision]), case],
                              capture_output=True, text=True, timeout=10).returncode

    def test_original_reproduces_logged_flags_0x8_failure(self):
        self.assertNotEqual(self.run_case("original", "noerror"), 0)

    def test_fixed_noerror_query_bit_is_not_a_creation_flag(self):
        self.assertEqual(self.run_case("fixed", "noerror"), 0)

    def test_debug_forward_robust_and_mixed_flags(self):
        for case in ("debug", "forward", "robust", "mixed"):
            with self.subTest(case=case):
                self.assertEqual(self.run_case("fixed", case), 0)

    def test_pre_gl3_and_uninitialized_attributes_are_preserved(self):
        for case in ("legacy", "uninitialized", "null-root"):
            with self.subTest(case=case):
                self.assertEqual(self.run_case("fixed", case), 0)

    def test_separate_noerror_attribute_is_preserved(self):
        self.assertEqual(self.run_case("fixed", "noerror-attribute"), 0)


class ClientPointerRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.directory = Path(cls.temp.name)
        (cls.directory / "VERSION").write_text("Wine version 11.23\n")
        target = cls.directory / "dlls/win32u/opengl.c"
        target.parent.mkdir(parents=True)
        target.write_bytes(original_source())
        sources = {"original": target.read_text()}
        FIX.apply_fix(cls.directory)
        sources["fixed"] = target.read_text()
        harness = Path(__file__).with_name("wine_11_23_client_pointer_harness.h").read_text()
        cls.binaries = {}
        for name, source in sources.items():
            start = source.index("static void opengl_context_init(")
            end = source.index("\n}\n", start) + 3
            code = cls.directory / (name + "_client_pointer.c")
            code.write_text(harness.replace("/* WINE_FUNCTION */", source[start:end]))
            binary = cls.directory / (name + "_client_pointer")
            result = subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                                     "-Wno-unused-parameter", "-Wno-unused-const-variable",
                                     "-o", str(binary), str(code)],
                                    capture_output=True, text=True)
            if result.returncode:
                raise RuntimeError(result.stderr)
            cls.binaries[name] = binary

    def run_case(self, revision, case):
        return subprocess.run([str(self.binaries[revision]), case],
                              capture_output=True, text=True, timeout=10).returncode

    def test_original_does_not_filter_missing_entrypoints(self):
        for case in ("missing-add", "missing-release", "missing-both"):
            with self.subTest(case=case):
                self.assertNotEqual(self.run_case("original", case), 0)

    def test_missing_add_entrypoint_disables_the_extension(self):
        self.assertEqual(self.run_case("fixed", "missing-add"), 0)

    def test_missing_release_entrypoint_disables_the_extension(self):
        self.assertEqual(self.run_case("fixed", "missing-release"), 0)

    def test_both_missing_entrypoints_disable_the_extension(self):
        self.assertEqual(self.run_case("fixed", "missing-both"), 0)

    def test_complete_extension_stays_enabled(self):
        self.assertEqual(self.run_case("fixed", "complete"), 0)

    def test_unadvertised_extension_stays_disabled(self):
        self.assertEqual(self.run_case("fixed", "unadvertised"), 0)


if __name__ == "__main__":
    unittest.main()
