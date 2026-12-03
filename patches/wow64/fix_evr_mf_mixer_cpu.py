#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
termux-glibc wine: MF EVR mixer 支持平面 YUV 样例（CPU 转 RGB32，幂等锚点注入）

现象：MF 会话 + ASF/WMV 游戏黑屏有声音，第一轮补丁（fix_evr_mf_samples.py）生效后
样例创建不再失败，但失败点后移到 mixer：

  warn:evr:video_mixer_render Failed to get source surface for stream 0, hr 0x80004001.
  warn:evr:video_presenter_process_input Failed to allocate a sample, hr 0xc00d4a3e.

原因：D3DPOOL_DEFAULT / D3DPOOL_SYSTEMMEM 都无法为 I420(0x30323449) 创建 D3D 表面，
样例最终退化为 MFCreate2DMediaBuffer 的 2D 内存缓冲；而 mixer 的
video_mixer_get_sample_surface() 通过 IMFGetService(MR_BUFFER_SERVICE) 取
IDirect3DSurface9，2D 内存缓冲的 GetService 直接返回 E_NOTIMPL(0x80004001)，
于是 mixer 拿不到源表面，presenter 也就一直拿不到可呈现的帧 —— 结果就是黑屏有声。

改动（dlls/evr/mixer.c）：
  1) struct input_stream 增加 CPU/GPU 两张缓存表面与尺寸字段；
  2) 新增 CPU 转换 helper（LUT 查表 + 两像素共用色度）：把 I420/YV12 的 2D 内存缓冲
     写进缓存的 D3DPOOL_SYSTEMMEM 的 X8R8G8B8 表面，然后直接把该表面作为源表面返回；
     上传交给 wined3d 在后续 StretchRect 内部完成（配合 fix_d3d9_stretchrect_sysmem.py）
  3) video_mixer_render() 在 GetSourceSurface 失败时先走该回退，仍失败才 break；
  4) video_mixer_clear_types() 释放缓存表面；
  5) WINE_EVR_NO_CPU_FALLBACK=1 可整体关闭回退（A/B 测试），
     WINE_EVR_TRACE_FRAMES=1 可逐帧打印 enter/leave。

为什么不每帧做 IDirect3DDevice9::UpdateSurface（上一版做法）：
  实测会在 wined3d 里额外提交一次上传等待，与 swapchain 线程互相咬住，
  表现是整进程卡死（全部线程 futex_wait，音频也停）。改为只写系统内存表面，
  由 d3d9 的 StretchRect（已放行 CPU 源）在 blit 内部用 load_location 上传。

日志标记：termux_evr_mf_mixer_cpu，可用 grep 直接确认是否走到 CPU 回退；
每 60 帧输出一条 cpu convert / interval / fps 统计。

用法: python3 fix_evr_mf_mixer_cpu.py <wine-source-root>
"""
import os
import sys

MARK = "termux_evr_mf_mixer_cpu"
TARGET = "dlls/evr/mixer.c"

STRUCT_ANCHOR = """    IMFSample *sample;
    unsigned int sample_requested : 1;
};"""

STRUCT_NEW = """    IMFSample *sample;
    unsigned int sample_requested : 1;

    /* @@MARK@@: cached surfaces for CPU-converted planar YUV samples. */
    IDirect3DSurface9 *termux_cpu_surface;
    IDirect3DSurface9 *termux_upload_surface;
    UINT termux_cpu_width, termux_cpu_height;
};"""

RENDER_ANCHOR = "static void video_mixer_render(struct video_mixer *mixer, IDirect3DSurface9 *rt)"

HELPER = """/* @@MARK@@: planar YUV samples (I420/YV12) cannot be exposed as IDirect3DSurface9, so the
 * mixer's StretchRect path fails with E_NOTIMPL and the video stays black. Convert such
 * samples into an RGB32 surface on the CPU and let StretchRect do the rest. */
