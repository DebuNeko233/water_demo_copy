"""读取 wave_collector 的 zhuru-wave-v1 导出；不推断硬件连续性。"""
import csv
import io

import numpy as np

from .raw_signal_detection import MAX_CSV_CHARS, MAX_SAMPLES, read_csv, validate

CHANNELS = ('X1', 'Y1', 'X2', 'Y2')  # 依次对应物理 CH1–CH4，而非信号物理含义。


def read_signal_csv(text, scan_channel='X1', beam_channel='Y1'):
    if len(text) > MAX_CSV_CHARS:
        raise ValueError('CSV 超过 12 MB 字符限制')
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff')))
    header = next(reader, None)
    if header == ['time_s', 'scan', 'beam']:
        return read_csv(text), None
    if not header or header[:3] != ['meta_key', 'meta_value', 'sample_index']:
        raise ValueError('支持 time_s,scan,beam 三列 CSV 或 Wave Collector 的 zhuru-wave-v1 CSV')
    columns = header[3:]
    if len(set(columns)) != len(columns) or any(c not in CHANNELS for c in columns):
        raise ValueError('采集 CSV 的通道列无效')
    if scan_channel == beam_channel or scan_channel not in columns or beam_channel not in columns:
        raise ValueError('请在设置中为 SCAN 和 BEAM 选择两个不同且已导出的通道')
    metadata, samples, indices = {}, [], []
    try:
        for row in reader:
            if len(row) != len(header):
                raise ValueError('CSV 列数不一致')
            if row[0]:
                if samples or row[0] in metadata or any(row[2:]):
                    raise ValueError('采集元信息重复或位置无效')
                metadata[row[0]] = row[1]
            else:
                if row[1] or len(samples) >= MAX_SAMPLES:
                    raise ValueError('采集数据行无效或超过 240000 点')
                indices.append(int(row[2]))
                samples.append([float(value) for value in row[3:]])
        fs = float(metadata['sample_rate_hz'])
        count = int(metadata['channel_count'])
        start_index = int(metadata['original_start_index'])
    except (KeyError, ValueError, csv.Error) as exc:
        raise ValueError('采集 CSV 元信息或数值无效') from exc
    if metadata.get('format') != 'zhuru-wave-v1' or metadata.get('synchronized') != 'true':
        raise ValueError('需要 zhuru-wave-v1 格式且通道同步标记为 true')
    if not np.isfinite(fs) or fs <= 0 or start_index < 0:
        raise ValueError('采集采样率或起始索引无效')
    if count != len(columns) or metadata.get('channel_names', '').split('|') != columns:
        raise ValueError('采集通道元信息与列名不一致')
    unit = metadata.get('amplitude_unit')
    if unit not in ('V', 'mV'):
        raise ValueError('采集 CSV 的幅度单位必须为 V 或 mV')
    if len(indices) < 100 or indices != list(range(len(indices))):
        raise ValueError('采集片段须至少 100 点，sample_index 从 0 开始且连续，不能有重复或缺口')
    values = np.array(samples, dtype=float)
    if not np.isfinite(values).all():
        raise ValueError('采集 CSV 含 NaN/Inf')
    # mV 在入口统一换算为 V；只按行取同一帧的两个通道，不独立排序。
    data = np.column_stack((np.arange(len(indices)) / fs,
                            values[:, columns.index(scan_channel)] / (1000 if unit == 'mV' else 1),
                            values[:, columns.index(beam_channel)] / (1000 if unit == 'mV' else 1)))
    validate(data, allow_short=True)
    return data, {'format': 'zhuru-wave-v1', 'input_unit': unit, 'unit': 'V',
                  'sample_rate_hz': fs, 'original_start_index': start_index,
                  'scan_channel': scan_channel, 'beam_channel': beam_channel,
                  'continuity': 'unverified'}
