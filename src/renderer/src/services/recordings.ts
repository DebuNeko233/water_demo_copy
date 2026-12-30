import type { ScopeDisplay } from './scope-data'
export interface RecorderStatus {
  id: string
  state: 'idle'|'recording'|'stopping'|'complete'|'partial'|'error'
  frames: number
  blocks: number
  pre_blocks: number
  queued: number
  capacity: number
  gaps: number
  reason: string
  native: boolean
  disconnected: boolean
  hardware_connected: boolean
}
export interface RecentCapture {
  path:string
  created:number
  frames:number
  rate:number
  source:string
}
export interface RecordingItem {
  id: string
  created: number
  readable: boolean
  complete: boolean
  frames?: number
  rate?: number
  source?: string
}
export interface Playback {
  recorded_scale:boolean
  window_s:number
  display_window_ms:number
  handle: string
  frames: number
  rate: number
  channels: string[]
  segments: number
  unit: string
  x: string
  y: string
  ttl: string
  independent: boolean
  indexed: boolean
  gaps: number
  complete: boolean|null
}
export interface ScopeFrame {
  cursor?: string
  start: number
  count: number
  display: ScopeDisplay
  breaks: number
  triggers: number|null
}
export interface MonitorBlock {
  serial:number
  frames:number
  hardware:boolean
  mask:number
  epoch:number
  mapping:[string,string,string]
  rate:number
  start:number
  values:string
}
interface Responses {
  preview: MonitorBlock | {offline:true} | null
  start: RecorderStatus
  stop: RecorderStatus
  status: RecorderStatus
  list: RecordingItem[]
  open: Playback
  view: ScopeFrame
  export: {name:string; frames:number}
}

export function recordings<K extends keyof Responses>(token:string, action:K, body:Record<string,unknown>={}):Promise<Responses[K]> {
  return window.desktop.backend.request('POST','/api/recordings/'+action,{...body,admin_token:token})
}
