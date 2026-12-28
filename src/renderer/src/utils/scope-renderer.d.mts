import type { ScopeDisplay, ScopeView } from '../services/scope-data'
export interface ViewAdjustment { dx?:number; dy?:number; zoom?:number; center?:boolean }
export class Scope {
  constructor(canvas:HTMLCanvasElement, fitLevel?:number)
  setFit(level:number):void
  readonly viewState: ScopeView
  readonly viewBounds?: number[]
  fitView(ratio?:number):boolean
  adjustView(change:ViewAdjustment):void
  resize():void
  update(data:ScopeDisplay):void
}
