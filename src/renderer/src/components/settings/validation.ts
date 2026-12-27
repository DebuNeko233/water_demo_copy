import type { VideoSourceSettings, RecordingInfo, SourceGroup, SourceProfiles } from '../../services/video-source'
import type { WaveSettings } from '../../services/waveform-video'

const range = (n: number, min: number, max: number) => Number.isFinite(n) && n >= min && n <= max

export const sourceGroup = (kind:VideoSourceSettings['kind']): SourceGroup => kind==='live_demo' ? 'demo' : kind

// 各组保留本次编辑的草稿。复制量程数组，避免选择档位时直接改写已保存的值。
export function switchSourceDraft(current: VideoSourceSettings, next: SourceGroup, profiles: SourceProfiles,
  drafts: Partial<SourceProfiles>) {
  const group = sourceGroup(current.kind)
  if (next===group) return
  drafts[group] = { ...current, device_ranges: [...current.device_ranges] }
  const target = drafts[next] ?? profiles[next]
  Object.assign(current, target, {device_ranges: [...target.device_ranges]})
}

// 后端验证整个来源对象。切到另一种输入时，不提交隐藏表单里的半成品。
export function sourceForSave(saved: VideoSourceSettings, edit: VideoSourceSettings) {
  const result = { ...saved, kind: edit.kind }
  function take<K extends keyof VideoSourceSettings>(...keys: K[]) {
    for (const key of keys) result[key] = edit[key]
  }
  switch (edit.kind) {
    case 'live_demo':
    case 'demo': take('demo_case', 'demo_duration', 'demo_sample_rate', 'demo_seed'); break
    case 'csv': take('recording_start_s', 'recording_duration_s', 'import_window_ms'); break
    case 'hantek': take('device_rate', 'device_block_size', 'device_ranges', 'capture_window_ms'); break
  }
  if (['csv','hantek'].includes(edit.kind)) take('scan_channel','beam_channel','ttlb_channel')
  if (['csv','demo','live_demo','hantek'].includes(edit.kind)) {
    take('scan_min','scan_max','beam_min','beam_max','auto_expand')
    if (edit.kind !== 'hantek') take('raw_window_s')
  }
  return result
}

export function sourceProblem(s: VideoSourceSettings, saved: VideoSourceSettings, file: File | null, info: RecordingInfo | null) {
  if (s.kind === 'demo' || s.kind === 'live_demo') {
    if (!Number.isInteger(s.demo_seed) || !range(s.demo_seed,0,2147483647)) return '随机种子应为 0 至 2147483647 的整数'
    if (!range(s.demo_duration,1,12)) return '模拟时长应在 1 至 12 秒之间'
    if (!Number.isInteger(s.demo_sample_rate) || !range(s.demo_sample_rate,10000,40000)) return '采样率应为 10,000 至 40,000 之间的整数'
    if (s.demo_duration*s.demo_sample_rate > 240000) return '模拟数据超过 240,000 点，请降低采样率或缩短时长'
    if (s.kind === 'live_demo' && s.raw_window_s > s.demo_duration) return '统计窗口不能长于实时模拟周期'
  } else {
    if (s.kind === 'hantek' && s.device_block_size !== 8192 && s.device_block_size !== 4096) return '单次采样点数应为 8192 或 4096'
    if (s.kind === 'csv' && !file && !s.raw_id) return '请先选择 CSV、ZWRAW 或 metadata.json'
    if (new Set([s.scan_channel, s.beam_channel, s.ttlb_channel]).size !== 3) return 'SCAN、BEAM 和 TTLB 必须使用不同通道'
    if (s.kind === 'csv') {
      if (!file && (saved.scan_channel !== s.scan_channel || saved.beam_channel !== s.beam_channel)) return '更改信号通道后，请重新选择数据文件'
      if (info && [s.scan_channel,s.beam_channel,s.ttlb_channel].some(c => c && !info.channels.includes(c))) return '请匹配录制中实际存在的通道'
      if (!range(s.recording_start_s,0,86400) || !range(s.recording_duration_s,0,86400)) return '起点和时长应在 0 至 86,400 秒之间'
      if (info && s.recording_start_s >= info.duration_s) return '起点已超出所选录制的范围'
    }
    const ms = s.kind === 'csv' ? s.import_window_ms : s.capture_window_ms
    if (!Number.isInteger(ms) || !range(ms,20,2000)) return '采集窗口应为 20 至 2000 ms 的整数'
  }
  if (s.kind !== 'hantek' && !range(s.raw_window_s,.02,2)) return '显示范围中的统计窗口应在 0.02 至 2 秒之间'
  for (const axis of ['scan','beam'] as const) {
    const low = s[`${axis}_min`], high = s[`${axis}_max`]
    if (!range(low,-1e6,1e6) || !range(high,-1e6,1e6) || low >= high)
      return axis.toUpperCase()+' 显示范围无效，下限应小于上限，绝对值不能超过 10⁶'
  }
  return ''
}

