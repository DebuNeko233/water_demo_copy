"""Compile the installed application in a private build directory, never the checkout."""
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

BUILD = Path(__file__).resolve().parents[2] / 'build'
PACKAGE = 'sample_backend'


# CPython -m 先查找包，再取 __main__ 的代码对象。单独的 pyd 不提供 get_code。
# 两个固定入口均由构建生成，扩展名只取自当前解释器，禁止从配置加载路径。
def bootstrap(binary):
    return f"""import importlib.util as loader
from pathlib import Path
import sys
spec = loader.spec_from_file_location(__name__, Path(__file__).resolve().parents[1] / {binary!r})
module = loader.module_from_spec(spec)
sys.modules[__name__] = module
spec.loader.exec_module(module)
""".encode('ascii')


LAUNCHER = b"""import sys
if len(sys.argv) != 1:
    raise SystemExit("This build only supports managed startup")
from ._entry import main
main()
"""


def expected_modules(package):
    names = set()
    for file in package.rglob('*.py'):
        relative = file.relative_to(package)
        if relative == Path('development.py'):
            continue
        if relative == Path('__main__.py'):
            relative = Path('_entry.py')
        parts = relative.with_suffix('').parts
        if parts[-1] == '__init__':
            parts = parts[:-1]
        names.add('.'.join((PACKAGE, *parts)))
    return names


def verify_report(report, expected):
    root = ElementTree.parse(report).getroot()
    modules = {m.attrib['name']: m.attrib['kind'] for m in root.findall('module')}
    if root.get('completion') != 'yes' or root.get('mode') != 'package':
        raise RuntimeError('Nuitka compilation incomplete')
    uncompiled = {name for name, kind in modules.items()
                  if kind not in ('CompiledPythonPackage', 'CompiledPythonModule')}
    problems = (set(modules) ^ expected) | uncompiled
    if problems:
        raise RuntimeError(f'Unexpected Nuitka coverage: {sorted(problems)}')
    print(f'[build] Verified native compilation of {len(expected)} application modules')


def audit_package(site):
    # Windows 临时目录可能使用 RUNNER~1 等短路径。先统一父路径，再检查包本身的链接。
    site = site.resolve(strict=True)
    package = site / PACKAGE
    binaries = [site / (PACKAGE + suffix) for suffix in EXTENSION_SUFFIXES]
    binary, = [f for f in binaries if f.is_file()]
    if package.resolve() != package or binary.resolve() != binary:
        raise RuntimeError('Application package must not be linked')
    if set(site.glob('sample_backend*')) != {package, binary} or binary.stat().st_size == 0:
        raise RuntimeError('Unexpected application package or binary')
    entries = {'__init__.py': bootstrap(binary.name), '__main__.py': LAUNCHER}
    for name, content in entries.items():
        if (package / name).read_bytes() != content:
            raise RuntimeError('Unexpected launcher: ' + name)
    assets = {'services/zv_project.dll', 'services/zv_writer.exe'}
    expected = {'resources/rising_merge_defaults.json'} | {
        'services/hantek/' + name for name in ('HTDisplayDll.dll', 'HTHardDll.dll',
        'HTSoftDll.dll', 'MeasDll.dll', 'zv_capture.exe', 'zw_acq.exe')}
    files = {p.relative_to(package).as_posix() for p in package.rglob('*') if p.is_file()}
    if not expected <= files or files - expected - assets - entries.keys():
        raise RuntimeError(f'Invalid application payload: {sorted((files ^ expected) - assets - entries.keys())}')
    print('[build] Application payload verified:', binary.name)


def compile_backend(site):
    site = site.resolve(strict=True)
    package = site / PACKAGE
    if (not site.is_relative_to(BUILD.resolve()) or site.name != 'site-packages'
            or package.resolve() != package or not (package / 'development.py').is_file()):
        raise RuntimeError('Expected a fresh staging install under build/')
    checkout = BUILD.parent / 'backend/src' / PACKAGE
    expected = expected_modules(checkout)
    if expected_modules(package) != expected:
        raise RuntimeError('Installed backend differs from source module list')

    with tempfile.TemporaryDirectory(dir=BUILD, prefix='compile-') as work:
        path = Path(work)
        source = path / PACKAGE
        for file in package.rglob('*.py'):
            relative = file.relative_to(package)
            if relative == Path('development.py'):
                continue
            if file.read_bytes() != (checkout / relative).read_bytes():
                raise RuntimeError('Stale application module: ' + str(relative))
            target = source / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
        (source / '__main__.py').rename(source / '_entry.py')
        args = [sys.executable, '-I', '-m', 'nuitka', '--mode=package', '--jobs=4',
                '--output-dir=out', '--report=report.xml']
        if sys.platform == 'win32':
            args.append('--msvc=latest')
        subprocess.run([*args, PACKAGE], cwd=path, check=True)
        verify_report(path / 'report.xml', expected)
        extensions = [path / 'out' / (PACKAGE + suffix) for suffix in EXTENSION_SUFFIXES]
        binary, = [f for f in extensions if f.is_file()]
        shutil.copyfile(binary, site / binary.name)
        binary_name = binary.name

    # 只清理发行副本。保留默认参数、采集组件和可选的原生加速文件。
    for file in package.rglob('*'):
        if file.is_file() and file.suffix.lower() in {'.py', '.pyc', '.pyo', '.pyi', '.pdb', '.map'}:
            file.unlink()
    for cache in list(package.rglob('__pycache__')):
        shutil.rmtree(cache)
    for info in site.glob('sample_backend-*.dist-info'):
        shutil.rmtree(info)
    (package / '__init__.py').write_bytes(bootstrap(binary_name))
    (package / '__main__.py').write_bytes(LAUNCHER)
    audit_package(site)


if __name__ == '__main__':
    action, directory = sys.argv[1:]
    {'compile': compile_backend, 'audit': audit_package}[action](Path(directory))
