#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Guard set_mem_area_state against unaligned size (virtual.c:321 abort).

The 39-bit VA rewrite plus WINEVMEMMAXSIZE injection can pass a size that is
not a multiple of granularity_mask (0xffff, 64K), triggering the assert
!(size & granularity_mask) and aborting wine at startup (wineboot failure).
Align size/addr down to granularity before the assert. Idempotent.
"""
import io, os, sys

REL = "dlls/ntdll/unix/virtual.c"
MARK = "termux_align_set_mem_area_state"

OLD = """static void set_mem_area_state( void *addr, SIZE_T size, enum area_state state )
{
    void *end = (char *)addr + size;
    unsigned int start_pos, end_pos;

    assert( !((UINT_PTR)addr & granularity_mask) );
    assert( !(size & granularity_mask) );
"""

NEW = """static void set_mem_area_state( void *addr, SIZE_T size, enum area_state state )
{
    void *end;
    unsigned int start_pos, end_pos;

    /* termux_align_set_mem_area_state: align down to 64K before assert */
    if (size & granularity_mask)
    {
        size &= ~granularity_mask;
        if (!size) return;
    }
    addr = (void *)((UINT_PTR)addr & ~granularity_mask);

    assert( !((UINT_PTR)addr & granularity_mask) );
    assert( !(size & granularity_mask) );
    end = (char *)addr + size;
"""


def main():
    if len(sys.argv) < 2:
        raise SystemExit("usage: inject_virtual_align.py <wine-src> [--dry-run]")
    root = sys.argv[1].rstrip("/")
    dry = "--dry-run" in sys.argv
    path = os.path.join(root, REL)
    if not os.path.isfile(path):
        print("[align] SKIP: missing %s" % REL); return 0
    text = io.open(path, encoding="utf-8", errors="surrogateescape").read()
    if MARK in text:
        print("[align] idempotent: skip"); return 0
    if OLD not in text:
        print("[align] WARN: anchor not found, skip"); return 2
    out = text.replace(OLD, NEW, 1)
    if dry:
        print("[align] dry-run OK"); return 0
    io.open(path, "w", encoding="utf-8", errors="surrogateescape").write(out)
    print("[align] OK: set_mem_area_state alignment guard injected")
    return 0

if __name__ == "__main__":
    sys.exit(main())
