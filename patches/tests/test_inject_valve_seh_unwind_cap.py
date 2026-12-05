"""Idempotency/coverage for the Valve SEH unwind cap injector."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]

ARM64EC = '''NTSTATUS call_seh_handlers( EXCEPTION_RECORD *rec, CONTEXT *orig_context )
{
    DISPATCHER_CONTEXT_ARM64EC dispatch;
    ARM64EC_NT_CONTEXT context;
    NTSTATUS status;
    ULONG_PTR frame;
    DWORD res;
    context.AMD64_Context = *orig_context;
    for (;;)
    {
        status = virtual_unwind( UNW_FLAG_EHANDLER, &dispatch, &context, need_backtrace( rec->ExceptionCode ) );
        if (status != STATUS_SUCCESS) return status;
    unwind_done:
        if (!dispatch.EstablisherFrame) break;
        if (!is_valid_arm64ec_frame( dispatch.EstablisherFrame )) break;
        if (dispatch.LanguageHandler) { break; }
        else while (is_valid_frame( (ULONG_PTR)teb_frame ) && (ULONG64)teb_frame < context.Sp) { break; }
    }
}
'''

X86 = '''NTSTATUS call_seh_handlers( EXCEPTION_RECORD *rec, CONTEXT *orig_context )
{
    DISPATCHER_CONTEXT dispatch;
    CONTEXT context;
    NTSTATUS status;
    ULONG_PTR frame, nested_frame;
    DWORD res;
    context = *orig_context;
    for (;;)
    {
        status = virtual_unwind( UNW_FLAG_EHANDLER, &dispatch, &context, need_backtrace( rec->ExceptionCode ) );
        if (status != STATUS_SUCCESS) return status;
    unwind_done:
        if (!dispatch.EstablisherFrame) break;
        if (!is_valid_frame( dispatch.EstablisherFrame )) break;
        if (dispatch.LanguageHandler) { break; }
        else while (is_valid_frame( (ULONG_PTR)teb_frame ) && (ULONG64)teb_frame < context.Rsp) { break; }
    }
}
'''


class ValveSehUnwindCapTest(unittest.TestCase):
    def _run(self, files):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d = root / 'dlls' / 'ntdll'
            d.mkdir(parents=True)
            for name, text in files.items():
                (d / name).write_text(text)
            r = subprocess.run(
                [sys.executable, str(ROOT / 'inject_valve_seh_unwind_cap.py'), str(root)],
                text=True, capture_output=True,
            )
            outs = {name: (d / name).read_text() for name in files}
            return r, outs

    def test_inject_and_idempotent(self):
        files = {'signal_arm64.c': ARM64EC, 'signal_arm64ec.c': ARM64EC, 'signal_x86_64.c': X86}
        r, outs = self._run(files)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('injected', r.stdout)
        for name, text in outs.items():
            self.assertIn('WINE_SEH_UNWIND_LOOP_CAP', text)
            self.assertIn('unwind_count > 4096', text)
            self.assertIn('STATUS_GUARD_PAGE_VIOLATION', text)
            self.assertIn('return STATUS_SUCCESS', text)
            self.assertIn('call_teb_handlers', text)
            self.assertIn('dispatch.LanguageHandler = NULL', text)
            self.assertIn('pc not advancing', text)
            self.assertIn('seh unwind cap active', text)
            self.assertIn('last_pc', text)
            self.assertNotIn('backtrace_count', text)
        r2, outs2 = self._run(outs)
        self.assertIn('already', r2.stdout)
        self.assertEqual(outs, outs2)

    def test_no_match_fails(self):
        r, _ = self._run({'signal_arm64ec.c': 'int unrelated;\n'})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('no-match', r.stdout)


if __name__ == '__main__':
    unittest.main()