import type { ScopeDisplay } from '../services/scope-data'
export class Scope {
  constructor(canvas:HTMLCanvasElement)
  resize():void
  update(data:ScopeDisplay):void
}
