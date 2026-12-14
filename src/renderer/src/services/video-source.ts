/** Backend-owned video selection. Only admins may edit camera endpoints. */
import type { WaveLayout } from '../utils/waveform-layout.mjs'

export type VideoSourceKind = 'file' | 'rtsp' | 'usb' | 'demo' | 'csv' | 'live_demo' | 'hantek'

export interface VideoSourceSettings {
  kind: VideoSourceKind
  device_rate: number
  device_ranges: [number, number, number, number]
  demo_case: string
  demo_seed: number
  demo_duration: number
  demo_sample_rate: number
  raw_window_s: number
  recording_start_s: number
  recording_duration_s: number
  scan_min: number
  scan_max: number
  beam_min: number
  beam_max: number
  scan_channel: 'X1'|'Y1'|'X2'|'Y2'
  beam_channel: 'X1'|'Y1'|'X2'|'Y2'
  ttlb_channel: ''|'X1'|'Y1'|'X2'|'Y2'
  raw_id: string
  raw_collector: boolean
  file_path: string
  rtsp_url: string
  usb_index: number
}

export interface VideoSourceStatus {
  notice?: string
  kind: VideoSourceKind
  usb_index: number
}

export const DEFAULT_VIDEO_SOURCE: VideoSourceSettings = {
  device_rate: 1250000, device_ranges: [8, 8, 8, 8],
  demo_case: 'normal', demo_seed: 42, demo_duration: 6, demo_sample_rate: 20000,
  recording_start_s: 0, recording_duration_s: 0,
  raw_window_s: .5, scan_min: -3, scan_max: 3, beam_min: -.2, beam_max: 2.2,
  scan_channel: 'X1', beam_channel: 'Y1', ttlb_channel: '', raw_id: '', raw_collector: false,
  kind: 'file', file_path: '', rtsp_url: '', usb_index: 0,
}

export function publicVideoSource(): Promise<VideoSourceStatus> {
  return window.desktop.backend.request('GET', '/api/video/source')
}

export function adminVideoSource(adminToken: string): Promise<VideoSourceSettings> {
  return window.desktop.backend.request('POST', '/api/video/source/config', {
    admin_token: adminToken,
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

// csvPath 兼容原字段名，接受 CSV、ZWRAW 和录制清单。
export function saveVideoSource(source: VideoSourceSettings, adminToken: string, csvText?: string, csvPath?: string,
  recordingPart?: string, manualChannels = false): Promise<{ source: VideoSourceSettings; reference_invalidated: boolean }> {
  return window.desktop.backend.request('POST', '/api/video/source/save', {
    // 通道量程是 Vue 响应式数组，跨 Electron 隔离边界前转成普通数组。
    source: JSON.parse(JSON.stringify(source)), admin_token: adminToken, csv_text: csvText, csv_path: csvPath,
    recording_part: recordingPart, manual_channels: manualChannels,
  })
}

export interface AutoCalibration {
  layout: WaveLayout
  height_anchor: [number, number]
}

export interface CameraSnapshot {
  auto_calibration: AutoCalibration | null
  width: number
  height: number
  jpeg_base64: string
  time_s: number
  duration_s: number
}

export function cameraSnapshot(adminToken: string, timeS = 0): Promise<CameraSnapshot> {
  return window.desktop.backend.request('POST', '/api/video/snapshot', {
    admin_token: adminToken, time_s: timeS,
  })
}
