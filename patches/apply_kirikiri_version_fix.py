#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Kirikiri version.dll WoW64 fix (as14725836/wine@b0da728).

Source commit: ntdll: add 32-bit worker to fix Kirikiri version.dll under WoW64
Branch: upgrade/dwproton-11.0-17

Why a semantic injector instead of a git patch: this workflow builds Wine/Proton
trees from 9.x, 10.x and 11.x with slightly different loader.c layouts.  The
upstream patch anchors on line numbers that only match wine 11.0.  This injector
anchors on stable code fragments, applies both hunks independently, and is
idempotent.  If a tree does not contain the expected anchor it reports no-match
instead of failing the build.

Applied hunks (32-bit ntdll only, guarded by #ifndef _WIN64):
  1. Insert struct vpatch_worker + vpatch_thread + vpatch_version_dll after the
     load_native_dll doc comment, before the function definition.
  2. Call vpatch_version_dll(*pwm) after a successful build_module() inside
     load_native_dll().

Usage: apply_kirikiri_version_fix.py <wine-source-dir> [--dry-run]
Last line of output: injected | already | no-match | error
"""
import io
import os
import re
import sys

MARK = "vpatch_version_dll"

HELPERS = r'''/* ===== [vpatch] Kirikiri version.dll fix, 32-bit wow64 only =====
 * SOLUTION.md: native version.dll waits for compressed-section unpacking via
 * Dr0-3 + VEH + PAGE_GUARD. Under WoW64 the DR writes are silently dropped, so
 * FUN_10005860 (symbol resolve + tTVPXP3Archive vtable rewrite) never runs and
 * the game stays Japanese.
 *
 * Verified fix: wait until [0x7C53D0] == 0x1FBCCB40 (unpack signature), then
 * call FUN_10005860 directly. We do this from a small 32-bit wine thread that
 * we spawn when version.dll is loaded and mapped (before its DllMain runs), so
 * the guest function is executed in the correct 32-bit wow64 environment.
 * No guest-code patching and no on-disk changes.
 */
#ifndef _WIN64
struct vpatch_worker
{
    void *base;       /* version.dll image base (guest address) */
    DWORD tid;
};

static DWORD CALLBACK vpatch_thread( LPVOID arg )
{
    struct vpatch_worker *w = arg;
    volatile DWORD *ready = (volatile DWORD *)0x7C53D0;
    volatile DWORD *g_eat = (volatile DWORD *)((char *)w->base + 0xF9D0);
    void (__stdcall *resolve)(void) = (void (__stdcall *)(void))((char *)w->base + 0x5860);
    LARGE_INTEGER delay;
    int i;

    delay.QuadPart = -100000;  /* 10 ms */
    WARN("vpatch: worker started, base=%p ready=%p resolve=%p\n", w->base, ready, resolve);
    for (i = 0; i < 6000; i++)  /* 60 s */
    {
        if (*ready == 0x1FBCCB40)
        {
            if (*g_eat)  /* already resolved by someone else */
            {
                WARN("vpatch: already resolved (g_eat=%08x), exit\n", *g_eat);
                return 0;
            }
            WARN("vpatch: ready=%08x, calling FUN_10005860\n", *ready);
            resolve();
            WARN("vpatch: FUN_10005860 returned, g_eat=%08x\n", *g_eat);
            return 0;
        }
        NtDelayExecution(FALSE, &delay);
    }
    WARN("vpatch: timeout waiting for unpack (ready=%08x)\n", *ready);
    return 0;
}

static void vpatch_version_dll( WINE_MODREF *wm )
{
    static struct vpatch_worker worker;
    HANDLE thread = NULL;
    CLIENT_ID cid;

    if (wm->ldr.BaseDllName.Length != 22 ||
        memcmp(wm->ldr.BaseDllName.Buffer, L"version.dll", 11 * sizeof(WCHAR)))
        return;
    if (worker.base) return;  /* only once */

    /* Verify this is the Kirikiri hijack dll we expect (hook bytes at RVA 0x51B3). */
    if (memcmp((char *)wm->ldr.DllBase + 0x51B3, "\xe8\xf8\x03\x00\x00", 5))
    {
        WARN("vpatch: version.dll hook bytes unexpected, skip\n");
        return;
    }

    worker.base = wm->ldr.DllBase;
    if (RtlCreateUserThread(NtCurrentProcess(), NULL, FALSE, 0, 0, 0,
                            (PRTL_THREAD_START_ROUTINE)vpatch_thread, &worker,
                            &thread, &cid) != STATUS_SUCCESS)
    {
        WARN("vpatch: failed to create worker thread\n");
        worker.base = NULL;
        return;
    }
    WARN("vpatch: version.dll at %p: worker thread created (tid %u)\n",
         worker.base, (unsigned)(ULONG_PTR)cid.UniqueThread);
    NtClose(thread);
}
#endif

'''

# Anchor hunk 1: insert helpers after the load_native_dll doc comment,
# immediately before the function definition.
LOAD_NATIVE_DOC = re.compile(
    r'(?P<doc>[ \t]*/\*+\s*\n[ \t]*\*\s*load_native_dll\s+\(internal\)\s*\n'
    r'[ \t]*\*+/\s*\n)'
    r'(?P<ind>[ \t]*)static\s+NTSTATUS\s+load_native_dll\s*\('
)

# Anchor hunk 2: build_module() call + following unmap inside load_native_dll.
BUILD_MODULE = re.compile(
    r'(?P<ind>[ \t]*)(?P<call>if\s*\(\s*NT_SUCCESS\s*\(\s*status\s*\)\s*\)\s*'
    r'status\s*=\s*build_module\s*\([^;]*?\);)\s*\n'
    r'(?P<unmap>(?P=ind)if\s*\(\s*status\s*&&\s*module\s*\)\s*'
    r'NtUnmapViewOfSection\s*\()'
)

CALL_BLOCK = (
    '#ifndef _WIN64\n'
    '    if (NT_SUCCESS(status) && *pwm) vpatch_version_dll( *pwm );\n'
    '#endif\n'
)


def inject_helpers(src):
    if MARK in src:
        return src, 'already'
    m = LOAD_NATIVE_DOC.search(src)
    if not m:
        return src, 'no-match'
    # Insert after the doc comment, before the indented function definition.
    pos = m.start('ind')
    src = src[:pos] + HELPERS + src[pos:]
    return src, 'injected'


def inject_call(src):
    if 'vpatch_version_dll( *pwm )' in src:
        return src, 'already'
    m = BUILD_MODULE.search(src)
    if not m:
        return src, 'no-match'
    # Keep the original build_module() text verbatim; insert our block between
    # it and the unmap line.  Do not rewrite continuation-line indentation.
    pos = m.start('unmap')
    src = src[:pos] + CALL_BLOCK + src[pos:]
    return src, 'injected'


def main():
    dry = '--dry-run' in sys.argv
    args = [a for a in sys.argv[1:] if a != '--dry-run']
    if not args:
        print('error: missing wine source dir')
        print('error')
        return
    root = args[0]
    loader = os.path.join(root, 'dlls', 'ntdll', 'loader.c')
    if not os.path.isfile(loader):
        print('error: loader.c not found under', root)
        print('error')
        return
    src = io.open(loader, encoding='utf-8', errors='surrogateescape').read()
    src1, st1 = inject_helpers(src)
    src2, st2 = inject_call(src1)
    states = (st1, st2)
    if 'injected' in states:
        state = 'injected'
    elif states == ('already', 'already'):
        state = 'already'
    else:
        state = 'no-match'
    print('helpers:', st1)
    print('call:', st2)
    if state == 'injected' and not dry:
        io.open(loader, 'w', encoding='utf-8', errors='surrogateescape').write(src2)
    print(state)


if __name__ == '__main__':
    main()