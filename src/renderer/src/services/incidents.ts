import type { ScopeDisplay, XYDisplay } from './scope-data'
import type { WaveLayout } from '../utils/waveform-layout.mjs'
import type { Operation } from './user-management'

export interface Incident {
  id: number
  at: string
  source: 'demo'|'live_demo'|'csv'|'file'|'usb'|'rtsp'|'hantek'
  outcome: 'active'|'interrupted'|'recovered'
  evidence: 'writing'|'partial'|'complete'
  ended: string|null
  duration: number|null
}
export interface IncidentDetail extends Incident {
  can_view_rules?: boolean
  continuity_unverified?: boolean
  actor: Pick<Operation,'username'|'role'|'account_id'>|null
  hits: string[]
  regions: number[]
  pairs: string[]
  reference: string|null
  version: string
  frame: number
  time_s: number
  abnormal_s: number
  baseline_pixels: number|null
  display?: XYDisplay|null
  reconstructed?: boolean
  replay?: "pending"|"ready"|null
  layout?: WaveLayout|null
  baseline_bad?: boolean|null
  signal: boolean
  wave: { count: number; first: number; geometry: [number,number]; rate: number; truncated: boolean }|null
  rules: Record<string,{title:string; mode:string; version:string}>
  reports: Record<string,{triggered:boolean; hits:number[]; reason:string; mode:string}>
  operations: Operation[]
}
export interface IncidentPlot {
  display: ScopeDisplay
  start: number
  count: number
  sample: number
  scan: number
  beam: number
  t: number
  begin: number
  end: number
}
export function listIncidents(admin_token:string,before?:number,limit?:number):Promise<{
  rows:Incident[]; more:boolean; enabled:boolean; failed:boolean
}> {
  return window.desktop.backend.request('POST','/api/incidents/list',{admin_token,before,limit})
}
export function getIncident(admin_token:string,id:number):Promise<IncidentDetail> {
  return window.desktop.backend.request('POST','/api/incidents/detail',{admin_token,id})
}
export function getPlot(admin_token:string,id:number,start:number,count:number,cursor:number,mode:'split'|'xy'):Promise<IncidentPlot> {
  return window.desktop.backend.request('POST','/api/incidents/view',{admin_token,id,start,count,cursor,mode})
}

export interface ReplayFrame {
  time: number
  frame: number
  ng: boolean
  trigger: boolean
  layout: WaveLayout|null
  regions: number[]
  baseline_bad: boolean|null
  display: Omit<XYDisplay,'batches'>
  indices: number[]
}
export interface ReplayClip {
  frames: ReplayFrame[]
  warmup?: ReplayFrame[]
  batches: XYDisplay['batches']
}
export function getReplay(admin_token:string,id:number):Promise<ReplayClip|{pending:boolean}> {
  return window.desktop.backend.request('POST','/api/incidents/replay',{admin_token,id})
}
