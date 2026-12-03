"""生成可重放 CSV、逐秒结果及参数清单；不需要 GUI 或额外依赖。"""
import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from sample_backend.services.raw_signal_detection import analyze, write_csv
from sample_backend.services.raw_signal_session import demo_reference
from sample_backend.services.raw_signal_simulation import SCENARIOS, generate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=Path('samples/raw-scan-beam'))
    parser.add_argument('--seed', type=int, default=42)
    args = parser.parse_args()
    # 避免静默覆盖已有实测或手工整理的数据。
    args.out.mkdir(parents=True, exist_ok=False)
    reference = generate(seed=20261203, duration=8)
    (args.out / 'normal_reference.csv').write_text(write_csv(reference), encoding='utf-8')
    manifest = {'synthetic': True, 'units': {'time_s': 's', 'scan': 'a.u.', 'beam': 'a.u.'},
                'sample_rate': 20000, 'duration_s': 6, 'seed': args.seed,
                'reference_seed': 20261203, 'reference_duration_s': 8,
                'model': 'triangle Scan + variable chord + tanh edge response',
                'note': 'Pure simulation for software development; not measured hardware or independent field validation.',
                'scenarios': []}
    summary = []
    for case in SCENARIOS:
        data = generate(case.key, seed=args.seed)
        filename = case.key + '.csv'
        (args.out / filename).write_text(write_csv(data), encoding='utf-8')
        windows = analyze(data, demo_reference())
        (args.out / (case.key + '_results.json')).write_text(json.dumps(windows, ensure_ascii=False, indent=2), encoding='utf-8')
        manifest['scenarios'].append({'file': filename, 'label': case.label, 'description': case.description,
                                      'injection_interval_s': None if case.key == 'normal' else [2, 4] if case.key == 'intermittent' else [0, 6]})
        summary.append({'case': case.key, 'label': case.label,
                        **{s: sum(w['state'] == s for w in windows)
                           for s in ('REFERENCE_LIKE', 'SUSPECT', 'ALARM', 'UNASSESSABLE')}})
    (args.out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    with (args.out / 'summary.csv').open('w', newline='', encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(summary[0]))
        writer.writeheader(); writer.writerows(summary)
    (args.out / 'README.txt').write_text(
        '全部是模拟数据，不是设备实测。SCAN、BEAM 为任意单位。\n'
        '软件主界面 → 右上角设置 → 数据源 → 原始 CSV：选择某个场景 CSV，\n'
        '正常参考选择 normal_reference.csv，再点“应用”。\n'
        '不选参考时仅显示图像。intermittent.csv 在 2–4 s 注入基线下降。\n'
        'summary.csv 为本次开发仿真结果，不是现场准确率。\n', encoding='utf-8')
    print(f'Generated {len(SCENARIOS)} scenarios + independent normal reference in {args.out}')


if __name__ == '__main__':
    main()
