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
}
export interface RecordingItem {
  id: string
  created: number
  readable: boolean
  complete: boolean
  frames?: number
  source?: string
}
export interface Playback {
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
  start: number
  count: number
  display: ScopeDisplay
  breaks: number
  triggers: number|null
}
interface Responses {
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