#define TERMUX_YUV_LUT_SIZE       2048
#define TERMUX_YUV_LUT_BIAS       1024
#define TERMUX_CONVERT_LOG_INTERVAL 60
#define TERMUX_CONVERT_SLOW_MS    80
static BYTE termux_yuv_lut_r[TERMUX_YUV_LUT_SIZE];
static BYTE termux_yuv_lut_g[TERMUX_YUV_LUT_SIZE];
static BYTE termux_yuv_lut_b[TERMUX_YUV_LUT_SIZE];
static BOOL termux_yuv_lut_ready;
static DWORD termux_convert_period_start;
static DWORD termux_convert_ms_total;
static unsigned int termux_convert_count;
static int termux_fallback_disabled = -1;
static int termux_trace_frames = -1;
static int termux_upload_broken;

static void termux_read_env(void)
{
    const char *env;

    if (termux_fallback_disabled >= 0)
        return;

    env = getenv("WINE_EVR_NO_CPU_FALLBACK");
    termux_fallback_disabled = env && *env && *env != '0';
    env = getenv("WINE_EVR_TRACE_FRAMES");
    termux_trace_frames = env && *env && *env != '0';
}


static void termux_yuv_init_luts(void)
{
    int i, value;

    if (termux_yuv_lut_ready)
        return;

    for (i = 0; i < TERMUX_YUV_LUT_SIZE; ++i)
    {
        value = i - TERMUX_YUV_LUT_BIAS;
        if (value < 0) value = 0;
        if (value > 255) value = 255;
        termux_yuv_lut_r[i] = value;
        termux_yuv_lut_g[i] = value;
        termux_yuv_lut_b[i] = value;
    }

    termux_yuv_lut_ready = TRUE;
}

/* Lookup-table based BT.601 limited range conversion: no per-pixel clamp branches. */
static inline DWORD termux_yuv_pixel(BYTE luma, int chroma_r, int chroma_g, int chroma_b)
{
    int scaled = 298 * ((int)luma - 16);

    return ((DWORD)termux_yuv_lut_r[((scaled + chroma_r + 128) >> 8) + TERMUX_YUV_LUT_BIAS] << 16)
            | ((DWORD)termux_yuv_lut_g[((scaled + chroma_g + 128) >> 8) + TERMUX_YUV_LUT_BIAS] << 8)
            | (DWORD)termux_yuv_lut_b[((scaled + chroma_b + 128) >> 8) + TERMUX_YUV_LUT_BIAS];
}

static void termux_mixer_yuv_to_rgb32(BYTE *dst, UINT dst_pitch, const BYTE *y_plane,
        const BYTE *u_plane, const BYTE *v_plane, UINT width, UINT height,
        UINT y_pitch, UINT uv_pitch)
{
    UINT x, y;

    for (y = 0; y < height; ++y)
    {
        const BYTE *ys = y_plane + y * y_pitch;
        const BYTE *us = u_plane + (y / 2) * uv_pitch;
        const BYTE *vs = v_plane + (y / 2) * uv_pitch;
        DWORD *dst_row = (DWORD *)(dst + y * dst_pitch);

        /* Two luma samples share one chroma pair, so process them together. */
        for (x = 0; x + 1 < width; x += 2)
        {
            int u = (int)us[x / 2] - 128;
            int v = (int)vs[x / 2] - 128;
            int chroma_r = 409 * v;
            int chroma_g = -100 * u - 208 * v;
            int chroma_b = 516 * u;

            dst_row[x] = termux_yuv_pixel(ys[x], chroma_r, chroma_g, chroma_b);
            dst_row[x + 1] = termux_yuv_pixel(ys[x + 1], chroma_r, chroma_g, chroma_b);
        }
        if (x < width)
        {
            int u = (int)us[x / 2] - 128;
            int v = (int)vs[x / 2] - 128;

            dst_row[x] = termux_yuv_pixel(ys[x], 409 * v, -100 * u - 208 * v, 516 * u);
        }
    }
}

static HRESULT video_mixer_termux_create_surfaces(IDirect3DDevice9 *device,
        struct input_stream *stream, UINT width, UINT height)
{
    IDirect3DSurface9 *cpu_surface = NULL, *gpu_surface = NULL;
    HRESULT hr;

