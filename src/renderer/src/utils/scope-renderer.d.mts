import type { ScopeDisplay, ScopeView } from '../services/scope-data'
export class Scope {
  constructor(canvas:HTMLCanvasElement, fitLevel?:number)
  setFit(level:number):void
  readonly viewState: ScopeView
  readonly viewBounds?: number[]
  fitView(ratio?:number):boolean
  resize():void
  update(data:ScopeDisplay):void
}
