import type { ScopeDisplay } from '../services/scope-data'
export class Scope {
  constructor(canvas:HTMLCanvasElement, fitLevel?:number)
  setFit(level:number):void
  resize():void
  update(data:ScopeDisplay):void
}
