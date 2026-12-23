"""波形文件的输出位置。账号、配置和异常索引始终保留在应用数据目录。"""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock


def _check(folder):
    # Windows 目录联接也不能把写入重定向到另一个位置。
    if not folder.is_dir() or folder.resolve(strict=True) != folder:
        raise ValueError('数据目录不可用')


def output_folder(root, *parts):
    _check(root)
    for part in parts:
        root = root / part
        root.mkdir(exist_ok=True)
        _check(root)
    return root


class WaveStorage:
    def __init__(self, default):
        self.default = default.resolve()
        self.default.mkdir(parents=True, exist_ok=True)
        self.file = self.default / 'wave-storage.json'
        self.lock = Lock()
        self.roots = (self.default,)
        self.invalid = False
        if self.file.is_file():
            try:
                saved = json.loads(self.file.read_text(encoding='utf-8'))
                paths = tuple(Path(item) for item in saved) if isinstance(saved, list) else ()
                if not paths or not all(p.is_absolute() and '..' not in p.parts for p in paths):
                    raise ValueError
                self.roots = tuple(dict.fromkeys((*paths, self.default)))
            except (OSError, ValueError, TypeError):
                self.invalid = True

    @property
    def current(self):
        return self.roots[0]

    def info(self):
        root = self.current
        try:
            _check(root)
            if root != self.default:
                for child in ('recordings', 'recordings/exports', 'incidents'):
                    folder = root / child
                    if os.path.lexists(folder):
                        _check(folder)
            available = True
        except (ValueError, OSError, RuntimeError):
            available = False
        return dict(directory=str(root), custom=root != self.default, available=available, invalid=self.invalid)

    def select(self, directory):
        with self.lock:
            root = self.default if directory is None else Path(directory)
            if not root.is_absolute() or not root.is_dir():
                raise ValueError('请选择已有的绝对目录')
            root = root.resolve(strict=True)
            for parts in [('incidents',), ('recordings',), ('recordings', 'exports')]:
                folder = output_folder(root, *parts)
                with NamedTemporaryFile(dir=folder) as probe:
                    probe.write(b'1')
                    probe.flush()
            # 一次替换整个列表。只保留旧目录的读取入口，不扫描或复制旧文件。
            roots = tuple(dict.fromkeys((root, *self.roots)))
            temp = NamedTemporaryFile('w', dir=self.default, encoding='utf-8', delete=False)
            try:
                with temp:
                    json.dump([str(p) for p in roots], temp)
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(temp.name, self.file)
            finally:
                Path(temp.name).unlink(missing_ok=True)
            self.roots = roots
            self.invalid = False
            return self.info()

    def recordings(self):
        for root in self.roots:
            try:
                _check(root)
                _check(root/'recordings')
                yield root/'recordings'
            except (ValueError, OSError, RuntimeError):
                continue