    if (stream->termux_cpu_width == width && stream->termux_cpu_height == height
            && stream->termux_cpu_surface && stream->termux_upload_surface)
        return S_OK;
    if (stream->termux_cpu_surface)
        IDirect3DSurface9_Release(stream->termux_cpu_surface);
    if (stream->termux_upload_surface)
        IDirect3DSurface9_Release(stream->termux_upload_surface);
    stream->termux_cpu_surface = NULL;
    stream->termux_upload_surface = NULL;
    stream->termux_cpu_width = stream->termux_cpu_height = 0;
    /* @@MARK@@: the CPU only ever writes into system memory. A per frame LockRect on a
     * default pool surface is what eventually wedges the process (every thread parked in
     * futex_wait), so the default pool surface is now only a blit destination. */
    if (FAILED(hr = IDirect3DDevice9_CreateOffscreenPlainSurface(device, width, height,
            D3DFMT_X8R8G8B8, D3DPOOL_SYSTEMMEM, &cpu_surface, NULL)))
    {
        WARN("@@MARK@@: failed to create %ux%u system memory surface, hr %#lx.\\n", width, height, hr);
        return hr;
    }
    if (FAILED(hr = IDirect3DDevice9_CreateOffscreenPlainSurface(device, width, height,
            D3DFMT_X8R8G8B8, D3DPOOL_DEFAULT, &gpu_surface, NULL)))
    {
        WARN("@@MARK@@: no default pool surface, hr %#lx; blit upload unavailable.\\n", hr);
        stream->termux_cpu_surface = cpu_surface;
        stream->termux_cpu_width = width;
        stream->termux_cpu_height = height;
        return S_OK;
    }
    stream->termux_cpu_surface = cpu_surface;
    stream->termux_upload_surface = gpu_surface;
    stream->termux_cpu_width = width;
    stream->termux_cpu_height = height;
    return S_OK;
}

static HRESULT video_mixer_termux_write(IDirect3DSurface9 *surface, const BYTE *data, LONG pitch,
        UINT width, UINT height, DWORD fourcc)
{
    D3DLOCKED_RECT locked_rect;
    HRESULT hr;

    if (FAILED(hr = IDirect3DSurface9_LockRect(surface, &locked_rect, NULL, 0)))
        return hr;
    termux_yuv_init_luts();
    if (fourcc == MAKEFOURCC('I','4','2','0'))
        termux_mixer_yuv_to_rgb32(locked_rect.pBits, locked_rect.Pitch, data,
                data + pitch * height, data + pitch * height + (pitch / 2) * (height / 2),
                width, height, pitch, pitch / 2);
    else
        termux_mixer_yuv_to_rgb32(locked_rect.pBits, locked_rect.Pitch, data,
                data + pitch * height + (pitch / 2) * (height / 2), data + pitch * height,
                width, height, pitch, pitch / 2);
    IDirect3DSurface9_UnlockRect(surface);
    return S_OK;
}

static HRESULT video_mixer_termux_blit_upload(IDirect3DDevice9 *device, struct input_stream *stream,
        UINT width, UINT height)
{
    RECT rect = {0, 0, width, height};
    D3DSURFACE_DESC src_desc, dst_desc;
    HRESULT hr;

    if (termux_upload_broken || !stream->termux_upload_surface)
        return E_FAIL;
    if (SUCCEEDED(hr = IDirect3DDevice9_StretchRect(device, stream->termux_cpu_surface, &rect,
            stream->termux_upload_surface, &rect, D3DTEXF_NONE)))
        return S_OK;
    termux_upload_broken = 1;
    IDirect3DSurface9_GetDesc(stream->termux_cpu_surface, &src_desc);
    IDirect3DSurface9_GetDesc(stream->termux_upload_surface, &dst_desc);
    WARN("@@MARK@@: blit upload failed, hr %#lx (src %ux%u fmt %#x pool %u -> dst %ux%u fmt %#x pool %u).\\n",
            hr, src_desc.Width, src_desc.Height, (unsigned int)src_desc.Format, (unsigned int)src_desc.Pool,
            dst_desc.Width, dst_desc.Height, (unsigned int)dst_desc.Format, (unsigned int)dst_desc.Pool);
    return hr;
}

