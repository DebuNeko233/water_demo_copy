"""生成可重放 CSV、逐秒结果及参数清单；不需要 GUI 或额外依赖。"""
import argparse
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from zhuru_wave_backend.services.raw_signal_detection import analyze, write_csv
from zhuru_wave_backend.services.raw_signal_session import demo_reference
from zhuru_wave_backend.services.raw_signal_simulation import SCENARIOS, generate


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
        '原界面 → 管理员设置 → 数据来源 → 导入 CSV，选择 normal_reference.csv 并保存。\n'
        '区域标定 → 开始检测 → 设置/检测参数/使用最近正常样本 → 保存。\n'
        '再导入待测场景 CSV，使用原来的开始检测、停止检测和导出结果。\n'
        'intermittent.csv 在 2–4 s 注入基线下降。\n'
        'summary.csv 和 *_results.json 为独立数值实验算法结果，不是主界面七区域检测结果。\n'
        '主界面结果取决于七区域和设置中的正常参考；模拟结果不是现场准确率。\n', encoding='utf-8')
    print(f'Generated {len(SCENARIOS)} scenarios + independent normal reference in {args.out}')


if __name__ == '__main__':
    main()
