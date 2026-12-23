"""用隔离的假编译器验证缓存策略，不依赖 Windows、SDK 或用户的真实构建目录。"""
from contextlib import redirect_stdout
from io import StringIO
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest
from unittest.mock import patch


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.build = root / 'build'
        self.site = self.build / 'backend/site-packages'
        self.cache = self.build / 'native-cache'
        self.pending = self.build / 'native-cache.next'
        self.checkout = root / 'backend/src/zhuru_wave_backend'
        self.checkout.mkdir(parents=True)
        for file in ['__main__.py', '__init__.py', 'development.py']:
            (self.checkout / file).touch()
        self.requirements = self.site.parent / 'requirements.txt'
        self.site.mkdir(parents=True)
        self.requirements.write_text('example==1')
        (root / 'scripts').mkdir()
        (root / 'scripts/build.mjs').touch()
        (root / 'backend/.python-version').write_text('3.12')
        (root / 'backend/pyproject.toml').touch()
        self.compile = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                                         'lib/compile-backend.py'))['compile_backend']
        self.calls = 0
        self.compiler = {'CL': '/O2'}
        self.build_deps = b'compiler-tool==1\n'
        self.compile.__globals__.update(BUILD=self.build, run_nuitka=self.fake_nuitka,
                                        build_requirements=lambda uv: self.build_deps,
                                        toolchain=lambda: self.compiler)
        self.binary = 'zhuru_wave_backend' + EXTENSION_SUFFIXES[0]

    def fake_nuitka(self, work, uv, requirements):
        self.assertEqual(requirements, self.build_deps)
        self.calls += 1
        report = ('<report completion="yes" mode="package">'
                  '<module name="zhuru_wave_backend" kind="CompiledPythonPackage"/>'
                  '<module name="zhuru_wave_backend._entry" kind="CompiledPythonModule"/></report>')
        (work / 'report.xml').write_text(report)
        binary = work / 'out' / self.binary
        binary.parent.mkdir()
        binary.write_bytes(f'binary-{self.calls}'.encode())
        return binary

    def install(self):
        shutil.rmtree(self.site)
        package = self.site / 'zhuru_wave_backend'
        shutil.copytree(self.checkout, package)
        driver = package / 'services/hantek'
        driver.mkdir(parents=True)
        for name in ['HTDisplayDll.dll', 'HTHardDll.dll', 'HTSoftDll.dll', 'MeasDll.dll',
                     'zv_capture.exe', 'zw_acq.exe']:
            (driver / name).touch()
        (package / 'resources').mkdir()
        (package / 'resources/rising_merge_defaults.json').touch()

    def build_once(self, force=False):
        self.install()
        with redirect_stdout(StringIO()):
            self.compile(self.site, force=force)
        if self.pending.exists():
            if self.cache.exists():
                shutil.rmtree(self.cache)
            self.pending.rename(self.cache)
        self.assertFalse((self.site / 'zhuru_wave_backend/development.py').exists())
        return (self.site / self.binary).read_bytes()

    def test_reuse_invalidation_and_force(self):
        original = self.build_once()
        (self.checkout / '__main__.py').touch()
        (self.build.parent / 'ui.vue').write_text('updated')
        self.assertEqual(self.build_once(), original)
        self.assertEqual(self.calls, 1)
        (self.checkout / '__main__.py').write_text('pass')
        self.assertEqual(self.build_once(), b'binary-2')
        self.requirements.write_text('example==2')
        self.assertEqual(self.build_once(), b'binary-3')
        self.compiler['CL'] = '/Od'
        self.assertEqual(self.build_once(), b'binary-4')
        (self.build.parent / 'scripts/build.mjs').write_text('changed')
        self.assertEqual(self.build_once(), b'binary-5')
        self.assertEqual(self.build_once(force=True), b'binary-6')
        self.assertEqual(self.build_once(), b'binary-6')

    def test_resolved_build_dependencies_invalidate_cache(self):
        self.build_once()
        self.build_deps = b'compiler-tool==2\n'
        self.assertEqual(self.build_once(), b'binary-2')
        self.assertEqual(self.build_once(), b'binary-2')
        self.assertEqual(self.calls, 2)

    def test_invalid_or_incomplete_cache_triggers_compilation(self):
        self.build_once()
        (self.cache / self.binary).write_bytes(b'damaged!')
        self.assertEqual(self.build_once(), b'binary-2')
        (self.cache / 'report.xml').unlink()
        self.assertEqual(self.build_once(), b'binary-3')
        (self.cache / 'manifest.json').write_text('bad')
        self.assertEqual(self.build_once(), b'binary-4')

    def test_stale_install_and_failed_build_do_not_poison_cache(self):
        original = self.build_once()
        self.install()
        (self.site / 'zhuru_wave_backend/__main__.py').write_text('stale')
        with self.assertRaisesRegex(RuntimeError, 'Stale application'):
            self.compile(self.site)
        with patch.dict(self.compile.__globals__, run_nuitka=lambda *a: self.fail('compiler failed')):
            with self.assertRaisesRegex(AssertionError, 'compiler failed'):
                self.build_once(force=True)
        self.assertFalse(self.pending.exists())
        self.assertEqual(self.build_once(), original)
