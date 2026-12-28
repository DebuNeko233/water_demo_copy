import type { XYDisplay, ScopeView } from './scope-data'
/** Reuse the secure desktop HTTP bridge; no video pixels travel back into Python. */
import type { WaveLayout } from '../utils/waveform-layout.mjs'
export type AlgorithmMode = 'decide' | 'observe' | 'off'
export interface Algorithm { key: string; title: string; default: AlgorithmMode; requires: string[]; decision_allowed: boolean }
export function loadAlgorithms():Promise<Algorithm[]> {
  return window.desktop.backend.request('GET','/api/waveform/algorithms')
}
export interface SampleSettings {
  mode: AlgorithmMode
  timeout_s: number
  shoulder: number
  shoulder_share: number
  central_cross: number
  central_share: number
  depression: number
  notch: number
  imbalance: number
  flank: number
  base_drop: number
  scan_span: number
  scan_speed: number
  protrusion: number
  nesting: number
  center: number
  symmetry: number
  left_expansion: number
  right_expansion: number
  inner_cross: number
  cross_share: number
  inner_shift: number
  dispersion: number
  dual: number
  fine_gap: number
  multiple: number
  top_shift: number
  base_noise: number
  loss: number
  sections: number[]
  check_modes: Record<string,AlgorithmMode>
}
export type ThresholdKey = Exclude<keyof SampleSettings,'mode'|'sections'|'check_modes'>
export interface SampleRule {
  key: ThresholdKey
  title: string
  group: string
  default: AlgorithmMode
  extra: [ThresholdKey,string][]
}
interface SampleWindow {
  early?: boolean
  abnormal_run_s?: number
  checks?: Record<string,{mode:AlgorithmMode;title:string;level:number;hit:boolean}>
  cross_levels?: [number,number]
  core_sections?: [number,number,number]
  phase: string
  quality: string
  status: 'OK'|'NG'|'UNKNOWN'|'WARMUP'
  start?: number
  stop?: number
  first_sample?: number
  end_sample?: number
  hit?: boolean|null
  baseline_s?: number
  center_offset_pct?: number
  central_cross_pairs?: number
  central_cross_arcs?: number
  central_cross_share?: number
  central_cross_p80?: number
  shoulder_count?: number
  shoulder_votes?: number[]
  depression?: number
  notch?: number
  imbalance?: number
  flank?: number
  nest_score?: number
  inner_shift_hit?: boolean
  fine_gap_v?: number
  drop_v?: number
  drop_limit_v?: number
  shape_hit?: boolean
  nest_hit?: boolean
  stability_hit?: boolean
  span_change?: number
  speed_change?: number
  multi_hit?: boolean
  inferred_blocks?: boolean
  beam_rail?: number
  base?: number
  n30?: number
  n50?: number
  n70?: number
  center_spread30?: number|null
  center_spread50?: number|null
  center_spread70?: number|null
  side_bounds?: [number, number][]
  side_levels?: [number, number] | null
  center_hit?: boolean
  left_blocks?: number
  right_blocks?: number
  outer_hit?: boolean
  sparse?: boolean
}
export interface WaveSettings {
  raw_check: SampleSettings
  algorithm_modes: Record<string, AlgorithmMode>
  track_points?: boolean
  width_anchor?: [number,number,number] | null
  center_anchor?: number | null
  height_anchor: [number, number] | null
  role_detection: boolean
  role_reference: ([number, number] | null)[][]
  expansion_min_pixels: number
  side_error_px: number
  top_error_px: number
  entropy_ranges: [number, number][]
  symmetry_min: [number, number, number]
  tolerance_ratio: number
  min_pixels: number
  max_fill: number
  grid_size: number
  hue_min: number
  hue_max: number
  saturation_min: number
  value_min: number
  green_margin: number
  ng_hold_s: number
  recover_hold_s: number
  baseline_min_pixels: number
}
export interface WaveProfile {
  calibration_bounds?: XYDisplay['bounds'] | null
  version: 5
  layout: WaveLayout | null
  settings: WaveSettings
}
export interface WaveDefaults {
  sample_rules: SampleRule[]
  id: string
  profile: WaveProfile
  display: { raw_window_s: number; scan_min: number; scan_max: number; beam_min: number; beam_max: number }
  notice: string
}
export interface WaveHistory {
  time_s: number
  entropy: (number|null)[]
  symmetry: (number|null)[]
}
export interface SignalSummary {
  start_index: number
  samples: number
  valid: number
  outside: number
  mean_scan: number | null
  mean_beam: number | null
  triggers: number | null
  host_first_ms: number | null
  host_last_ms: number | null
  rail_samples: number | null
  periods: number
  period_s: number | null
  geometry_start: number
  geometry_samples: number
  peak_hits: number
  geometry_updated: boolean
  trace_state: 'disabled' | 'error' | 'candidate' | 'no_evidence' | 'insufficient'
  trace_begin_s?: number
  trace_end_s?: number
  trace_count?: number
  trace_gap?: number | null
  trace_fraction?: number | null
  trace_switches?: number | null
  trace_groups?: number
  trace_centers?: number[]
  trace_shares?: number[]
  trace_gaps?: number[]
  trace_repeats?: number | null
  trace_confidence?: 'low' | 'medium' | 'high' | null
}
export interface AcquisitionStatus {
  alarm_id?: number
  sequence: number | null
  sample_start: number | null
  sample_rate: number | null
  host_ms: number | null
  received_ms: number | null
  analyzed_ms: number
  queue_ms: number | null
  processing_ms: number | null
  queued: number
  queue_peak: number
  received_blocks: number
  dropped_full: number
  dropped_expired: number
  dropped_restart: number
  capacity: number
  dropped: number
  gaps: number
  restarts: number
  offline: boolean
  quality: string
}
export interface WaveResult extends WaveHistory {
  continuity_unverified?: boolean
  raw_check?: SampleWindow & {mode: AlgorithmMode; windows: SampleWindow[]}
  archive_failed?: boolean
  archive_disabled?: boolean
  acquisition?: AcquisitionStatus
  triggered_algorithms?: string[]
  algorithms?: Record<string,{triggered: boolean; mode: AlgorithmMode; hits: number[]; invalid?: number[]; reason: string; scores: (number|null)[]}>
  signal?: SignalSummary
  tracked_bounds?: [number, number] | null
  active_layout?: WaveLayout | null
  active_center_x?: number | null
  active_rows?: [number, number, number] | null
  role_detection: boolean
  role_scores: (number|null)[]
  role_features: { expansion_pixels: number[]; profiles: (number|null)[][]; coverage: number[] } | null
  session_id: string
  frame_index: number
  status: 'OK'|'NG'|'UNKNOWN'|'WARMUP'|'PAUSED'
  reason: string
  pixel_counts: number[]
  baseline_configured: boolean
  baseline_pixels: number | null
  baseline_bad: boolean
  invalid_regions: number[]
  bad_regions: number[]
  bad_pairs: string[]
  abnormal_run_s: number
  history_ready: boolean
  history: WaveHistory[]
}
export interface WaveFrame {
  alarm_id?: number
  ended: boolean
  samples?: WaveResult[]
  performance?: { frames:number; decode_ms:number; analysis_ms:number; preview_ms:number }
  frame_index?: number
  time_s?: number
  display?: XYDisplay
  result?: WaveResult
  detecting?: boolean
}
export interface WaveSession {
  session_id:string
  fps:number
  width:number
  height:number
  duration_s:number
  is_live:boolean
  source_kind: import('./video-source').VideoSourceKind
  detecting:boolean
  frame:WaveFrame
}
export function loadWaveProfile():Promise<WaveProfile> {
  return window.desktop.backend.request('GET','/api/waveform/profile')
}
export function loadWaveDefaults():Promise<WaveDefaults> {
  return window.desktop.backend.request('GET','/api/waveform/profile/defaults')
}
export function saveWaveProfile(profile:WaveProfile,adminToken:string):Promise<WaveProfile> {
  // Vue reactive objects cannot be structured-cloned by Electron IPC.
  return window.desktop.backend.request('POST','/api/waveform/profile/save',{
    profile:JSON.parse(JSON.stringify(profile)),admin_token:adminToken
  })
}
export function openWaveVideo(time:number,detecting:boolean,admin_token?:string,scope_view?:ScopeView):Promise<WaveSession> {
  return window.desktop.backend.request('POST','/api/waveform/open',{start_time_s:time,detecting,admin_token,scope_view})
}
export function readWaveFrame(id:string,batch=1,scope_view?:ScopeView):Promise<WaveFrame> {
  return window.desktop.backend.request('POST','/api/video/next',{session_id:id,batch_frames:batch,scope_view})
}
export function seekWaveVideo(id:string,time:number,admin_token?:string,scope_view?:ScopeView):Promise<WaveFrame> {
  return window.desktop.backend.request('POST','/api/video/seek',{session_id:id,time_s:time,admin_token,scope_view})
}
export function setWaveDetection(id:string,enabled:boolean):Promise<{detecting:boolean}> {
  return window.desktop.backend.request('POST',enabled?'/api/video/detection/start':'/api/video/detection/stop',{session_id:id})
}
export function exportWaveArchive(filePath:string,adminToken:string):Promise<{saved:boolean}> {
  return window.desktop.backend.request('POST','/api/waveform/archive/export',{file_path:filePath,admin_token:adminToken})
}
export function importWaveArchive(filePath:string,adminToken:string):Promise<WaveProfile> {
  return window.desktop.backend.request('POST','/api/waveform/archive/import',{file_path:filePath,admin_token:adminToken})
}

export function acquisitionStatus(session_id:string): Promise<AcquisitionStatus & {
  frame_index:number; detecting:boolean; failed:boolean
}> {
  return window.desktop.backend.request('POST','/api/waveform/acquisition/status',{session_id})
}

export interface WaveAlarm {
  id: number
  incident_id?: number
  time_s: number
  clock: string | null
  titles: string[]
  regions: number[]
  layout: WaveLayout | null
  display?: XYDisplay
}
export function readWaveAlarm(session_id:string, after:number): Promise<WaveAlarm|null> {
  return window.desktop.backend.request('POST','/api/waveform/alarm',{session_id,after})
}

export function alignWaveform(id: string): Promise<{active_layout: WaveLayout; tracked_bounds: [number,number]}> {
  return window.desktop.backend.request('POST','/api/video/align',{session_id:id})
}