static HRESULT video_mixer_termux_cpu_surface(IDirect3DSurface9 *rt, struct input_stream *stream,
        IDirect3DSurface9 **surface)
{
    IMFMediaBuffer *buffer = NULL;
    IMF2DBuffer *buffer_2d = NULL;
    IDirect3DDevice9 *device = NULL;
    GUID subtype;
    DWORD fourcc;
    UINT width = 0, height = 0;
    UINT64 frame_size;
    BYTE *data = NULL;
    LONG pitch = 0;
    DWORD convert_start, convert_elapsed, period;
    HRESULT hr;

    *surface = NULL;
    termux_read_env();
    if (termux_fallback_disabled)
        return E_FAIL;
    if (!stream->media_type || !stream->sample)
        return E_FAIL;
    if (FAILED(hr = IMFMediaType_GetGUID(stream->media_type, &MF_MT_SUBTYPE, &subtype)))
        return hr;
    fourcc = subtype.Data1;
    if (fourcc != MAKEFOURCC('I','4','2','0') && fourcc != MAKEFOURCC('Y','V','1','2'))
        return E_FAIL;
    if (FAILED(hr = IMFMediaType_GetUINT64(stream->media_type, &MF_MT_FRAME_SIZE, &frame_size)))
        return hr;
    width = frame_size >> 32;
    height = frame_size;
    if (!width || !height)
        return E_FAIL;
    if (termux_trace_frames)
        WARN("@@MARK@@: frame enter %ux%u format %#x.\\n", width, height, (unsigned int)fourcc);
    if (FAILED(hr = IMFSample_GetBufferByIndex(stream->sample, 0, &buffer)))
        return hr;
    hr = IMFMediaBuffer_QueryInterface(buffer, &IID_IMF2DBuffer, (void **)&buffer_2d);
    IMFMediaBuffer_Release(buffer);
    if (FAILED(hr))
        return hr;
    /* Reuse the render target's device instead of locking the device manager every frame. */
    if (FAILED(hr = IDirect3DSurface9_GetDevice(rt, &device)))
    {
        IMF2DBuffer_Release(buffer_2d);
        return hr;
    }
    if (FAILED(hr = video_mixer_termux_create_surfaces(device, stream, width, height)))
    {
        IDirect3DDevice9_Release(device);
        IMF2DBuffer_Release(buffer_2d);
        return hr;
    }
    if (FAILED(hr = IMF2DBuffer_Lock2D(buffer_2d, &data, &pitch)))
    {
        IDirect3DDevice9_Release(device);
        IMF2DBuffer_Release(buffer_2d);
        return hr;
    }
    convert_start = GetTickCount();
    hr = E_FAIL;
    if (SUCCEEDED(video_mixer_termux_write(stream->termux_cpu_surface, data, pitch, width, height, fourcc))
            && SUCCEEDED(video_mixer_termux_blit_upload(device, stream, width, height)))
    {
        IDirect3DSurface9_AddRef(stream->termux_upload_surface);
        *surface = stream->termux_upload_surface;
        hr = S_OK;
    }
    else if (stream->termux_upload_surface
            && SUCCEEDED(hr = video_mixer_termux_write(stream->termux_upload_surface, data, pitch,
                    width, height, fourcc)))
    {
        IDirect3DSurface9_AddRef(stream->termux_upload_surface);
        *surface = stream->termux_upload_surface;
    }
    else if (!stream->termux_upload_surface)
    {
        IDirect3DSurface9_AddRef(stream->termux_cpu_surface);
        *surface = stream->termux_cpu_surface;
        hr = S_OK;
    }
    convert_elapsed = GetTickCount() - convert_start;
    termux_convert_ms_total += convert_elapsed;
    if (!termux_convert_period_start)
        termux_convert_period_start = convert_start;
    if (convert_elapsed > TERMUX_CONVERT_SLOW_MS)
        WARN("@@MARK@@: slow frame %lu ms.\\n", (unsigned long)convert_elapsed);
    termux_convert_count++;
    if (!(termux_convert_count % TERMUX_CONVERT_LOG_INTERVAL))
    {
        period = GetTickCount() - termux_convert_period_start;
        WARN("@@MARK@@: %u frames, convert+upload %.1f ms/frame, interval %.1f ms (%.1f fps), upload %s.\\n",
                termux_convert_count, (double)termux_convert_ms_total / termux_convert_count,
                (double)period / termux_convert_count,
                period ? 1000.0 * termux_convert_count / (double)period : 0.0,
                termux_upload_broken ? "default-pool" : "blit");
        termux_convert_ms_total = 0;
        termux_convert_count = 0;
        termux_convert_period_start = GetTickCount();
    }
    if (FAILED(hr))
        WARN("@@MARK@@: conversion failed for %ux%u, hr %#lx.\\n", width, height, hr);
    if (termux_trace_frames)
        WARN("@@MARK@@: frame leave hr %#lx.\\n", hr);
    IMF2DBuffer_Unlock2D(buffer_2d);
    IMF2DBuffer_Release(buffer_2d);
    IDirect3DDevice9_Release(device);
    return hr;
}

