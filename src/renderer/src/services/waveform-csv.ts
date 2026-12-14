import type { WaveResult } from './waveform-video'

export function waveformCSV(records: WaveResult[]): string {
  const signalFields = ['start_index','samples','valid','outside','rail_samples','mean_scan','mean_beam',
    'triggers','host_first_ms','host_last_ms','periods','period_s','geometry_start','geometry_samples',
    'peak_hits','geometry_updated','trace_state','trace_begin_s','trace_end_s',
    'trace_count','trace_gap','trace_fraction','trace_switches',
    'trace_groups','trace_centers','trace_shares','trace_gaps','trace_repeats','trace_confidence'] as const
  const columns = ['frame', 'time_s', 'status', ...[1,2,3,4,5,6].map(n=>'entropy_'+n),
    'symmetry_12','symmetry_34','symmetry_56','baseline_configured','baseline_pixels','baseline_bad', 'abnormal_run_s',
    'bad_regions','bad_pairs','invalid_regions','reason','role_detection','expansion_left_pixels','expansion_right_pixels','side_left_error_px','side_right_error_px','top_left_error_px','top_right_error_px',...signalFields]
  const number = (v: number | null) => v === null ? '' : v.toFixed(6)
  return [columns.join(','), ...records.map(x => [
    x.frame_index, x.time_s.toFixed(6), x.status, ...x.entropy.map(number),
    ...x.symmetry.map(number), x.baseline_configured, x.baseline_pixels ?? '', x.baseline_bad, x.abnormal_run_s.toFixed(6),
    x.bad_regions.join(';'),x.bad_pairs.join(';'),x.invalid_regions.join(';'),x.reason,
    x.role_detection,...(x.role_scores??[null,null,null,null,null,null]).map(number),
    ...signalFields.map(key => {
      const value = x.signal?.[key]
      // 多组数据沿用分区列表的分号约定，保证每项只占一列。
      return Array.isArray(value) ? value.join(';') : value ?? ''
    })
  ].join(','))].join('\r\n')
}
