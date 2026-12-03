"""有界的大型三列 CSV 导入；避免经 IPC 复制整份文本或建立 Python 行列表。"""
import csv
from pathlib import Path

import numpy as np

from .collector_csv import read_signal_csv
from .raw_signal_detection import MAX_CSV_CHARS, validate

MAX_FILE_BYTES = 256_000_000
MAX_FILE_SAMPLES = 6_000_000


def read_signal_file(file_path, scan_channel='X1', beam_channel='Y1'):
    path = Path(file_path)
    if not path.is_absolute() or path.suffix.lower() != '.csv' or not path.is_file():
        raise ValueError('请选择本机的 CSV 文件')
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise ValueError('CSV 文件不能超过 256 MB')
        with path.open('r', encoding='utf-8-sig', newline='') as stream:
            # 限定表头长度，不能把损坏的大文件首行一次读入内存。
            line = stream.readline(4097)
            if len(line) > 4096:
                raise ValueError('CSV 表头过长')
            header = next(csv.reader([line]), None)
            if header == ['time_s', 'scan', 'beam']:
                try:
                    data = np.loadtxt(stream, delimiter=',', dtype=np.float64,
                                      comments=None, ndmin=2, max_rows=MAX_FILE_SAMPLES + 1)
                except ValueError as exc:
                    raise ValueError('CSV 必须包含三列有效数值') from exc
                validate(data, max_samples=MAX_FILE_SAMPLES)
                return data, None
            if size > MAX_CSV_CHARS:
                raise ValueError('大型 CSV 仅支持 time_s,scan,beam 三列；采集格式仍限 12 MB')
            stream.seek(0)
            text = stream.read(MAX_CSV_CHARS + 1)
        return read_signal_csv(text, scan_channel, beam_channel)
    except (OSError, UnicodeError) as exc:
        raise ValueError('CSV 文件读取失败，请检查权限和 UTF-8 编码') from exc
