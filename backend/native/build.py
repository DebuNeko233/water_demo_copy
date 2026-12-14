"""显式编译可选 XY 热点。仅在开发和发布构建时运行。"""
from pathlib import Path
import os
import subprocess
import tempfile

root = Path(__file__).resolve().parent
source = root/'project.cpp'
windows = os.name == 'nt'
output = root.parent/'src/sample_backend/services'/('zv_project.dll' if windows else 'zv_project.so')
with tempfile.TemporaryDirectory() as tmp:
    cmd = (['cl', '/nologo', '/utf-8', '/LD', '/O2', '/MT', '/fp:strict', str(source),
            '/link', '/OUT:'+str(output)] if windows else
           ['c++', '-std=c++17', '-shared', '-O3', '-fPIC', '-ffp-contract=off',
            str(source), '-o', str(output)])
    subprocess.run(cmd, cwd=tmp, check=True)
print(output)
