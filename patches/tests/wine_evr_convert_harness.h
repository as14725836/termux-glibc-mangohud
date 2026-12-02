/* Minimal d3d9 shim for patches/wow64/fix_evr_dxva2.py:
 * compiles the injected video_processor_convert_copy() helper and dumps the
 * converted RGB32 pixels so the YUV maths can be checked against a reference.
 * Only the pieces the helper touches are implemented. */

/* minimal d3d9 shim so the injected helper can be compiled and exercised */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <stdint.h>
typedef unsigned char BYTE;
typedef uint32_t DWORD;
typedef int BOOL;
typedef unsigned int UINT;
typedef int INT;
typedef long LONG;
typedef long HRESULT;

typedef struct { LONG left, top, right, bottom; } RECT;
typedef struct { UINT Width, Height; DWORD Format; } D3DSURFACE_DESC;
typedef struct { INT Pitch; void *pBits; } D3DLOCKED_RECT;

typedef struct IDirect3DSurface9
{
    UINT width, height;
    DWORD format;
    BYTE *bits;
    size_t size;
    INT pitch;
} IDirect3DSurface9;

typedef struct IDirect3DDevice9
{
    int refs;
} IDirect3DDevice9;

#define S_OK          0L
#define E_NOTIMPL     0x80004001L
#define E_INVALIDARG  0x80070057L
#define FAILED(hr)    ((HRESULT)(hr) < 0)
#define TRUE 1
#define FALSE 0

#define D3DFMT_A8R8G8B8 21
#define D3DFMT_X8R8G8B8 22
#define D3DFMT_UYVY     0x59565955u
#define D3DFMT_YUY2     0x32595559u
#define D3DFMT_YV12     0x32315659u
#define D3DFMT_NV12     0x3231564eu
#define D3DFMT_I420     0x30323449u
#define D3DPOOL_DEFAULT 0
#define D3DTEXF_POINT   1
#define D3DLOCK_READONLY 0x10

#ifndef min
#define min(a, b) ((a) < (b) ? (a) : (b))
#endif

#
#define WARN(...) do { } while (0)

static unsigned int create_calls;
static unsigned int release_calls;
static IDirect3DSurface9 *last_created;

static HRESULT IDirect3DSurface9_GetDesc(IDirect3DSurface9 *surface, D3DSURFACE_DESC *desc)
{
    desc->Width = surface->width;
    desc->Height = surface->height;
    desc->Format = surface->format;
    return S_OK;
}

static HRESULT IDirect3DSurface9_LockRect(IDirect3DSurface9 *surface, D3DLOCKED_RECT *locked,
        const RECT *rect, DWORD flags)
{
    (void)rect;
    (void)flags;
    locked->Pitch = surface->pitch;
    locked->pBits = surface->bits;
    return S_OK;
}

static HRESULT IDirect3DSurface9_UnlockRect(IDirect3DSurface9 *surface)
{
    (void)surface;
    return S_OK;
}

static int IDirect3DSurface9_Release(IDirect3DSurface9 *surface)
{
    release_calls++;
    free(surface->bits);
    free(surface);
    return 0;
}

static int IDirect3DDevice9_AddRef(IDirect3DDevice9 *device)
{
    return ++device->refs;
}

static int IDirect3DDevice9_Release(IDirect3DDevice9 *device)
{
    return --device->refs;
}

static HRESULT IDirect3DDevice9_CreateOffscreenPlainSurface(IDirect3DDevice9 *device, UINT width,
        UINT height, DWORD format, DWORD pool, IDirect3DSurface9 **surface, void *shared)
{
    IDirect3DSurface9 *object;
    size_t size = (size_t)width * 4 * height;

    (void)device;
    (void)pool;
    (void)shared;

    if (!(object = calloc(1, sizeof(*object))))
        return E_INVALIDARG;
    object->width = width;
    object->height = height;
    object->format = format;
    object->pitch = (INT)(width * 4);
    object->size = size;
    object->bits = calloc(1, size);
    create_calls++;
    last_created = object;
    *surface = object;
    return S_OK;
}

