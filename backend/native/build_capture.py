"""使用已检出的 Wave Collector 与配套 SDK 构建 Windows x64 采集进程。"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

if os.name != 'nt':
    raise SystemExit('HT6004BX 采集组件需要 Windows x64 MSVC')
collector = Path(os.environ['ZEBO_COLLECTOR_ROOT']).resolve(strict=True)
sdk = collector/'vendor/hantek'
root = Path(__file__).resolve().parent
target = (Path(sys.argv[1]) if len(sys.argv)>1 else root.parent/'src/zhuru_wave_backend/services/hantek')
target.mkdir(parents=True, exist_ok=True)
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run(['cl', '/nologo', '/std:c++20', '/EHsc', '/utf-8', '/MT', '/O2',
                    '/DWIN32_LEAN_AND_MEAN', '/DNOMINMAX', '/I'+str(collector/'native/src'),
                    '/I'+str(sdk/'include'), str(root/'capture.cpp'), '/link', '/MACHINE:X64',
                    str(sdk/'lib/x64/HTHardDll.lib'), str(sdk/'lib/x64/HTSoftDll.lib'),
                    '/OUT:zv_capture.exe'], cwd=tmp, check=True)
    for name in ('HTHardDll', 'HTSoftDll', 'HTDisplayDll', 'MeasDll'):
        shutil.copy2(sdk/'dll/x64'/(name+'.dll'), target)
    shutil.copy2(Path(tmp)/'zv_capture.exe', target)
