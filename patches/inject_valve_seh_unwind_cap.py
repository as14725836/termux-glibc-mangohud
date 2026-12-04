# -*- coding: utf-8 -*-
"""Cap Valve/WoW64 SEH unwind loops.

GCR.exe under the FEX WoW64 build raises EXCEPTION_GUARD_PAGE, then Wine's
virtual_unwind() reports the same unknown-PC frame forever. call_seh_handlers()
only stopped at the TIB stack base, so a corrupted frame produced millions of
"virtual_unwind backtrace ... unknown module" warnings and froze startup.

This injector is intentionally anchored to Valve Wine 10's signal_arm64ec.c
and signal_x86_64.c. It adds a per-dispatch frame cap and detects repeated
non-progressing EstablisherFrame/StackPointer pairs.
"""
import sys
from pathlib import Path

MARK = 'WINE_SEH_UNWIND_LOOP_CAP'
CAP = 4096

OLD_LOG = '''        else
            WINE_BACKTRACE_LOG( "%p: unknown module.\\n", (void *)pc );
'''
NEW_LOG = '''        else if (backtrace_count++ < 64)
            WINE_BACKTRACE_LOG( "%p: unknown module.\\n", (void *)pc );
'''
OLD_LOG_RIP = OLD_LOG.replace('(void *)pc', '(void *)context->Rip')
NEW_LOG_RIP = NEW_LOG.replace('(void *)pc', '(void *)context->Rip')


def build_done_new(sp):
    return (
        '    unwind_done:\n'
        '        if (!dispatch.EstablisherFrame) break;\n'
        '        if (unwind_count > 1 && (ULONG64)dispatch.EstablisherFrame <= last_frame)\n'
        '        {\n'
        '            WARN( "seh unwind loop: frame stopped progressing (%I64x <= %I64x)\\n",\n'
        '                  (ULONG64)dispatch.EstablisherFrame, last_frame );\n'
        '            break;\n'
        '        }\n'
        '        if ((ULONG64)dispatch.EstablisherFrame == last_frame && (ULONG64)' + sp + ' == last_sp)\n'
        '        {\n'
        '            WARN( "seh unwind loop: repeated frame %I64x sp %I64x\\n",\n'
        '                  (ULONG64)dispatch.EstablisherFrame, (ULONG64)' + sp + ' );\n'
        '            break;\n'
        '        }\n'
        '        last_frame = (ULONG64)dispatch.EstablisherFrame;\n'
        '        last_sp = (ULONG64)' + sp + ';\n'
    )


def cap_file(path, kind):
    src = path.read_text(errors='surrogateescape')
    if MARK in src:
        return 'already'

    marker = 'NTSTATUS call_seh_handlers( EXCEPTION_RECORD *rec, CONTEXT *orig_context )'
    if kind == 'arm64ec':
        var_old = '''    NTSTATUS status;
    ULONG_PTR frame;
    DWORD res;
'''
        var_new = '''    NTSTATUS status;
    ULONG_PTR frame;
    DWORD res;
    ULONG64 last_frame = 0, last_sp = 0; /* WINE_SEH_UNWIND_LOOP_CAP */
    unsigned int unwind_count = 0, backtrace_count = 0;
'''
        sp = 'context.Sp'
    else:
        var_old = '''    NTSTATUS status;
    ULONG_PTR frame, nested_frame;
    DWORD res;
'''
        var_new = '''    NTSTATUS status;
    ULONG_PTR frame, nested_frame;
    DWORD res;
    ULONG64 last_frame = 0, last_sp = 0; /* WINE_SEH_UNWIND_LOOP_CAP */
    unsigned int unwind_count = 0, backtrace_count = 0;
'''
        sp = 'context.Rsp'

    i = src.find(marker)
    if i < 0:
        return 'no-match:func'
    j = src.find(var_old, i)
    if j < 0 or j > i + 1500:
        return 'no-match:vars'
    src = src[:j] + var_new + src[j + len(var_old):]

    loop_old = '''    for (;;)
    {
        status = virtual_unwind( UNW_FLAG_EHANDLER,'''
    loop_new = '''    for (;;)
    {
        if (++unwind_count > %d)
        {
            ERR( "seh unwind loop: too many frames, aborting\\n" );
            break;
        }
        status = virtual_unwind( UNW_FLAG_EHANDLER,''' % CAP
    if loop_old not in src:
        return 'no-match:loop'
    src = src.replace(loop_old, loop_new, 1)

    done_old = '''    unwind_done:
        if (!dispatch.EstablisherFrame) break;
'''
    if done_old not in src:
        return 'no-match:done'
    src = src.replace(done_old, build_done_new(sp), 1)

    if kind == 'arm64ec':
        if OLD_LOG in src:
            src = src.replace(OLD_LOG, NEW_LOG, 1)
    else:
        if OLD_LOG_RIP in src:
            src = src.replace(OLD_LOG_RIP, NEW_LOG_RIP, 1)

    path.write_text(src, errors='surrogateescape')
    return 'injected'


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    statuses = []
    for name, kind in (('signal_arm64ec.c', 'arm64ec'), ('signal_x86_64.c', 'x86_64')):
        p = root / 'dlls' / 'ntdll' / name
        if not p.is_file():
            statuses.append('%s:skip' % name)
            continue
        statuses.append('%s:%s' % (name, cap_file(p, kind)))
    print('valve seh unwind loop cap: ' + ' '.join(statuses))
    print(' '.join(s.split(':', 1)[1] for s in statuses))
    return 0 if all(s.endswith(':injected') or s.endswith(':already') or s.endswith(':skip') for s in statuses) else 1


if __name__ == '__main__':
    sys.exit(main())