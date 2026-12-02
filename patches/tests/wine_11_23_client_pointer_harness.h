/* Dependency stubs for compiling Wine 11.23's context capability setup. */
#include <assert.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned int UINT;
typedef unsigned int GLenum;
typedef unsigned char BOOLEAN;
typedef unsigned char GLubyte;
typedef int GLint;
typedef int BOOL;
#define TRUE 1
#define FALSE 0
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define TRACE(...) ((void)0)
#define WARN(...) ((void)0)
#define FIXME(...) ((void)0)
#define GL_VERSION 1
#define GL_CONTEXT_PROFILE_MASK 2
#define GL_CONTEXT_FLAGS 3
#define GL_BACK 4
#define GL_FRONT 5
#define PFD_DOUBLEBUFFER 1
#define GL_MESA_map_buffer_client_pointer 0
#define GL_ARB_buffer_storage 1
#define GL_EXT_memory_object_fd 2
#define GL_EXT_memory_object_win32 3
#define GL_EXT_semaphore_fd 4
#define GL_EXT_semaphore_win32 5
#define WGL_EXT_extensions_string 6
#define WGL_EXT_swap_control 7
#define GL_EXTENSION_COUNT 8
#define MIN_GL_EXTENSION 0
#define MAX_GL_EXTENSION 5
#define MIN_WGL_EXTENSION 6
#define MAX_WGL_EXTENSION 7
#define ALL_GL_CLIENT_EXTS USE_GL_EXT(GL_ARB_buffer_storage) USE_GL_EXT(GL_EXT_memory_object_fd)
#define ALL_WGL_EXTS USE_GL_EXT(WGL_EXT_extensions_string)
struct opengl_context_attrs { int format, major, minor, flags, profile, no_error; };
struct opengl_client_context {
    struct opengl_context_attrs attrs;
    char version_str[64];
    BOOLEAN extensions[GL_EXTENSION_COUNT];
};
struct opengl_context {
    struct opengl_context_attrs attrs;
    BOOLEAN extensions[GL_EXTENSION_COUNT];
    struct opengl_client_context *client_context;
    unsigned int draw_buffers[1], read_buffer;
    BOOL initialized;
};
struct opengl_funcs {
    const GLubyte *(*p_glGetString)(GLenum);
    void (*p_glGetIntegerv)(GLenum, GLint *);
    void (*p_glAddClientPointerRangeMESA)(void);
    void (*p_glReleaseClientPointerRangeMESA)(void);
};
static struct opengl_context root;
static int advertised = 1;
static const GLubyte *get_string(GLenum name) { return (const GLubyte *)"4.6 test-driver"; }
static void get_integer(GLenum name, GLint *value) { *value = name == GL_CONTEXT_FLAGS ? 8 : 2; }
static void mesa_entrypoint(void) {}
static struct opengl_funcs display_funcs = {get_string, get_integer, mesa_entrypoint, mesa_entrypoint};
static const struct { struct { unsigned int dwFlags; } pfd; } pixel_formats[] = {{{PFD_DOUBLEBUFFER}}};
static const BOOLEAN enabled_extensions[GL_EXTENSION_COUNT] = {1,1,1,1,1,1,1,1};
static const struct { const char *name; } all_extensions[GL_EXTENSION_COUNT] = {{0}};
static struct opengl_context *get_root_context(struct opengl_context_attrs attrs) { return &root; }
static struct opengl_client_context *opengl_client_context_from_client(struct opengl_client_context *client)
{
    return client;
}
static void parse_version(const char *version, int *major, int *minor) { *major = 4; *minor = 6; }
static void parse_current_extensions(int major, BOOLEAN *extensions)
{
    extensions[GL_MESA_map_buffer_client_pointer] = advertised;
    extensions[GL_ARB_buffer_storage] = TRUE;
}
#define lstrcpynA(destination, source, count) strncpy(destination, source, count)
/* WINE_FUNCTION */
int main(int argc, char **argv)
{
    struct opengl_client_context client = {0};
    struct opengl_context context = {.attrs = {.format = 1}, .client_context = &client};
    int expected = 0;
    assert(argc == 2);
    if (!strcmp(argv[1], "missing-add")) display_funcs.p_glAddClientPointerRangeMESA = NULL;
    else if (!strcmp(argv[1], "missing-release")) display_funcs.p_glReleaseClientPointerRangeMESA = NULL;
    else if (!strcmp(argv[1], "missing-both")) {
        display_funcs.p_glAddClientPointerRangeMESA = NULL;
        display_funcs.p_glReleaseClientPointerRangeMESA = NULL;
    }
    else if (!strcmp(argv[1], "complete")) expected = 1;
    else if (!strcmp(argv[1], "unadvertised")) advertised = 0;
    else return 90;
    opengl_context_init(&context);
    assert(context.extensions[GL_MESA_map_buffer_client_pointer] == expected);
    /* Unrelated capabilities, query flags and ordinary context setup survive. */
    assert(context.extensions[GL_ARB_buffer_storage] && client.extensions[GL_ARB_buffer_storage]);
    assert(context.attrs.flags == 8 && client.attrs.flags == 8);
    assert(context.attrs.major == 4 && context.attrs.minor == 6);
    assert(context.initialized && context.read_buffer == GL_BACK);
    return 0;
}