static HRESULT IDirect3DDevice9_StretchRect(IDirect3DDevice9 *device, IDirect3DSurface9 *src,
        const RECT *src_rect, IDirect3DSurface9 *dst, const RECT *dst_rect, DWORD filter)
{
    LONG x, y, offset_x = 0, offset_y = 0;

    (void)device;
    (void)filter;

    if (dst_rect)
    {
        offset_x = dst_rect->left - (src_rect ? src_rect->left : 0);
        offset_y = dst_rect->top - (src_rect ? src_rect->top : 0);
    }

    for (y = src_rect ? src_rect->top : 0; y < (src_rect ? src_rect->bottom : (LONG)src->height); ++y)
        for (x = src_rect ? src_rect->left : 0; x < (src_rect ? src_rect->right : (LONG)src->width); ++x)
        {
            DWORD value = *(DWORD *)(src->bits + y * src->pitch + x * 4);
            *(DWORD *)(dst->bits + (y + offset_y) * dst->pitch + (x + offset_x) * 4) = value;
        }
    return S_OK;
}

static DWORD GetTickCount(void)
{
    return 0;
}

/* HELPER */

static IDirect3DSurface9 *make_surface(UINT w, UINT h, DWORD fmt, INT pitch, size_t bytes)
{
    IDirect3DSurface9 *s = calloc(1, sizeof(*s));

    s->width = w;
    s->height = h;
    s->format = fmt;
    s->pitch = pitch;
    s->size = bytes;
    s->bits = calloc(1, bytes);
    return s;
}

static void dump(const char *name, IDirect3DSurface9 *dst)
{
    UINT x, y;

    printf("CASE %s\n", name);
    for (y = 0; y < dst->height; ++y)
    {
        const DWORD *row = (const DWORD *)(dst->bits + y * dst->pitch);

        for (x = 0; x < dst->width; ++x)
            printf("%06lx ", (unsigned long)(row[x] & 0xffffff));
        printf("\n");
    }
}

int main(void)
{
    IDirect3DDevice9 dev;
    IDirect3DSurface9 *src, *dst;
    unsigned int i;

    dev.refs = 1;

    src = make_surface(8, 6, D3DFMT_YV12, 8, 8 * 6 + 4 * 3 * 2);
    for (i = 0; i < 48; ++i) src->bits[i] = (BYTE)((i * 7 + 16) & 0xff);
    for (i = 0; i < 12; ++i) src->bits[48 + i] = (BYTE)((i * 11 + 40) & 0xff);
    for (i = 0; i < 12; ++i) src->bits[60 + i] = (BYTE)((i * 17 + 90) & 0xff);
    dst = make_surface(8, 6, D3DFMT_X8R8G8B8, 32, 8 * 6 * 4);
    printf("RESULT %lx\n", (unsigned long)video_processor_convert_copy(&dev, src, NULL, dst, NULL));
    dump("yv12", dst);

    src->format = D3DFMT_I420;
    memset(dst->bits, 0, dst->size);
    printf("RESULT %lx\n", (unsigned long)video_processor_convert_copy(&dev, src, NULL, dst, NULL));
    dump("i420", dst);

    src = make_surface(8, 4, D3DFMT_YUY2, 16, 16 * 4);
    for (i = 0; i < 64; ++i) src->bits[i] = (BYTE)((i * 5 + 3) & 0xff);
    dst = make_surface(8, 4, D3DFMT_X8R8G8B8, 32, 8 * 4 * 4);
    printf("RESULT %lx\n", (unsigned long)video_processor_convert_copy(&dev, src, NULL, dst, NULL));
    dump("yuy2", dst);

    {
        RECT rect = {2, 1, 6, 3};

        src->format = D3DFMT_UYVY;
        dst = make_surface(8, 4, D3DFMT_X8R8G8B8, 32, 8 * 4 * 4);
        printf("RESULT %lx\n", (unsigned long)video_processor_convert_copy(&dev, src, &rect, dst, NULL));
        dump("uyvy_rect", dst);
    }

    src = make_surface(8, 6, D3DFMT_NV12, 8, 8 * 6 + 8 * 3);
    for (i = 0; i < 48; ++i) src->bits[i] = (BYTE)((i * 3 + 20) & 0xff);
    for (i = 0; i < 24; ++i) src->bits[48 + i] = (BYTE)((i * 9 + 60) & 0xff);
    dst = make_surface(8, 6, D3DFMT_X8R8G8B8, 32, 8 * 6 * 4);
    printf("RESULT %lx\n", (unsigned long)video_processor_convert_copy(&dev, src, NULL, dst, NULL));
    dump("nv12", dst);

    src->format = D3DFMT_X8R8G8B8;
    printf("REJECT %lx\n", (unsigned long)video_processor_convert_copy(&dev, src, NULL, dst, NULL));

    printf("STATS creates=%u releases=%u frames=%u refs=%d\n",
            create_calls, release_calls, evr_convert_frames, dev.refs);
    return 0;
}
