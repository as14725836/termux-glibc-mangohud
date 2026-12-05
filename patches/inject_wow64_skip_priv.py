#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Wow64: skip ring3 privileged instructions (Themida anti-debug) instead of
endlessly raising EXCEPTION_PRIV_INSTRUCTION.

Some packers (Themida) execute privileged instructions (cli/sti/hlt/in/out/
mov crX,drX) from 32-bit ring3 and rely on their own SEH handler to step over
them.  Under Wine's experimental wow64 the GPF (code 0x0d) is converted to
EXCEPTION_PRIV_INSTRUCTION, dispatched to 32-bit SEH, but the adjusted context
is not always written back -> the same instruction faults again -> infinite
loop (wow64cpu.dll + 0x1110 repeating) and eventually module-table corruption
(rtl_rb_tree_put failed).

This injector adds a tiny helper to dlls/wow64/syscall.c that reads the
faulting 32-bit instruction, advances Eip and returns STATUS_SUCCESS without
raising the exception.  Only unambiguous privileged opcodes are stepped over.
It is a no-op on trees that already contain it.

Usage: python3 inject_wow64_skip_priv.py <wine-src-root>
Prints injected / already / skip as the last line.
"""

import os
import sys

REL = os.path.join("dlls", "wow64", "syscall.c")
MARKER = "wow64_skip_priv_instruction"

HELPER = r"""
/* Wine hack: step over ring3 privileged instructions used by packers. */
static BOOL wow64_skip_priv_instruction( I386_CONTEXT *ctx )
{
    BYTE instr[8];
    SIZE_T read = 0;
    DWORD len = 0;

    if (NtReadVirtualMemory( GetCurrentProcess(), (void *)(ULONG_PTR)ctx->Eip,
                             instr, sizeof(instr), &read ) || read == 0)
        return FALSE;

    switch (instr[0])
    {
    case 0xfa: /* cli */
    case 0xfb: /* sti */
    case 0xf4: /* hlt */
    case 0x6c: case 0x6d: case 0x6e: case 0x6f: /* ins/outs */
    case 0xec: case 0xed: case 0xee: case 0xef: /* in/out dx */
        len = 1;
        break;
    case 0xe4: case 0xe5: case 0xe6: case 0xe7: /* in/out imm */
        len = 2;
        break;
    case 0x0f:
        if (read >= 2 && instr[1] >= 0x20 && instr[1] <= 0x23)
            len = 3; /* mov crX/drX */
        break;
    default:
        return FALSE;
    }
    ctx->Eip += len;
    return TRUE;
}

"""

CALL = r"""        if (code == 0x0d && wow64_skip_priv_instruction( &ctx32.i386 ))
        {
            TRACE( "skipping privileged instruction at %08lx\n", ctx32.i386.Eip - 1 );
            pBTCpuSetContext( GetCurrentThread(), GetCurrentProcess(), NULL, &ctx32.i386 );
            return STATUS_SUCCESS;
        }
"""

FUNC_ANCHOR = "NTSTATUS WINAPI Wow64RaiseException( int code, EXCEPTION_RECORD *rec )"
IF_ANCHOR = "        if (code == -1) break;"


def log(msg):
    print(msg)


def read_text(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8", "surrogateescape")


def write_text(path, data):
    with open(path, "wb") as f:
        f.write(data.encode("utf-8", "surrogateescape"))


def main():
    if len(sys.argv) < 2:
        print("usage: inject_wow64_skip_priv.py <wine-src-root>")
        return 2
    root = os.path.abspath(sys.argv[1])
    path = os.path.join(root, REL)
    if not os.path.isfile(path):
        log("wow64/syscall.c: not present, skip")
        print("skip")
        return 0
    text = read_text(path)
    if MARKER in text:
        log("wow64/syscall.c: skip-priv helper already present")
        print("already")
        return 0
    if FUNC_ANCHOR not in text or IF_ANCHOR not in text:
        log("wow64/syscall.c: anchors not found, skip")
        print("skip")
        return 0

    text = text.replace(FUNC_ANCHOR, HELPER + FUNC_ANCHOR, 1)
    text = text.replace(IF_ANCHOR, IF_ANCHOR + "\n" + CALL.rstrip("\n"), 1)
    write_text(path, text)
    log("wow64/syscall.c: injected privileged-instruction skip helper")
    print("injected")
    return 0


if __name__ == "__main__":
    sys.exit(main())