export const extraction = [
  ['min_pixels','最少波形像素',1,100000,1], ['max_fill','最大前景占比',.01,.99,.01],
  ['grid_size','熵网格边长',2,8,1],
] as const

export const sectionHeights = Array.from({length:13},(_,i)=>20+5*i)
export const sectionPresets = [
  {title:'精简', values:[30,50,70]},
  {title:'标准', values:sectionHeights.filter(h=>h%10===0)},
  {title:'精细', values:sectionHeights}
]

export function detectorProblem(s: WaveSettings) {
  if (s.raw_check) {
    const c = s.raw_check
    if (!Number.isInteger(c.timeout_s) || !range(c.timeout_s,1,600)) return '换片等待应为 1 至 600 秒的整数'
    for (const [key,value] of Object.entries(c)) {
      if (['mode','timeout_s','sections','check_modes'].includes(key)) continue
      if (typeof value!=='number' || !range(value,.01,100)) return '原始波形阈值应在 0.01% 至 100% 之间'
    }
    if (c.sections && (new Set(c.sections).size!==c.sections.length || c.sections.length<3 ||
        c.sections.some(h=>!sectionHeights.includes(h)))) return '请选择至少 3 个不同的有效截面'
    if (Object.values(c.check_modes??{}).some(mode=>!['off','observe','decide'].includes(mode))) return '检测项模式无效'
  }
  if (!range(s.ng_hold_s,0,30) || !range(s.recover_hold_s,0,30)) return '确认和恢复时间应在 0 至 30 秒之间'
  if (!range(s.tolerance_ratio,0,.15)) return '七区阈值中的镜像位置容差比例应在 0 至 0.15 之间'
  const pixel = (n:number) => Number.isInteger(n) && range(n,1,4194304)
  if (!pixel(s.baseline_min_pixels)) return '区域 7 的入侵像素应为 1 至 4194304 的整数'
  if (s.role_detection) {
    if (!pixel(s.expansion_min_pixels)) return '区域 1 / 2 的扩展像素应为 1 至 4194304 的整数'
    if (![s.side_error_px,s.top_error_px].every(n => range(n,0,4096))) return '侧边和顶端容差应在 0 至 4096 px 之间'
  } else {
    if (s.symmetry_min.some(n => !range(n,0,1))) return '最低对称性应在 0 至 1 之间'
    if (s.entropy_ranges.some(([lo,hi]) => !range(lo,0,hi) || !range(hi,0,1))) return '熵值应在 0 至 1 之间，下限不能超过上限'
  }
  for (const [key,title,low,high,step] of extraction) {
    if (!range(s[key],low,high) || (step === 1 && !Number.isInteger(s[key]))) return `波形提取中的${title}应在 ${low} 至 ${high} 之间${step===1?'，且为整数':''}`
  }
  return ''
}
