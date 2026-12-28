import type { XYDisplay } from './scope-data'
import type { HardwareBlockSize } from '../../../shared/hardwareRanges'

import type { WaveLayout } from '../utils/waveform-layout.mjs'

export type VideoSourceKind = 'demo' | 'csv' | 'live_demo' | 'hantek'

export interface VideoSourceSettings {
  kind: VideoSourceKind
  device_rate: number
  device_block_size: HardwareBlockSize
  capture_window_ms: number
  import_window_ms: number
  device_ranges: [number, number, number, number]
  demo_case: string
  demo_seed: number
  demo_duration: number
  demo_sample_rate: number
  raw_window_s: number
  recording_start_s: number
  recording_duration_s: number
  auto_expand: boolean
  scan_min: number
  scan_max: number
  beam_min: number
  beam_max: number
  scan_channel: 'X1'|'Y1'|'X2'|'Y2'
  beam_channel: 'X1'|'Y1'|'X2'|'Y2'
  ttlb_channel: ''|'X1'|'Y1'|'X2'|'Y2'
  raw_id: string
  raw_collector: boolean
}

export interface VideoSourceStatus {
  notice?: string
  kind: VideoSourceKind
}

export const DEFAULT_VIDEO_SOURCE: VideoSourceSettings = {
  device_rate: 1250000, device_block_size: 8192,
  capture_window_ms: 250, import_window_ms: 250, device_ranges: [8, 8, 8, 8],
  demo_case: 'normal', demo_seed: 42, demo_duration: 6, demo_sample_rate: 20000,
  recording_start_s: 0, recording_duration_s: 0,
  auto_expand: false, raw_window_s: .5, scan_min: -3, scan_max: 3, beam_min: -.2, beam_max: 2.2,
  scan_channel: 'X1', beam_channel: 'Y1', ttlb_channel: '', raw_id: '', raw_collector: false,
  kind: 'csv',
}

export function publicVideoSource(): Promise<VideoSourceStatus> {
  return window.desktop.backend.request('GET', '/api/video/source')
}

export function adminVideoSource(adminToken: string): Promise<VideoSourceSettings> {
  return window.desktop.backend.request('POST', '/api/video/source/config', {
    admin_token: adminToken,
  })
}

export type SourceGroup = Exclude<VideoSourceKind, 'live_demo'>
export type SourceProfiles = Record<SourceGroup, VideoSourceSettings>

export function adminSourceProfiles(adminToken: string): Promise<{active: SourceGroup, profiles: SourceProfiles}> {
  return window.desktop.backend.request('POST', '/api/video/source/config', {
    admin_token: adminToken, include_profiles: true,
  })
}

export type RecordingMapping = Pick<VideoSourceSettings, 'scan_channel'|'beam_channel'|'ttlb_channel'>
export interface RecordingInfo {
  parts: string[]
  part: string
  rate_hz: number
  duration_s: number
  channels: string[]
  mapping: RecordingMapping | null
  ranges: Partial<Pick<VideoSourceSettings, 'scan_min'|'scan_max'|'beam_min'|'beam_max'>>
}

export function inspectRecording(adminToken: string, path: string, part?: string, manual = false): Promise<RecordingInfo> {
  return window.desktop.backend.request('POST', '/api/video/source/recording-info', {
    admin_token: adminToken, path, part, manual_channels: manual,
  })
}

// csvPath 兼容原字段名，接受 CSV、ZWRAW、录制清单和 Zstd 录制包。
export function saveVideoSource(source: VideoSourceSettings, adminToken: string, csvText?: string, csvPath?: string,
  recordingPart?: string, manualChannels = false): Promise<{ source: VideoSourceSettings; reference_invalidated: boolean }> {
  return window.desktop.backend.request('POST', '/api/video/source/save', {
    // 通道量程是 Vue 响应式数组，跨 Electron 隔离边界前转成普通数组。
    source: JSON.parse(JSON.stringify(source)), admin_token: adminToken, csv_text: csvText, csv_path: csvPath,
    recording_part: recordingPart, manual_channels: manualChannels, keep_import: true,
  })
}

export interface AutoCalibration {
  tracked_layout?: WaveLayout
  layout: WaveLayout
  height_anchor: [number, number]
}

export interface WaveformSnapshot {
  original_bounds: XYDisplay['bounds']
  auto_calibration: AutoCalibration | null
  width: number
  height: number
  display: XYDisplay
  time_s: number
  duration_s: number
}

export function waveformSnapshot(adminToken: string, timeS = 0, previous?:XYDisplay['bounds']): Promise<WaveformSnapshot> {
  return window.desktop.backend.request('POST', '/api/video/snapshot', {
    admin_token: adminToken, time_s: timeS, previous_bounds: previous,
  })
}
