import type { WaveResult } from '../services/waveform-video'

// 窗口尚未填满或判定尚未确认时，主画面不预报异常，也不沿用上一窗的结果。
export const PENDING_VERDICT = '—'

const reasonLabels: Record<string, string> = {
  ACQUISITION_OFFLINE: '离线',
  ACQUISITION_WAITING: '等待采集',
  ACQUISITION_FILLING: PENDING_VERDICT,
  ACQUISITION_GAP: '采集中断',
  NO_DECISION_RULE: '未设判定',
  ALGORITHM_ERROR: '检测失败',
  INPUT_UNAVAILABLE: '缺少输入',
  INVALID_TRACE: '等待波形',
  HEIGHT_UNAVAILABLE: '等待波形',
  REFERENCE_REQUIRED: '缺少参考',
}

const qualityLabels: Record<string, string> = {
  gate: '检查门控',
  scan: '检查扫描',
  flat: '等待波形',
  few_points: '等待波形',
  few_contours: '等待波形',
  coverage: '等待波形',
  top_clipped: '检查量程',
  clipping: '检查量程',
  legacy_sides: '轮廓不足',
  trigger_gap: '触发中断',
  missing_index: '缺少索引',
  nonfinite: '采样无效',
  capacity: '检查设置',
  no_rules: '未设判定',
  algorithm_error: '检测失败',
}

// 只替换界面标题。采集状态优先于旧的分窗结果，观察项不参与主判定。
export function verdictLabel(result?: WaveResult | null): string {
  if (!result || result.status === 'PAUSED') return '等待采集'
  if (result.status === 'OK') return '波形正常'
  if (result.status === 'NG') return '波形异常'
  if (result.status === 'WARMUP') {
    const raw = result.raw_check
    if (raw?.mode === 'decide' && ['standby','changeover'].includes(raw.phase)) return '仅基线'
    return PENDING_VERDICT
  }
  const reason = reasonLabels[result.reason]
  if (reason) return reason
  const raw = result.raw_check
  if (raw?.mode !== 'decide') return '无法判定'
  if (raw.phase === 'invalid_scan') return '检查扫描'
  return qualityLabels[raw.quality] ?? '无法判定'
}
