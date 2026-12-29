export interface BaselineROI { x:number; y:number; width:number; height:number }
export interface WaveLayout {
  width: number
  height: number
  projection?: [number,number,number,number]
  center_x: number
  top_y: number
  split_y: number
  bottom_y: number
  outer_half_width: number
  inner_half_width: number
  top_half_width: number
  baseline?: BaselineROI | null
}
export interface WaveRectangle { id:number; x:number; y:number; width:number; height:number }
export type WaveHandle = 'move'|'center'|'outer-left'|'outer-right'|'inner-left'|'inner-right'|'top-left'|'top-right'|'top'|'split'|'bottom'|'baseline-move'|'baseline-left'|'baseline-right'|'baseline-top'|'baseline-bottom'
export function validateLayout(l: WaveLayout): boolean
export function defaultLayout(width:number,height:number): WaveLayout
export function displayRectangles(l:WaveLayout): WaveRectangle[]
export function regionRectangles(l:WaveLayout): WaveRectangle[]
export function projectedRectangles(l:WaveLayout,display:import('../services/scope-data').ScopeDisplay,view?:number[],detailed?:boolean):WaveRectangle[]
export function dragBox(l:WaveLayout,handle:WaveHandle,dx:number,dy:number): WaveLayout
export function rectangles(l:WaveLayout): WaveRectangle[]
export function dragLayout(l:WaveLayout,handle:WaveHandle,dx:number,dy:number): WaveLayout

export function withBaseline(l:WaveLayout):WaveLayout

export interface ActiveGeometry {
  active_layout?: WaveLayout | null
  active_rows?: [number,number,number] | null
  active_center_x?: number | null
}
export function activeLayout(layout:WaveLayout|null|undefined, geometry?:ActiveGeometry):WaveLayout|null|undefined
export function reprojectCalibration(layout:WaveLayout, before:number[], after:number[], anchor:[number,number]|null):
  {layout:WaveLayout;anchor:[number,number]|null}
