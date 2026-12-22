"""显式编译可选 XY 投影和录制写盘组件。仅在开发和发布构建时运行。"""

import os
import subprocess
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent
source = root / 'project.cpp'
windows = os.name == 'nt'
output = (
    root.parent
    / 'src/zhuru_wave_backend/services'
    / ('zv_project.dll' if windows else 'zv_project.so')
)
with tempfile.TemporaryDirectory() as tmp:
    cmd = (
        [
            'cl',
            '/nologo',
            '/utf-8',
            '/LD',
            '/O2',
            '/MT',
            '/fp:strict',
            str(source),
            '/link',
            '/OUT:' + str(output),
        ]
        if windows
        else [
            'c++',
            '-std=c++17',
            '-shared',
            '-O3',
            '-fPIC',
            '-ffp-contract=off',
            str(source),
            '-o',
            str(output),
        ]
    )
    subprocess.run(cmd, cwd=tmp, check=True)
print(output)

# 与投影共用可选原生构建开关。独立写盘进程不依赖厂商 SDK。
writer = output.with_name('zv_writer.exe' if windows else 'zv_writer')
with tempfile.TemporaryDirectory() as tmp:
    cmd = (
        [
            'cl',
            '/nologo',
            '/utf-8',
            '/O2',
            '/MT',
            str(root / 'writer.cpp'),
            '/link',
            '/OUT:' + str(writer),
        ]
        if windows
        else ['c++', '-std=c++17', '-O3', str(root / 'writer.cpp'), '-o', str(writer)]
    )
    subprocess.run(cmd, cwd=tmp, check=True)
print(writer)
