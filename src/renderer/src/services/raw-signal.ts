/** 数值分析沿用受限 HTTP 桥；CSV 内容不授予后端任意文件路径访问。 */
export type RawState = 'REFERENCE_LIKE' | 'SUSPECT' | 'ALARM' | 'UNASSESSABLE'
export interface RawView {
  start_s: number; end_s: number; raw_point_count: number
  time_points: [number, number, number][]
  xy_points: [number, number][]
  bounds: { scan: [number, number]; beam: [number, number] }
}
export interface RawWindow {
  start_s: number; end_s: number; complete: boolean; trace_count: number
  values: Record<string, number | null>; state: RawState
  reasons: string[]; missing_features: string[]
}
export interface RawResult {
  session_id: string; source: 'synthetic' | 'imported'; label: string
  sample_rate: number; sample_count: number; duration_s: number; time_origin_s: number
  units: { scan: string; beam: string }
  acquisition: null | { format: string; input_unit: string; unit: string; sample_rate_hz: number; original_start_index: number; scan_channel: string; beam_channel: string; continuity: string }
  analysis_note: string | null
  reference: null | { source: string; calibration_windows: number; center: Record<string, number>; limits: Record<string, number> }
  windows: RawWindow[]; counts: Record<RawState, number>; feature_labels: Record<string, string>
  view: RawView
}
export interface RawScenario { key: string; label: string; description: string }
export const rawScenarios = (): Promise<RawScenario[]> => window.desktop.backend.request('GET', '/api/raw-signal/scenarios')
export const rawDemo = (body: { case: string; seed: number; duration: number; sample_rate: number }): Promise<RawResult> =>
  window.desktop.backend.request('POST', '/api/raw-signal/demo', body)
export const rawImport = (csv: string, reference_csv?: string, scan_channel='X1', beam_channel='Y1'): Promise<RawResult> =>
  window.desktop.backend.request('POST', '/api/raw-signal/csv', { csv, reference_csv, scan_channel, beam_channel })
export const rawView = (session_id: string, start_s: number, window_s: number): Promise<RawView> =>
  window.desktop.backend.request('POST', '/api/raw-signal/view', { session_id, start_s, window_s })
export const rawExport = (session_id: string): Promise<{ csv: string }> =>
  window.desktop.backend.request('POST', '/api/raw-signal/export', { session_id })
