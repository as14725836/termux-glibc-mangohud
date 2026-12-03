#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
termux-glibc wine: 让 d3d9 StretchRect 接受 SYSTEMMEM（CPU 访问）源表面（幂等锚点注入）

背景：MF EVR 的 mixer 需要 IDirect3DSurface9，而 I420 平面 YUV 在 wined3d 里建不出表面，
所以兼容路径是把帧在 CPU 上转成 RGB32 写进 D3DPOOL_SYSTEMMEM 表面。
但 dlls/d3d9/device.c 的 StretchRect 会直接拒绝带 CPU 访问标志的源表面。

之前为了绕开这条检查，我们在 mixer 里每帧额外做一次 IDirect3DDevice9::UpdateSurface 上传到
DEFAULT 表面；实测会偶发整进程卡死（所有线程 futex_wait，音频也停）——因为视频流线程在
wined3d 里额外提交了一次封锁等待，和 swapchain 线程互相咬住。

这里把这层检查收窄为“只拒绝纹理级表面”：离屏纯表面（texture == NULL，D3DPOOL_SYSTEMMEM）
允许作为 StretchRect 源；wined3d 的 wined3d_device_context_blt() 内部会用 load_location
把系统内存数据上传，不需要额外的提交。

用法: python3 fix_d3d9_stretchrect_sysmem.py <wine-source-root>
"""
import os
import sys

MARK = "termux_d3d9_stretch_sysmem"
TARGET = "dlls/d3d9/device.c"

BS = chr(92)
NL = BS + "n"

OLD = (
    "    if (src_desc.access & WINED3D_RESOURCE_ACCESS_CPU)\n"
    "    {\n"
    '        WARN("Source resource is not in DEFAULT pool.' + NL + '");\n'
    "        goto done;\n"
    "    }"
)

NEW = (
    "    /* @@MARK@@: SYSTEMMEM offscreen plain surfaces are valid blit sources for us: the EVR\n"
    "     * CPU fallback writes frames there and wined3d uploads them inside the blit itself.\n"
    "     * Texture level surfaces stay restricted as before. */\n"
    "    if ((src_desc.access & WINED3D_RESOURCE_ACCESS_CPU) && src->texture)\n"
    "    {\n"
    '        WARN("Source resource is not in DEFAULT pool.' + NL + '");\n'
    "        goto done;\n"
    "    }"
)


def log(msg):
    print("[d3d9-stretch-sysmem] %s" % msg)


def read_file(path):
    try:
        with open(path, "r", encoding="utf-8", errors="surrogateescape") as fp:
            return fp.read()
    except OSError:
        return None


def write_file(path, text):
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as fp:
        fp.write(text)


def patch_device_c(root):
    path = os.path.join(root, TARGET)
    text = read_file(path)
    if text is None:
        return "missing %s" % TARGET
    if MARK in text:
        return "already patched"
    if text.count(OLD) != 1:
        return "anchor-miss (StretchRect source check)"
    write_file(path, text.replace(OLD, NEW.replace("@@MARK@@", MARK), 1))
    return "patched"


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.getcwd()
    if not os.path.isdir(os.path.join(root, "dlls")):
        log("WARN: %s 不像 wine 源码根目录，跳过" % root)
        return 0
    try:
        result = patch_device_c(root)
    except Exception as exc:
        result = "ERROR %s" % exc
    log("%-22s %s" % (TARGET, result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
