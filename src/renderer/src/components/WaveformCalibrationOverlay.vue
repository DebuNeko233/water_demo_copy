<script setup lang="ts">
import { computed, ref } from 'vue'
import { REGION_COLORS as palette, REGION_FILL_OPACITY } from '../utils/waveform-colors.mjs'
import { dragBox, dragLayout, regionRectangles, displayRectangles, type WaveHandle, type WaveLayout } from '../utils/waveform-layout.mjs'

const props = defineProps<{ modelValue: WaveLayout; detailed?: boolean; readonly?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: WaveLayout] }>()
const svg = ref<SVGSVGElement | null>(null)
const boxes = computed(() => props.detailed ? regionRectangles(props.modelValue) : displayRectangles(props.modelValue))
const isBaseline=(id:number)=>id===(props.detailed?7:2)
const color=(id:number)=>isBaseline(id)?'#ebd291':palette[id-1]
const baseline = computed(() => props.modelValue.baseline)
const baselineHandles = computed(() => {
  const r=baseline.value
  if(!r)return []
  return [
    {key:'baseline-left',x:r.x,y:r.y+r.height/2},
    {key:'baseline-right',x:r.x+r.width,y:r.y+r.height/2},
    {key:'baseline-top',x:r.x+r.width/2,y:r.y},
    {key:'baseline-bottom',x:r.x+r.width/2,y:r.y+r.height},
  ] as {key:WaveHandle;x:number;y:number}[]
})
const handles = computed(() => {
  const l = props.modelValue
  const c=l.center_x, o=l.outer_half_width, mid=((props.detailed?l.split_y:l.top_y)+l.bottom_y)/2
  const topMid=(l.top_y+l.split_y)/2
  const items:{key:WaveHandle;x:number;y:number}[] = [
    { key:'outer-left', x:c-o,y:mid },{ key:'outer-right',x:c+o,y:mid },
    { key:'top', x:c,y:l.top_y },{ key:'bottom',x:c,y:l.bottom_y },
  ]
  if (props.detailed) items.push(
    {key:'inner-left',x:c-l.inner_half_width,y:mid},{key:'inner-right',x:c+l.inner_half_width,y:mid},
    {key:'top-left',x:c-l.top_half_width,y:topMid},{key:'top-right',x:c+l.top_half_width,y:topMid},
    {key:'split',x:c,y:l.split_y},
  )
  return items
})
let drag: { pointer:number;handle:WaveHandle;start:DOMPoint;layout:WaveLayout } | null = null
function point(e: PointerEvent): DOMPoint | null {
  const matrix = svg.value?.getScreenCTM()
  return matrix ? new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse()) : null
}
function begin(e:PointerEvent,handle:WaveHandle) {
  if (props.readonly || e.button!==0 || drag) return
  const p=point(e)
  if (!p || !svg.value) return
  e.preventDefault(); e.stopPropagation()
  drag={pointer:e.pointerId,handle,start:p,layout:{...props.modelValue}}
  svg.value.setPointerCapture(e.pointerId)
}
function move(e:PointerEvent) {
  if (!drag || drag.pointer!==e.pointerId) return
  const p=point(e)
  if (!p) return
  const {layout,handle,start}=drag
  const dx=p.x-start.x, dy=p.y-start.y
  // 移动及基线共用不重叠约束，详细模式可直接拖动内部边界。
  if (!props.detailed || handle==='move' || handle.startsWith('baseline-')) {
    emit('update:modelValue',dragBox(layout,handle,dx,dy))
  } else {
    const limit=(layout.baseline?.y??layout.height)-layout.bottom_y
    emit('update:modelValue',dragLayout(layout,handle,dx,handle==='bottom'?Math.min(dy,limit):dy))
  }
}
function end(e:PointerEvent) {
  if (drag?.pointer===e.pointerId) drag=null
}
</script>

<template>
  <svg ref="svg" class="wave-overlay" :viewBox="`0 0 ${modelValue.width} ${modelValue.height}`"
       preserveAspectRatio="none" :class="{locked:readonly}"
       @pointermove="move" @pointerup="end" @pointercancel="end" @lostpointercapture="end">
    <g v-for="r in boxes" :key="r.id">
      <rect :x="r.x" :y="r.y" :width="r.width" :height="r.height" :stroke="color(r.id)"
            :fill="color(r.id)" :fill-opacity="REGION_FILL_OPACITY" stroke-width="1.6" vector-effect="non-scaling-stroke"
            class="wave-region" @pointerdown="begin($event,isBaseline(r.id)?'baseline-move':'move')" />
      <text :x="r.x+4" :y="r.y+Math.min(12,r.height/2)" :fill="color(r.id)"
            :font-size="Math.max(12, modelValue.height*.035)" text-anchor="start"
            dominant-baseline="central">{{r.id}}</text>
    </g>
    <g v-if="!readonly">
      <circle v-for="h in baselineHandles" :key="h.key" :cx="h.x" :cy="h.y"
              :r="Math.max(4,modelValue.height*.009)" fill="#fff"
              stroke="#334155" vector-effect="non-scaling-stroke"
              :class="['wave-handle', ['baseline-left','baseline-right'].includes(h.key)?'horizontal':'vertical']"
              @pointerdown="begin($event,h.key)"/>
      <circle v-for="h in handles" :key="h.key" :cx="h.x" :cy="h.y"
              :r="Math.max(4,modelValue.height*.009)" fill="#fff" stroke="#334155"
              vector-effect="non-scaling-stroke"
              :class="['wave-handle', ['top','split','bottom'].includes(h.key)?'vertical':'horizontal']"
              @pointerdown="begin($event,h.key)" />
    </g>
  </svg>
</template>

<style scoped>
.wave-overlay {position:absolute;inset:0;width:100%;height:100%;touch-action:none;user-select:none;pointer-events:auto}
.wave-overlay text {pointer-events:none;font-weight:600;paint-order:stroke;stroke:#111;stroke-width:1px}
.wave-region {cursor:move}
.wave-handle.horizontal {cursor:ew-resize}
.wave-handle.vertical {cursor:ns-resize}
.wave-overlay.locked {pointer-events:none}
</style>
