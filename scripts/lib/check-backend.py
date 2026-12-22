"""Run with the staged interpreter both before compilation and after packaging."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sys
import tempfile


def check_package(site, compiled):
    spec = find_spec('zhuru_wave_backend')
    if not spec or not Path(spec.origin).resolve().is_relative_to(site):
        raise RuntimeError('Wrong backend location')
    import zhuru_wave_backend
    if hasattr(zhuru_wave_backend, '__compiled__') != compiled:
        raise RuntimeError('Unexpected backend loader')
    from zhuru_wave_backend.main import create_app
    from zhuru_wave_backend.services.acquisition import DRIVER
    from zhuru_wave_backend.services.waveform_defaults import simulation_defaults
    from zhuru_wave_backend.services import user_access, video_stream
    from zhuru_wave_backend.services.sample_check import stream, cycle, metrics
    if compiled:
        if find_spec('zhuru_wave_backend.development') is not None:
            raise RuntimeError('Development login included')
        binary = Path(zhuru_wave_backend.__compiled__.extension_filename).resolve()
        if binary.parent != site:
            raise RuntimeError('Native backend outside the bundled site-packages')
        for module in (user_access, video_stream, stream, cycle, metrics):
            if Path(module.__compiled__.extension_filename).resolve() != binary:
                raise RuntimeError('Expected native application module: ' + module.__name__)
    if DRIVER != site / 'zhuru_wave_backend/services/hantek/zv_capture.exe' or not DRIVER.is_file():
        raise RuntimeError('Capture driver not found at the expected path')
    if not simulation_defaults()['profile'] or '/api/users/dev-login' in create_app().openapi()['paths']:
        raise RuntimeError('Unexpected production defaults or routes')


def snapshots():
    from zhuru_wave_backend.services.raw_signal_simulation import SCENARIOS, generate
    from zhuru_wave_backend.services.sample_check.settings import CATALOG, SampleSettings
    from zhuru_wave_backend.services.sample_check.stream import SampleStream
    from zhuru_wave_backend.services.video_source import VideoSourceSettings
    from zhuru_wave_backend.services.waveform_pipeline import WaveformPipeline

    output = {}
    for key in CATALOG:
        for mode in ('off', 'observe', 'decide'):
            settings = SampleSettings(check_modes={key: mode})
            report = {}
            hit = settings.report(report, key, 2 * getattr(settings, key))
            if hit != (mode == 'decide') or bool(report) != (mode != 'off'):
                raise RuntimeError('Rule mode mismatch: ' + key)
    source = VideoSourceSettings(kind='demo', raw_window_s=.5)
    for case in [item.key for item in SCENARIOS] + ['no_rules']:
        disabled = case == 'no_rules'
        data = generate('normal' if disabled else case, 2026, 6, 10000)
        pipe = WaveformPipeline(source, 6, data=data)
        stream = SampleStream(SampleSettings(check_modes=dict.fromkeys(CATALOG, 'off') if disabled else {}))
        rows = []
        for index in range(pipe.count):
            stream.feed(pipe, pipe.summarize(pipe.window(index)))
            rows.extend(stream.finished)
        if not rows or rows[-1]['end_sample'] != len(data):
            raise RuntimeError('Incomplete check: ' + case)
        output[case] = rows
    states = {row['status'] for rows in output.values() for row in rows}
    if not {'OK', 'NG', 'UNKNOWN'} <= states:
        raise RuntimeError('Missing verdict coverage')
    print(f'[build] {len(CATALOG)} rules, {sum(map(len, output.values()))} windows, {sorted(states)}')
    return json.dumps(output, sort_keys=True, allow_nan=False, default=lambda x: x.item())


if __name__ == '__main__':
    mode, directory, reference = sys.argv[1:]
    if mode not in ('reference', 'compare'):
        raise RuntimeError('Invalid build check')
    # 后端初始化可能创建工位文件，验证时始终使用空白临时目录。
    with tempfile.TemporaryDirectory() as folder:
        os.environ['APP_DATA_DIR'] = folder
        check_package(Path(directory).resolve(), mode == 'compare')
        actual = snapshots()
    if mode == 'reference':
        Path(reference).write_text(actual, encoding='utf-8')
    elif actual != Path(reference).read_text(encoding='utf-8'):
        raise RuntimeError('Compiled waveform results differ from source')
