<script setup lang="ts">
import { computed, ref } from 'vue'
import { REGION_COLORS as palette, REGION_FILL_OPACITY } from '../utils/waveform-colors.mjs'
import { dragBox, displayRectangles, type WaveHandle, type WaveLayout } from '../utils/waveform-layout.mjs'

const props = defineProps<{ modelValue: WaveLayout; readonly?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: WaveLayout] }>()
const svg = ref<SVGSVGElement | null>(null)
const boxes = computed(() => displayRectangles(props.modelValue))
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
  const c=l.center_x, o=l.outer_half_width, mid=(l.top_y+l.bottom_y)/2
  return [
    { key:'outer-left', x:c-o,y:mid },{ key:'outer-right',x:c+o,y:mid },
    { key:'top', x:c,y:l.top_y },{ key:'bottom',x:c,y:l.bottom_y },
  ] as { key:WaveHandle;x:number;y:number }[]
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
  if (p) emit('update:modelValue',dragBox(drag.layout,drag.handle,p.x-drag.start.x,p.y-drag.start.y))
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
      <rect :x="r.x" :y="r.y" :width="r.width" :height="r.height" :stroke="r.id===1?palette[0]:'#ebd291'"
            :fill="r.id===1?palette[0]:'#ebd291'" :fill-opacity="REGION_FILL_OPACITY" stroke-width="1.6" vector-effect="non-scaling-stroke"
            class="wave-region" @pointerdown="begin($event,r.id===1?'move':'baseline-move')" />
      <text :x="r.x+4" :y="r.y+Math.min(12,r.height/2)" :fill="r.id===1?palette[0]:'#ebd291'"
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
              :class="['wave-handle', ['top','bottom'].includes(h.key)?'vertical':'horizontal']"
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
