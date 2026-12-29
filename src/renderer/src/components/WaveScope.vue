<script setup lang="ts">
import {computed, onMounted, onBeforeUnmount, ref, watch} from 'vue'
import type { ScopeDisplay } from '../services/scope-data'
import { fitLevel } from '../services/scope-fit'
import { frameAxis, scopeFraming } from '../services/scope-framing'
import { planeRatioFactor } from '../utils/scope-viewport.mjs'
import { Scope, type ViewAdjustment } from '../utils/scope-renderer.mjs'
import { projectedRectangles, type WaveLayout } from '../utils/waveform-layout.mjs'
import { REGION_COLORS } from '../utils/waveform-colors.mjs'

const props=defineProps<{display:ScopeDisplay;detailed?:boolean;recorded?:boolean;layout?:WaveLayout|null;bad?:number[];baselineBad?:boolean|null}>()
const canvas=ref<HTMLCanvasElement>()
const view=ref<number[]>()
const fittedRatio=ref<number|null>()
function fitView(){
  if(!scope?.fitView(scopeFraming.ratio))return false
  fittedRatio.value=scopeFraming.ratio
  view.value=scope.viewBounds
  return true
}
function adjustView(change:ViewAdjustment){
  scope?.adjustView(change)
  view.value=scope?.viewBounds
}
defineExpose({fitView,adjustView,viewState:()=>scope?.viewState})
function update(display:ScopeDisplay){
  if(display.format==='xy-f32le-link-v1'&&!display.capture&&!props.recorded)scope?.setFit(fitLevel.value)
  scope?.update(display)
  view.value=scope?.viewBounds
  fittedRatio.value=scope?.viewState.fitted_ratio
}
const boxes=computed(()=>{
  if (!props.layout) return []
  const items=projectedRectangles(props.layout,props.display,view.value,props.detailed)
  return items.map(box=>{
    const baseline=box.id===(props.detailed?7:2)
    const hit=props.detailed && (props.bad?.includes(box.id) || (baseline && props.baselineBad))
    return {...box,color:hit?'#ff5568':baseline?'#ebd291':REGION_COLORS[box.id-1]}
  })
})
// 拆分框只更新 SVG，不重建波形画布。
const framed=computed(()=>props.display.format==='xy-f32le-link-v1' && !!props.display.viewport)
// 使用原始标定画幅，只有手动取景才应用点击时的目标比例。
const aspect=computed(()=>fittedRatio.value ? fittedRatio.value * planeRatioFactor : 4/3)
const planeStyle=computed(()=>{
  if(!framed.value)return
  const {size,x,y}=scopeFraming
  // 标定框可能伸到电压视野之外，取并集留出边线，偏移只使用剩余空间。
  // 满幅时也能利用投影留白微调，但不允许触及轨迹或标定框。
  // 给跟踪框预留固定上下边距，避免框线靠边时反复改变画布大小。
  const tracking=props.display.format==='xy-f32le-link-v1' && props.display.tracking
  let left=.025,top=tracking?-.03:.03,right=.975,bottom=tracking?1.03:.97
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
          <text :transform="`translate(${r.x+3} ${r.y+Math.min(13,r.height/2+4)}) scale(${labelScale} 1)`" font-size="12">{{r.id}}</text>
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
