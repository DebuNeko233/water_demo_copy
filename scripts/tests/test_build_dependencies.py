"""原生构建依赖及其缓存边界。测试运行在隔离的发行解释器内。"""
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location(
    'backend_compiler', Path(__file__).resolve().parents[1] / 'lib/compile-backend.py')
compiler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compiler)


class BuildDependencies(unittest.TestCase):
    def test_only_build_group_is_synced_to_private_compiler(self):
        requirements = b'compiler-tool==1\n'
        with patch.object(compiler.subprocess, 'check_output', return_value=requirements) as export:
            resolved = compiler.build_requirements('uv')
        args = export.call_args.args[0]
        self.assertEqual(args[args.index('--only-group')+1], 'build')
        self.assertIn('--locked', args)
        self.assertIn('--no-emit-project', args)
        with tempfile.TemporaryDirectory() as folder, patch.object(compiler.subprocess, 'run') as run:
            work = Path(folder)
            (work / 'out').mkdir()
            (work / 'out' / (compiler.PACKAGE + compiler.EXTENSION_SUFFIXES[0])).touch()
            compiler.run_nuitka(work, 'uv', resolved)
            create, sync, compile_call = run.call_args_list
            python = work / 'tools/Scripts/python.exe'
            self.assertEqual(create.args[0][-1], work / 'tools')
            self.assertEqual(sync.args[0], ['uv', 'pip', 'sync', '--python', python, '-'])
            self.assertEqual(sync.kwargs['input'], requirements)
            self.assertEqual(compile_call.args[0][:4], [python, '-I', '-m', 'nuitka'])

    def test_resolved_build_dependencies_affect_cache_key(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(compiler, 'toolchain', return_value={}):
            root = Path(folder)
            for file in ('scripts/build.mjs', 'backend/pyproject.toml', 'backend/.python-version',
                         'build/backend/requirements.txt'):
                path = root / file
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            with patch.object(compiler, 'BUILD', root / 'build'):
                source = root / 'src'
                source.mkdir()
                key = compiler.cache_key(source, b'tool==1')
                self.assertEqual(key, compiler.cache_key(source, b'tool==1'))
                self.assertNotEqual(key, compiler.cache_key(source, b'tool==2'))