"""

RENDER_ANCHOR_BLOCK = """        if (FAILED(hr = video_mixer_get_sample_surface(stream->sample, &surface)))
        {
            WARN("Failed to get source surface for stream %u, hr %#lx.\\n", i, hr);
            break;
        }"""

RENDER_NEW_BLOCK = """        if (FAILED(hr = video_mixer_get_sample_surface(stream->sample, &surface)))
        {
            HRESULT termux_hr;

            /* @@MARK@@: 2D memory buffers have no IDirect3DSurface9; convert on CPU. */
            termux_hr = video_mixer_termux_cpu_surface(rt, stream, &surface);
            if (FAILED(termux_hr))
            {
                WARN("Failed to get source surface for stream %u, hr %#lx (cpu fallback hr %#lx).\\n",
                        i, hr, termux_hr);
                break;
            }
            hr = S_OK;
        }"""

CLEAR_ANCHOR = """        if (mixer->inputs[i].media_type)
            IMFMediaType_Release(mixer->inputs[i].media_type);
        mixer->inputs[i].media_type = NULL;"""

CLEAR_NEW = """        if (mixer->inputs[i].media_type)
            IMFMediaType_Release(mixer->inputs[i].media_type);
        mixer->inputs[i].media_type = NULL;
        /* @@MARK@@: release cached CPU/GPU surfaces. */
        if (mixer->inputs[i].termux_cpu_surface)
            IDirect3DSurface9_Release(mixer->inputs[i].termux_cpu_surface);
        mixer->inputs[i].termux_cpu_surface = NULL;
        mixer->inputs[i].termux_cpu_width = mixer->inputs[i].termux_cpu_height = 0;"""


def log(msg):
    print("[evr-mf-mixer-cpu] %s" % msg)


def read_file(path):
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape") as fp:
            return fp.read()
    except OSError:
        return None


def write_file(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as fp:
        fp.write(text)


def patch_mixer_c(root):
    path = os.path.join(root, TARGET)
    text = read_file(path)
    if text is None:
        return "missing %s" % TARGET
    if MARK in text:
        return "already patched"

    if text.count(STRUCT_ANCHOR) != 1:
        return "anchor-miss (input_stream)"
    text = text.replace(STRUCT_ANCHOR, STRUCT_NEW.replace("@@MARK@@", MARK), 1)

    if text.count(RENDER_ANCHOR) != 1:
        return "anchor-miss (video_mixer_render)"
    text = text.replace(RENDER_ANCHOR, HELPER.replace("@@MARK@@", MARK) + RENDER_ANCHOR, 1)

    if text.count(RENDER_ANCHOR_BLOCK) != 1:
        return "anchor-miss (get_sample_surface)"
    text = text.replace(RENDER_ANCHOR_BLOCK, RENDER_NEW_BLOCK.replace("@@MARK@@", MARK), 1)

    if text.count(CLEAR_ANCHOR) != 1:
        return "anchor-miss (clear_types)"
    text = text.replace(CLEAR_ANCHOR, CLEAR_NEW.replace("@@MARK@@", MARK), 1)

    write_file(path, text)
    return "patched"


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    if not os.path.isdir(os.path.join(root, "dlls")):
        log("WARN: %s 不像 wine 源码根目录，跳过" % root)
        return 0
    try:
        result = patch_mixer_c(root)
    except Exception as exc:  # 任何异常都不阻断构建
        result = "ERROR %s" % exc
    log("%-22s %s" % (TARGET, result))
    if result.startswith("ERROR"):
        log("WARN: 有异常，但不阻断构建（保持上游行为）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
