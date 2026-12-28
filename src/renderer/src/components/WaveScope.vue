<script setup lang="ts">
import {computed, onMounted, onBeforeUnmount, ref, watch} from 'vue'
import type { ScopeDisplay } from '../services/scope-data'
import { fitLevel } from '../services/scope-fit'
import { frameAxis, scopeFraming } from '../services/scope-framing'
import { planeRatioFactor } from '../utils/scope-viewport.mjs'
import { Scope } from '../utils/scope-renderer.mjs'
import { displayRectangles, type WaveLayout } from '../utils/waveform-layout.mjs'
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
  const items=displayRectangles(props.layout)
  // 沿用 XY 投影的 3.75% 横向边距和 5% 纵向边距。只变换矩形，标签保持原字号。
  let sx=1,sy=1,tx=0,ty=0
  if(view.value && props.display.format==='xy-f32le-link-v1'){
    const [l,r,b,t]=props.layout.projection??props.display.bounds
    const [x0,x1,y0,y1]=view.value
    sx=(r-l)/(x1-x0)
    sy=(t-b)/(y1-y0)
    tx=props.layout.width*(.0375*(1-sx)+.925*(l-x0)/(x1-x0))
    ty=props.layout.height*(.95*(1-sy)-.9*(b-y0)/(y1-y0))
  }
  return items.map(box=>({...box,x:box.x*sx+tx,y:box.y*sy+ty,width:box.width*sx,height:box.height*sy,color:(box.id===2?props.baselineBad||props.bad?.includes(7):props.bad?.some(id=>id>=1&&id<=6))
    ?'#ff5568':box.id===1?REGION_COLORS[0]:'#ebd291'}))
})
// 检测图和两框共用一个坐标平面。标定编辑器与采集器时域图保留原始坐标。
const framed=computed(()=>props.display.format==='xy-f32le-link-v1' && !!props.display.viewport)
const aspect=computed(()=>scopeFraming.ratio * planeRatioFactor)
const planeStyle=computed(()=>{
  if(!framed.value)return
  const {size,x,y}=scopeFraming
  // 标定框可能伸到电压视野之外，取并集留出边线，偏移只使用剩余空间。
  // 满幅时也能利用投影留白微调，但不允许触及轨迹或标定框。
  let left=.025,top=.03,right=.975,bottom=.97
  if(props.layout){
    const {width,height}=props.layout
    for(const r of boxes.value){
      left=Math.min(left,r.x/width-.008)
      top=Math.min(top,r.y/height-.012)
      right=Math.max(right,(r.x+r.width)/width+.008)
      bottom=Math.max(bottom,(r.y+r.height)/height+.012)
    }
  }
  const horizontal=frameAxis(left,right,x), vertical=frameAxis(top,bottom,y)
  return {
    width:`min(${size/horizontal.span}cqw, ${size*aspect.value/vertical.span}cqh)`,
    aspectRatio:String(aspect.value),
    left:`${horizontal.position}%`,top:`${vertical.position}%`,
    transform:`translate(${horizontal.translate}%, ${vertical.translate}%)`,
  }
})
const labelScale=computed(()=>framed.value && props.layout
  ? (props.layout.width/props.layout.height)/aspect.value : 1)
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
  <div class="wave-scope" :class="{framed}">
    <div class="plane" :style="planeStyle">
      <canvas ref="canvas" aria-label="原始波形"/>
      <svg v-if="layout" :viewBox="'0 0 '+layout.width+' '+layout.height" preserveAspectRatio="none">
        <g v-for="r in boxes" :key="r.id" :fill="r.color">
          <rect :x="r.x" :y="r.y" :width="r.width" :height="r.height" fill-opacity=".10" :stroke="r.color"/>
          <text :transform="`translate(${r.x+3} ${r.y+13}) scale(${labelScale} 1)`" font-size="12">{{r.id}}</text>
        </g>
      </svg>
    </div>
  </div>
</template>
<style scoped>
.wave-scope,.plane{position:relative;width:100%;height:100%;min-height:0}
.framed{container-type:size;overflow:hidden;background:#071824}
.framed .plane{position:absolute;height:auto}
.framed svg{overflow:visible}
.framed rect{vector-effect:non-scaling-stroke}
canvas,svg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
</style>
