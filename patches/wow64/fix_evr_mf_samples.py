#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
termux-glibc wine: Media Foundation 视频渲染器的样例分配兜底（幂等锚点注入）

现象：部分游戏（MF 会话 + ASF/WMV 媒体）黑屏但有声音。日志证据：
  trace:dxva2:device_manager_processor_service_CreateSurface ... 1920, 1080, 0, 808596553, ...
        # 808596553 = 0x30323449 = 'I420'，即样例表面格式就是平面 YUV
  warn:evr:sample_allocator_create_samples Unable to allocate 2 samples.
  warn:mfplat:session_append_node          Failed to initialize sample allocator ... hr 0x8876086c
        # 0x8876086c = D3DERR_INVALIDCALL：wined3d 不接受把 I420/YV12 这类平面 YUV
        #              当成 D3DPOOL_DEFAULT 的 offscreen plain surface 来创建
后果：输出节点（video stream sink）初始化失败，节点加不进 MF 会话，
      视频流整条不建立，音频流照常播放 => 黑屏有声。

改动（dlls/evr/sample.c, sample_allocator_create_samples()）：
  1) D3DPOOL_DEFAULT 建面失败时不再直接放弃，先 WARN 出 subtype/尺寸/格式/hr；
  2) 用 D3DPOOL_SYSTEMMEM 重试（CPU 侧表面，wined3d 允许平面 YUV）；
     mixer 的 VideoProcessBlt 走 CPU YUV->RGB32 转换（fix_evr_dxva2.py 的 helper），
     因此系统内存表面也能正常出图；
  3) 仍失败才回退 MFCreate2DMediaBuffer，避免整个输出节点被踢出会话。

用法: python3 fix_evr_mf_samples.py <wine-source-root>
"""
import os
import re
import sys

MARK = "termux_evr_mf_samples"
TARGET = "dlls/evr/sample.c"

PATTERN = re.compile(
    r"(?P<i>[ \t]*)if \(service\)\n"
    r"(?:.*?)\n"
    r"(?P=i)\}[ \t]*\n"
    r"(?P=i)else\n"
    r"(?P=i)\{\n"
    r"(?P=i)[ \t]*hr = MFCreate2DMediaBuffer\(width, height, format, FALSE, &buffer\);\n"
    r"(?P=i)\}",
    re.DOTALL,
)

NEW_BLOCK = """\
{i}if (service)
{i}{{
{i}    /* @@MARK@@: wined3d 拒绝把平面 YUV(I420/YV12) 当作 D3DPOOL_DEFAULT 的
{i}       offscreen plain surface，直接失败会让 MF 输出节点加不进会话（黑屏有声）。
{i}       这里先给 SYSTEMMEM 的 CPU 表面，让 mixer 的 CPU YUV->RGB32 转换接管；
{i}       仍失败才退回 2D 系统内存缓冲，至少保证会话能建起来。 */
{i}    hr = IDirectXVideoProcessorService_CreateSurface(service, width, height,
{i}            0, format, D3DPOOL_DEFAULT, 0, DXVA2_VideoProcessorRenderTarget, &surface, NULL);
{i}    if (FAILED(hr))
{i}    {{
{i}        WARN("@@MARK@@: D3DPOOL_DEFAULT surface %ux%u format %#x (%s) failed, hr %#lx, retrying with SYSTEMMEM.\\n",
{i}                width, height, format, debugstr_guid(&subtype), hr);
{i}        hr = IDirectXVideoProcessorService_CreateSurface(service, width, height,
{i}                0, format, D3DPOOL_SYSTEMMEM, 0, DXVA2_VideoProcessorRenderTarget, &surface, NULL);
{i}    }}
{i}    if (SUCCEEDED(hr))
{i}    {{
{i}        hr = MFCreateDXSurfaceBuffer(&IID_IDirect3DSurface9, (IUnknown *)surface, FALSE, &buffer);
{i}        IDirect3DSurface9_Release(surface);
{i}    }}
{i}    else
{i}    {{
{i}        WARN("@@MARK@@: system memory surface %ux%u format %#x (%s) failed, hr %#lx, using a 2D buffer.\\n",
{i}                width, height, format, debugstr_guid(&subtype), hr);
{i}        hr = MFCreate2DMediaBuffer(width, height, format, FALSE, &buffer);
{i}    }}
{i}}}
{i}else
{i}{{
{i}    hr = MFCreate2DMediaBuffer(width, height, format, FALSE, &buffer);
{i}}}"""


def log(msg):
    print("[evr-mf-samples] %s" % msg)


def read_file(path):
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape") as fp:
            return fp.read()
    except OSError:
        return None


def write_file(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as fp:
        fp.write(text)


def patch_sample_c(root):
    path = os.path.join(root, TARGET)
    text = read_file(path)
    if text is None:
        return "missing %s" % TARGET
    if MARK in text:
        return "already patched"

    match = PATTERN.search(text)
    if match is None:
        return "anchor-miss (sample_allocator_create_samples)"

    block = NEW_BLOCK.replace("@@MARK@@", MARK).format(i=match.group("i"))
    text = text[:match.start()] + block + text[match.end():]
    write_file(path, text)
    return "patched"


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()

    if not os.path.isdir(os.path.join(root, "dlls")):
        log("WARN: %s 不像 wine 源码根目录，跳过" % root)
        return 0

    try:
        result = patch_sample_c(root)
    except Exception as exc:  # 任何异常都不阻断构建
        result = "ERROR %s" % exc

    log("%-22s %s" % (TARGET, result))
    if result.startswith("ERROR"):
        log("WARN: 有异常，但不阻断构建（保持上游行为）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
