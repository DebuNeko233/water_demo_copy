import type { WaveResult } from '../services/waveform-video'

export const WAITING_VERDICT = '等待检测'
const confirmedLabels = { OK: '波形正常', NG: '波形异常' }

export interface ConfirmedVerdict {
  status: 'OK' | 'NG'
  duration: number | null
}

function isBaseline(phase?: string) {
  return phase === 'standby' || phase === 'changeover'
}

export function pendingVerdict(result: WaveResult): boolean {
  if (result.status === 'UNKNOWN') return result.reason === 'ACQUISITION_FILLING'
  return result.status === 'WARMUP' && !(result.raw_check?.mode === 'decide' && isBaseline(result.raw_check.phase))
}

// 仅保留展示所需的结论和时长。确认过程不改写实际判定、诊断或报警数据。
export function nextConfirmed(previous: ConfirmedVerdict | undefined, result: WaveResult): ConfirmedVerdict | undefined {
  if (result.acquisition?.offline) return
  const {status, raw_check: raw} = result
  if (status === 'OK' || status === 'NG') {
    return {status, duration: raw?.inferred_blocks ? null : result.abnormal_run_s}
  }
  if (!pendingVerdict(result)) return
  // 一帧可能完成多个判定窗，末窗仍在确认时，保留最近一次已确认的主判定。
  if (status === 'WARMUP' && raw?.mode === 'decide') {
    for (const win of raw.windows ?? []) {
      if (win.status === 'OK' || win.status === 'NG') {
        previous = {status: win.status, duration: win.inferred_blocks ? null : win.abnormal_run_s ?? 0}
      } else if (win.status === 'UNKNOWN' || isBaseline(win.phase)) {
        previous = undefined
      }
    }
  }
  return previous
}

const reasonLabels: Record<string, string> = {
  ACQUISITION_OFFLINE: '离线',
  ACQUISITION_WAITING: '等待采集',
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
export function verdictLabel(result?: WaveResult | null, previous?: ConfirmedVerdict): string {
  if (!result || result.status === 'PAUSED') return '等待采集'
  if (result.status === 'OK' || result.status === 'NG') return confirmedLabels[result.status]
  if (pendingVerdict(result)) return previous ? confirmedLabels[previous.status] : WAITING_VERDICT
  if (result.status === 'WARMUP') return '仅基线'
  const reason = reasonLabels[result.reason]
  if (reason) return reason
  const raw = result.raw_check
  if (raw?.mode !== 'decide') return '无法判定'
  if (raw.phase === 'invalid_scan') return '检查扫描'
  return qualityLabels[raw.quality] ?? '无法判定'
}
