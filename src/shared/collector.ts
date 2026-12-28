import type { CrtRunConfig, PointWindowMode } from './injectorConfig'
import type { HardwareBlockSize } from './hardwareRanges'

export type Source = 'mock' | 'hantek'
export type Unit = 'V' | 'mV'
export interface RecordingConfig {
  source: Source
  output: string
  mask: number
  rate: number
  blockSize: HardwareBlockSize
  segmentSeconds: number
  segmentMb: number
  unit: Unit
  names: string[]
  /** SDK vertical range indices, in physical CH1–CH4 order. */
  rangeIndices: number[]
  /** Display-only CRT configuration; raw captured data are never TTL-filtered. */
  injector?: CrtRunConfig
  cloud?: CrtRunConfig
}
export interface ExportConfig {
  input: string
  output: string
  mask: number
  start: number
  count: number
  pointsPerFile: number
  unit: Unit
}
export type AcqEvent = {
  type: string
  rate?: number
  folder?: string
  channel_mask?: number
  total_frames?: number
  ttl_present?: boolean
  crt_density_active?: boolean
  display_only?: boolean
  generation?: number
  display_pending_blocks?: number
  display_reset_frames?: number
  disk_free_bytes?: number
  width?: number
  height?: number
  encoding?: 'dense_u16' | 'sparse_u32_u16' | 'dense_u32' | 'sparse_u32_u32' | 'dense_u32_age8' | 'sparse_u32_u32_age8'
  request_id?: number
  transport_id?: number
  window_mode?: PointWindowMode
  window_seconds?: number
  retained_points?: number
  in_view_points?: number
  occupied_pixels?: number
  peak_hits?: number
  point_limit?: number
  coverage_s?: number
  count_limited?: boolean
  bounds?: [number, number, number, number]
  /** Bounded Base64 density snapshot or legacy uint16 increment. */
  data_base64?: string
  processed?: number
  visible?: number
  blanked?: number
  unknown?: number
  invalid?: number
  out_of_range?: number
  saturated_hits?: number
  display_dropped_frames?: number
  final?: boolean
  displayed_frames?: number
  packets?: number
  message?: string
  source?: string
  continuity?: string
  captured?: number
  written?: number
  pending_blocks?: number
  elapsed_s?: number
  recorded_time_pct?: number
  data?: [number, number][][]
  /** Time-aligned preview samples (<=512 rows, enabled channels in ascending order). */
  aligned_samples?: number[][]
  /** Analog TTL at integer sample_index + configured offset; null when unavailable. */
  ttl_aligned?: Array<number | null>
  frames?: number
  files?: number
  output?: string
  code?: number
}

export interface CollectorApi {
  chooseDirectory(): Promise<string|null>
  openOutput(directory: string): Promise<void>
  chooseInput(directory?:boolean): Promise<string|null>
  chooseReplay(): Promise<string|null>
  status(): Promise<{recording:boolean;available:boolean;platform:string;defaultOutput:string;defaultExport:string}>
  capabilities(source:Source, mask:number): Promise<{rates:number[];recommended:number;note:string}>
  record(cfg:RecordingConfig): Promise<{started:boolean}>
  display(cfg:RecordingConfig): Promise<{started:boolean}>
  stop(): Promise<{stopped:boolean}>
  updateCrt(cfg:CrtRunConfig): Promise<{updated:boolean}>
  exportCsv(cfg:ExportConfig):Promise<{type:string;files?:number;frames?:number;output?:string}>
  replay(cfg:{input:string;ttlChannel:number;ttlDelaySamples:number;injector?:CrtRunConfig}):Promise<{complete:boolean}>
  onEvent(callback:(event:AcqEvent)=>void):()=>void
}
