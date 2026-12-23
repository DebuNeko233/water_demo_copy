"""Compile the installed application in a private build directory, never the checkout."""
from hashlib import sha256
from importlib.machinery import EXTENSION_SUFFIXES
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

BUILD = Path(__file__).resolve().parents[2] / 'build'
PACKAGE = 'zhuru_wave_backend'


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
    if set(site.glob(PACKAGE + '*')) != {package, binary} or binary.stat().st_size == 0:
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


def toolchain():
    # 只记录影响编译的选项。自动发现的 MSVC 通过安装版本区分。
    keys = {'CL', '_CL_', 'LINK', '_LINK_', 'CFLAGS', 'LDFLAGS', 'INCLUDE', 'LIB',
            'VCTOOLSVERSION', 'WINDOWSSDKVERSION', 'VCTOOLSINSTALLDIR', 'WINDOWSSDKDIR'}
    options = {k.upper(): v for k, v in os.environ.items()
               if k.upper() in keys or k.upper().startswith('NUITKA_')}
    where = Path(os.environ.get('ProgramFiles(x86)', '')) / 'Microsoft Visual Studio/Installer/vswhere.exe'
    if sys.platform == 'win32' and where.is_absolute() and where.is_file():
        options['msvc'] = subprocess.check_output(
            [str(where), '-products', '*', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64',
             '-property', 'installationVersion'], timeout=15).decode('ascii').splitlines()
    return options


def build_requirements(uv):
    # 与生产依赖使用同一次构建的本地锁。去掉命令行头，避免绝对路径影响缓存。
    return subprocess.check_output([
        uv, 'export', '--project', BUILD.parent / 'backend', '--locked', '--only-group', 'build',
        '--no-emit-project', '--no-header', '--format', 'requirements-txt',
    ])


def cache_key(source, requirements=b''):
    # 即使 pyproject.toml 没变，构建组解析出的依赖变化也需要重编。
    root = BUILD.parent
    files = [Path(__file__), root / 'scripts/build.mjs', root / 'backend/pyproject.toml',
             root / 'backend/.python-version', BUILD / 'backend/requirements.txt', Path(sys.executable)]
    if sys.platform == 'win32':
        files.append(Path(sys.base_prefix) / f'python{sys.version_info.major}{sys.version_info.minor}.dll')
    inputs = {
        'python': [sys.version, sys.platform, EXTENSION_SUFFIXES],
        'compiler': toolchain(),
        'build_dependencies': sha256(requirements).hexdigest(),
        'files': [(str(p), sha256(p.read_bytes()).hexdigest()) for p in files],
        'sources': [(p.relative_to(source).as_posix(), sha256(p.read_bytes()).hexdigest())
                    for p in sorted(source.rglob('*.py'))],
    }
    return sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()


def cache_record(folder, binary, key):
    return {'key': key, 'binary': binary.name, 'sha256': sha256(binary.read_bytes()).hexdigest(),
            'report': sha256((folder / 'report.xml').read_bytes()).hexdigest()}


def restore_native(work, key, expected):
    cache = BUILD / 'native-cache'
    if not cache.exists():
        return None
    try:
        # 只使用解释器认可的文件名。先复制到私有目录，在加载前复核实际副本。
        if cache.resolve() != cache or any(p.resolve() != p for p in cache.iterdir()):
            raise ValueError('Linked cache entry')
        record = json.loads((cache / 'manifest.json').read_bytes())
        if not isinstance(record, dict) or record.get('key') != key:
            return None
        binary, = [cache / (PACKAGE + ext) for ext in EXTENSION_SUFFIXES
                   if (cache / (PACKAGE + ext)).is_file()]
        # 无效缓存不能给接下来的真实编译留下旧报告。
        work = work / 'restored'
        work.mkdir()
        target = work / binary.name
        shutil.copyfile(binary, target)
        shutil.copyfile(cache / 'report.xml', work / 'report.xml')
        if not target.stat().st_size or cache_record(work, target, key) != record:
            raise ValueError('Native cache checksum mismatch')
        verify_report(work / 'report.xml', expected)
        print('[build] Native cache hit: skipping Nuitka and MSVC')
        return target
    except (ValueError, OSError, RuntimeError, KeyError, ElementTree.ParseError) as exc:
        print('[build] Invalid native cache, recompiling:', exc)
        return None


def run_nuitka(work, uv, requirements):
    # 缓存未命中才准备独立编译环境，发行解释器不安装 Nuitka。
    tools = work / 'tools'
    compiler = tools / 'Scripts/python.exe'
    subprocess.run([uv, 'venv', '--python', sys.executable, tools], check=True)
    subprocess.run([uv, 'pip', 'sync', '--python', compiler, '-'], input=requirements, check=True)
    args = [compiler, '-I', '-m', 'nuitka', '--mode=package', '--jobs=4',
            '--output-dir=out', '--report=report.xml', '--msvc=latest']
    subprocess.run([*args, PACKAGE], cwd=work, check=True)
    binary, = [work / 'out' / (PACKAGE + suffix) for suffix in EXTENSION_SUFFIXES
               if (work / 'out' / (PACKAGE + suffix)).is_file()]
    return binary


def stage_cache(work, binary, key):
    # 最终包通过验收后，build.mjs 才会在构建锁内替换上一份缓存。
    pending = work / 'pending'
    pending.mkdir()
    shutil.copyfile(binary, pending / binary.name)
    shutil.copyfile(work / 'report.xml', pending / 'report.xml')
    (pending / 'manifest.json').write_text(json.dumps(cache_record(work, binary, key)), encoding='utf-8')
    pending.rename(BUILD / 'native-cache.next')


def compile_backend(site, uv='uv', *, force=False):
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
        requirements = build_requirements(uv)
        try:
            key = cache_key(source, requirements)
        except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
            print('[build] Cannot identify toolchain, compiling without cache:', exc)
            key = None
        binary = restore_native(path, key, expected) if key and not force else None
        if binary is None:
            print('[build] Native rebuild requested' if force else '[build] Native cache miss')
            binary = run_nuitka(path, uv, requirements)
            verify_report(path / 'report.xml', expected)
            if key:
                try:
                    stage_cache(path, binary, key)
                except OSError as exc:
                    print('[build] Cannot stage native cache:', exc)
        shutil.copyfile(binary, site / binary.name)
        binary_name = binary.name

    # 只清理发行副本。保留默认参数、采集组件和可选的原生加速文件。
    for file in package.rglob('*'):
        if file.is_file() and file.suffix.lower() in {'.py', '.pyc', '.pyo', '.pyi', '.pdb', '.map'}:
            file.unlink()
    for cache in list(package.rglob('__pycache__')):
        shutil.rmtree(cache)
    for info in site.glob(PACKAGE + '-*.dist-info'):
        shutil.rmtree(info)
    (package / '__init__.py').write_bytes(bootstrap(binary_name))
    (package / '__main__.py').write_bytes(LAUNCHER)
    audit_package(site)


if __name__ == '__main__':
    action, directory, *args = sys.argv[1:]
    if action == 'audit' and not args:
        audit_package(Path(directory))
    elif action in ('compile', 'rebuild') and len(args) == 1:
        compile_backend(Path(directory), args[0], force=action == 'rebuild')
    else:
        raise SystemExit('Expected audit SITE or compile/rebuild SITE UV')
