/* Dependency stubs for compiling Wine 11.23's unmodified thread helper. */
#include <assert.h>
#include <string.h>
#include <stdlib.h>
#define GL_CONTEXT_FLAG_FORWARD_COMPATIBLE_BIT 0x1
#define GL_CONTEXT_FLAG_DEBUG_BIT 0x2
#define GL_CONTEXT_FLAG_ROBUST_ACCESS_BIT_ARB 0x4
#define GL_CONTEXT_FLAG_NO_ERROR_BIT_KHR 0x8
#define WGL_CONTEXT_DEBUG_BIT_ARB 0x1
#define WGL_CONTEXT_FORWARD_COMPATIBLE_BIT_ARB 0x2
#define WGL_CONTEXT_ROBUST_ACCESS_BIT_ARB 0x4
#define WGL_CONTEXT_COMPATIBILITY_PROFILE_BIT_ARB 0x2
struct opengl_context_attrs {
    int format, major, minor, flags, profile, no_error;
};
struct opengl_context {
    struct opengl_context_attrs attrs;
    int initialized;
};
struct opengl_drawable { int format; };
struct opengl_thread_data {
    struct opengl_context *compat_context, *core_context, *noerror_context;
};
static const struct opengl_context_attrs core_attrs = {.major = -1, .minor = -1, .profile = 1};
static struct opengl_thread_data data;
static struct opengl_context created, fallback_root;
static struct opengl_context_attrs observed;
static int create_calls;
static struct opengl_thread_data *get_opengl_thread_data(void) { return &data; }
static struct opengl_context *get_root_context(struct opengl_context_attrs attrs) { return &fallback_root; }
static void context_destroy(struct opengl_context *context) {}
static const struct { int broken_sharing, context_format; void (*p_context_destroy)(struct opengl_context *); }
    driver = {0, 1, context_destroy}, *driver_funcs = &driver;
static struct opengl_context *internal_context_create(struct opengl_context_attrs attrs, struct opengl_context *root)
{
    observed = attrs;
    create_calls++;
    /* Model the GLX rejection in the device log: GL's NO_ERROR bit is not
     * a request for the corresponding WGL/GLX RESET_ISOLATION creation bit. */
    if (attrs.flags & 0x8) return NULL;
    created.attrs = attrs;
    return &created;
}
/* WINE_FUNCTION */
int main(int argc, char **argv)
{
    struct opengl_context root = {{3, 4, 6, 0, 2, 0}, 1};
    struct opengl_context_attrs before;
    struct opengl_drawable drawable = {7};
    struct opengl_context *result;
    int expected = 0, expect_success = 1, null_root = 0;
    assert(argc == 2);
    if (!strcmp(argv[1], "noerror")) root.attrs.flags = 0x8;
    else if (!strcmp(argv[1], "debug")) { root.attrs.flags = 0x2; expected = 0x1; }
    else if (!strcmp(argv[1], "forward")) { root.attrs.flags = 0x1; expected = 0x2; }
    else if (!strcmp(argv[1], "robust")) { root.attrs.flags = 0x4; expected = 0x4; }
    else if (!strcmp(argv[1], "mixed")) { root.attrs.flags = 0xf; expected = 0x7; }
    else if (!strcmp(argv[1], "legacy")) { root.attrs.major = 2; root.attrs.flags = 1; expected = 1; }
    else if (!strcmp(argv[1], "uninitialized")) {
        root.initialized = 0; root.attrs.flags = 8; expected = 8; expect_success = 0;
    }
    else if (!strcmp(argv[1], "noerror-attribute")) { root.attrs.flags = 8; root.attrs.no_error = 1; }
    else if (!strcmp(argv[1], "null-root")) null_root = 1;
    else return 90;
    before = root.attrs;
    result = get_thread_context(null_root ? NULL : &root, &drawable);
    assert(create_calls == 1);
    assert(observed.flags == expected);
    assert(!!result == expect_success);
    assert(!memcmp(&root.attrs, &before, sizeof(before)));
    assert(observed.no_error == (null_root ? 0 : before.no_error));
    assert(observed.format == drawable.format);
    return 0;
}