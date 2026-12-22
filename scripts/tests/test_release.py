"""Exercise the build-only package policy without invoking a C compiler."""
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
import runpy
import tempfile
import unittest

helpers = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'lib/compile-backend.py'))


class PackageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.site = Path(folder.name)
        self.package = self.site / 'sample_backend'
        self.package.mkdir()

    def test_reject_compilation_outside_staging(self):
        file = self.package / 'development.py'
        file.write_bytes(b'original')
        with self.assertRaisesRegex(RuntimeError, 'staging'):
            helpers['compile_backend'](self.site)
        self.assertEqual(file.read_bytes(), b'original')

    def test_only_exact_launchers_and_production_assets(self):
        binary = self.site / ('sample_backend' + EXTENSION_SUFFIXES[0])
        binary.write_bytes(b'fixture')
        driver = self.package / 'services/hantek'
        driver.mkdir(parents=True)
        for name in ['HTDisplayDll.dll', 'HTHardDll.dll', 'HTSoftDll.dll', 'MeasDll.dll',
                     'zv_capture.exe', 'zw_acq.exe']:
            (driver / name).touch()
        (self.package / 'resources').mkdir()
        (self.package / 'resources/rising_merge_defaults.json').touch()
        (self.package / '__init__.py').write_bytes(helpers['bootstrap'](binary.name))
        (self.package / '__main__.py').write_bytes(helpers['LAUNCHER'])
        audit = helpers['audit_package']
        audit(self.site)
        audit(self.package / '..')
        for name in ['development.py', 'services/rule.pyc', 'backup.zip', 'services/other.dll']:
            with self.subTest(name=name):
                leak = self.package / name
                leak.touch()
                with self.assertRaises(RuntimeError):
                    audit(self.site)
        audit(self.package / '..')
                leak.unlink()
        (self.package / '__main__.py').write_bytes(b'pass')
        with self.assertRaisesRegex(RuntimeError, 'launcher'):
            audit(self.site)
        audit(self.package / '..')

    def test_compiler_report_must_cover_exactly_the_production_modules(self):
        for name in ['__init__.py', '__main__.py', 'development.py']:
            (self.package / name).touch()
        expected = helpers['expected_modules'](self.package)
        self.assertEqual(expected, {'sample_backend', 'sample_backend._entry'})
        report = self.site / 'report.xml'
        valid = ('<report completion="yes" mode="package">'
                 '<module name="sample_backend" kind="CompiledPythonPackage"/>'
                 '<module name="sample_backend._entry" kind="CompiledPythonModule"/></report>')
        report.write_text(valid)
        helpers['verify_report'](report, expected)
        for key, value in [('yes', 'no'), ('_entry', 'development'), ('CompiledPythonModule', 'Uncompiled')]:
            report.write_text(valid.replace(key, value))
            with self.assertRaises(RuntimeError):
                helpers['verify_report'](report, expected)
