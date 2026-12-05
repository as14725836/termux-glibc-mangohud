# -*- coding: utf-8 -*-
"""Cap Valve/WoW64 SEH unwind loops.

GCR.exe under the FEX WoW64 build raises EXCEPTION_GUARD_PAGE, then Wine's
virtual_unwind() reports the same unknown-PC frame forever: the loop in
call_seh_handlers() keeps re-unwinding without the control PC ever moving,
producing millions of "virtual_unwind backtrace ... unknown module" warnings
and freezing startup.

v2: stop as soon as the unwind PC stops advancing (the actual symptom), keep
the 4096 frame hard cap, keep the non-progressing EstablisherFrame/SP checks,
and emit a WARN beacon after 64 frames so a live run shows whether this code
is really executing.
"""
import sys
from pathlib import Path

MARK = 'WINE_SEH_UNWIND_LOOP_CAP_V2'
OLD_MARK = 'WINE_SEH_UNWIND_LOOP_CAP */'
CAP = 4096
STUCK_LIMIT = 3


def build_loop_new():
    return (
        '    for (;;)\n'
        '    {\n'
        '        if (++unwind_count > %d)\n'
        '        {\n'
        '            ERR( "seh unwind loop: too many frames, aborting\\n" );\n'
        '            break;\n'
        '        }\n'
        '        if (last_pc && (ULONG64)(ULONG_PTR)dispatch.ControlPc == last_pc)\n'
        '        {\n'
        '            if (++stuck_pc > %d)\n'
        '            {\n'
        '                WARN( "seh unwind loop: pc not advancing at %%p (%%u frames), aborting\\n",\n'
        '                      (void *)dispatch.ControlPc, unwind_count );\n'
        '                break;\n'
        '            }\n'
        '        }\n'
        '        else\n'
        '        {\n'
        '            stuck_pc = 0;\n'
        '            last_pc = (ULONG64)(ULONG_PTR)dispatch.ControlPc;\n'
        '        }\n'
        '        if (unwind_count == 64)\n'
        '            WARN( "seh unwind cap active: %%u frames at pc %%p\\n", unwind_count,\n'
        '                  (void *)dispatch.ControlPc );\n'
        '        status = virtual_unwind( UNW_FLAG_EHANDLER,' % (CAP, STUCK_LIMIT)
    )


def build_done_new(sp):
    return (
        '    unwind_done:\n'
        '        if (!dispatch.EstablisherFrame) break;\n'
        '        if (unwind_count > 1 && (ULONG64)dispatch.EstablisherFrame <= last_frame)\n'
        '        {\n'
        '            WARN( "seh unwind loop: frame stopped progressing (%%I64x <= %%I64x)\\n",\n'
        '                  (ULONG64)dispatch.EstablisherFrame, last_frame );\n'
        '            break;\n'
        '        }\n'
        '        if ((ULONG64)dispatch.EstablisherFrame == last_frame && (ULONG64)' + sp + ' == last_sp)\n'
        '        {\n'
        '            WARN( "seh unwind loop: repeated frame %%I64x sp %%I64x\\n",\n'
        '                  (ULONG64)dispatch.EstablisherFrame, (ULONG64)' + sp + ' );\n'
        '            break;\n'
        '        }\n'
        '        last_frame = (ULONG64)dispatch.EstablisherFrame;\n'
        '        last_sp = (ULONG64)' + sp + ';\n'
    )


def vars_for(kind):
    follow = (
        '    ULONG64 last_frame = 0, last_sp = 0, last_pc = 0; /* ' + MARK + ' */\n'
        '    unsigned int unwind_count = 0, stuck_pc = 0;\n'
    )
    if kind in ('arm64ec', 'arm64'):
        return follow, 'context.Sp'
    return follow, 'context.Rsp'


def strip_old(src, kind):
    """Remove the v1 injection so this run upgrades in place."""
    if OLD_MARK not in src:
        return src
    sp = 'context.Sp' if kind == 'arm64ec' else 'context.Rsp'
    old_vars = (
        '    ULONG64 last_frame = 0, last_sp = 0; /* WINE_SEH_UNWIND_LOOP_CAP */\n'
        '    unsigned int unwind_count = 0;\n'
    )
    old_loop = (
        '    for (;;)\n'
        '    {\n'
        '        if (++unwind_count > 4096)\n'
        '        {\n'
        '            ERR( "seh unwind loop: too many frames, aborting\\n" );\n'
        '            break;\n'
        '        }\n'
        '        status = virtual_unwind( UNW_FLAG_EHANDLER,'
    )
    src = src.replace(old_vars, '')
    src = src.replace(old_loop, '    for (;;)\n    {\n        status = virtual_unwind( UNW_FLAG_EHANDLER,')
    src = src.replace(build_done_new(sp), '    unwind_done:\n        if (!dispatch.EstablisherFrame) break;\n')
    return src


def cap_file(path, kind):
    src = path.read_text(errors='surrogateescape')
    if MARK in src:
        return 'already'
    src = strip_old(src, kind)
    marker = 'NTSTATUS call_seh_handlers( EXCEPTION_RECORD *rec, CONTEXT *orig_context )'
    if kind in ('arm64ec', 'arm64'):
        var_old = '    NTSTATUS status;\n    ULONG_PTR frame;\n    DWORD res;\n'
    else:
        var_old = '    NTSTATUS status;\n    ULONG_PTR frame, nested_frame;\n    DWORD res;\n'
    follow, sp = vars_for(kind)
    i = src.find(marker)
    if i < 0:
        return 'no-match:func'
    j = src.find(var_old, i)
    if j < 0 or j > i + 1500:
        return 'no-match:vars'
    src = src[:j] + var_old + follow + src[j + len(var_old):]
    loop_old = '    for (;;)\n    {\n        status = virtual_unwind( UNW_FLAG_EHANDLER,'
    if loop_old not in src:
        return 'no-match:loop'
    src = src.replace(loop_old, build_loop_new(), 1)
    done_old = '    unwind_done:\n        if (!dispatch.EstablisherFrame) break;\n'
    if done_old not in src:
        return 'no-match:done'
    src = src.replace(done_old, build_done_new(sp), 1)
    path.write_text(src, errors='surrogateescape')
    return 'injected'


def main():
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path('.')
    statuses = []
    for name, kind in (('signal_arm64.c', 'arm64'), ('signal_arm64ec.c', 'arm64ec'),
                       ('signal_x86_64.c', 'x86_64')):
        p = root / 'dlls' / 'ntdll' / name
        if not p.is_file():
            statuses.append('%s:skip' % name)
            continue
        statuses.append('%s:%s' % (name, cap_file(p, kind)))
    print('valve seh unwind loop cap: ' + ' '.join(statuses))
    print(' '.join(s.split(':', 1)[1] for s in statuses))
    ok = all(s.endswith((':injected', ':already', ':skip')) for s in statuses)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
