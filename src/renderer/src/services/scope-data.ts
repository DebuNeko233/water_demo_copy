export interface ScopeView {
  level: number
  fitted_ratio?: number | null
  bounds?: number[] | null
  previous?: number[] | null
  checked?: number | null
  end?: number | null
  min_height?: number
}

export interface XYDisplay {
  warmup?: XYDisplay[]
  capture?: {view:ScopeView|null;restart:boolean}
  format: 'xy-f32le-link-v1'
  mode?: 'crt'|'xy'
  unit?: string
  bounds: [number,number,number,number]
  begin: number
  end: number
  reset: boolean
  sample_rate?: number
  protect_crossings?: boolean
  trail_span?: number
  tracking?: {top:number; bottom:number; baseline:number; baseline_bottom:number; crown_center?:number; crown_half?:number; crown_left?:number; crown_right?:number}
  viewport?: {auto:boolean; span:number}
  batches: {start:number; ranges?:number[][]; stop:number; paths:string[]; steps?:string[]; thinned?:boolean[]; seams?:number[][]}[]
}
export interface TimeDisplay {
  format: 'time-f32le-v1'
  mode: 'split'|'overlay'
  unit: string
  count: number
  values: string
  cuts: number[]
  labels: string[]
  ranges: [number,number][]
  times: [number,number]
  cursor?: number
  geometry?: [number,number]
}
export type ScopeDisplay = XYDisplay | TimeDisplay
