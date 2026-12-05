"""Regression checks for the cabinet Compression API backport injector."""
import contextlib
import hashlib
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'inject_cabinet_compressapi.py'
spec = importlib.util.spec_from_file_location('cabinet_injector', SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class CabinetInjectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.cabinet = self.root / 'dlls/cabinet'
        self.cabinet.mkdir(parents=True)
        (self.root / 'include').mkdir()
        (self.cabinet / 'cabinet.spec').write_text('24 cdecl FDITruncateCabinet(long ptr long)\n')
        (self.cabinet / 'Makefile.in').write_text('SOURCES = \\\n\tcabinet_main.c \\\n\tfdi.c\n')
        (self.root / 'include/Makefile.in').write_text('SOURCES = \\\n\tcompobj.h \\\n\tcomsvcs.idl\n')

    def run_injector(self):
        import sys
        from unittest.mock import patch
        out = io.StringIO()
        with patch.object(sys, 'argv', [str(SCRIPT), str(self.root)]), contextlib.redirect_stdout(out):
            code = module.main()
        return code, out.getvalue().strip().splitlines()[-1]

    def snapshot(self):
        return {str(p.relative_to(self.root)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.root.rglob('*') if p.is_file()}

    def test_injection_and_byte_identical_second_run(self):
        self.assertEqual(self.run_injector(), (0, 'injected'))
        first = self.snapshot()
        self.assertEqual(self.run_injector(), (0, 'already'))
        self.assertEqual(first, self.snapshot())
        for ordinal, name, decl in module.EXPORTS:
            self.assertIn(ordinal + ' stdcall ' + decl, (self.cabinet / 'cabinet.spec').read_text())
        for name, target in [('compressapi.c', self.cabinet), ('compressapi.h', self.root / 'include')]:
            self.assertEqual((target / name).read_bytes(), (Path(module.DATA) / name).read_bytes())

    def test_existing_implementation_is_preserved(self):
        self.assertEqual(self.run_injector(), (0, 'injected'))
        impl = self.cabinet / 'compressapi.c'
        header = self.root / 'include/compressapi.h'
        impl.write_text('/* existing richer implementation */\n')
        header.write_text('/* existing richer header */\n')
        before = self.snapshot()
        self.assertEqual(self.run_injector(), (0, 'already'))
        self.assertEqual(before, self.snapshot())

    def test_partial_backport_repaired_without_overwrite(self):
        self.assertEqual(self.run_injector(), (0, 'injected'))
        source = self.cabinet / 'compressapi.c'
        source.write_text('/* preserve me */\n')
        (self.root / 'include/compressapi.h').unlink()
        makefile = self.cabinet / 'Makefile.in'
        makefile.write_text(makefile.read_text().replace('\tcompressapi.c \\\n', ''))
        self.assertEqual(self.run_injector(), (0, 'injected'))
        self.assertEqual(source.read_text(), '/* preserve me */\n')
        self.assertEqual(self.run_injector(), (0, 'already'))

    def test_ordinal_conflict_fails_before_writing(self):
        spec = self.cabinet / 'cabinet.spec'
        spec.write_text(spec.read_text() + '30 stdcall UnrelatedFunction()\n')
        before = self.snapshot()
        self.assertEqual(self.run_injector(), (1, 'error'))
        self.assertEqual(before, self.snapshot())

    def test_incomplete_tree_skips_without_writing(self):
        (self.root / 'include/Makefile.in').unlink()
        before = self.snapshot()
        self.assertEqual(self.run_injector(), (0, 'skip'))
        self.assertEqual(before, self.snapshot())

    def test_stub_export_is_upgraded(self):
        p = self.cabinet / 'cabinet.spec'
        p.write_text(p.read_text() + '30 stub CreateCompressor\n')
        self.assertEqual(self.run_injector(), (0, 'injected'))
        self.assertIn('30 stdcall CreateCompressor(long ptr ptr)', p.read_text())
        self.assertEqual(self.run_injector(), (0, 'already'))


if __name__ == '__main__':
    unittest.main()
