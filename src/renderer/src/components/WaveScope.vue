<script setup lang="ts">
import {computed, onMounted, onBeforeUnmount, ref, watch} from 'vue'
import type { ScopeDisplay } from '../services/scope-data'
import { fitLevel } from '../services/scope-fit'
import { Scope } from '../utils/scope-renderer.mjs'
import { rectangles, type WaveLayout } from '../utils/waveform-layout.mjs'
import { REGION_COLORS } from '../utils/waveform-colors.mjs'

const props=defineProps<{display:ScopeDisplay;recorded?:boolean;layout?:WaveLayout|null;bad?:number[];baselineBad?:boolean|null}>()
const canvas=ref<HTMLCanvasElement>()
const view=ref<number[]>()
function fitView(){
  if(!scope?.fitView())return false
  view.value=scope.viewBounds
  return true
}
defineExpose({fitView,viewState:()=>scope?.viewState})
function update(display:ScopeDisplay){
  if(display.format==='xy-f32le-link-v1'&&!display.capture&&!props.recorded)scope?.setFit(fitLevel.value)
  scope?.update(display)
  view.value=scope?.viewBounds
}
const boxes=computed(()=>{
  if (!props.layout) return []
  const items=rectangles(props.layout)
  if(props.layout.baseline) items.push({...props.layout.baseline,id:7})
  // 沿用 XY 投影的 3.75% 横向边距和 5% 纵向边距。只变换矩形，标签保持原字号。
  let sx=1,sy=1,tx=0,ty=0
  if(view.value && props.display.format==='xy-f32le-link-v1'){
    const [l,r,b,t]=props.display.bounds
    const [x0,x1,y0,y1]=view.value
    sx=(r-l)/(x1-x0)
    sy=(t-b)/(y1-y0)
    tx=props.layout.width*(.0375*(1-sx)+.925*(l-x0)/(x1-x0))
    ty=props.layout.height*(.95*(1-sy)-.9*(b-y0)/(y1-y0))
  }
  return items.map(box=>({...box,x:box.x*sx+tx,y:box.y*sy+ty,width:box.width*sx,height:box.height*sy,color:(box.id===7?props.baselineBad:props.bad?.includes(box.id))
    ?'#ff5568':REGION_COLORS[box.id-1]??'#f6d586'}))
})
let scope:Scope|undefined, observer:ResizeObserver|undefined
function resize(){scope?.resize()}
onMounted(()=>{
  scope=new Scope(canvas.value!,fitLevel.value)
  resize()
  update(props.display)
  observer=new ResizeObserver(resize)
  observer.observe(canvas.value!)
  window.addEventListener('resize',resize)
})
watch(fitLevel,level=>{if(!props.recorded)scope?.setFit(level)})
watch(()=>props.display,update)
onBeforeUnmount(()=>{
  observer?.disconnect()
  window.removeEventListener('resize',resize)
  scope=undefined
})
</script>
<template>
  <div class="wave-scope">
    <canvas ref="canvas" aria-label="原始波形"/>
    <svg v-if="layout" :viewBox="'0 0 '+layout.width+' '+layout.height" preserveAspectRatio="none">
      <g v-for="r in boxes" :key="r.id" :fill="r.color">
        <rect :x="r.x" :y="r.y" :width="r.width" :height="r.height" fill-opacity=".10" :stroke="r.color"/>
        <text :x="r.x+3" :y="r.y+13" font-size="12">{{r.id}}</text>
      </g>
    </svg>
  </div>
</template>
<style scoped>
.wave-scope{position:relative;width:100%;height:100%;min-height:0}
canvas,svg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
</style>
