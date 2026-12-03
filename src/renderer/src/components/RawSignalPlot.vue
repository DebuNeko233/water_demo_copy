<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import type { RawView } from '../services/raw-signal'

const props = defineProps<{ view: RawView; mode: 'time' | 'xy'; units: { scan: string; beam: string } }>()
const canvas = ref<HTMLCanvasElement | null>(null)
let observer: ResizeObserver | undefined
function draw() {
  const el = canvas.value
  if (!el) return
  const width = el.clientWidth, height = el.clientHeight
  if (!width || !height) return
  const dpr = window.devicePixelRatio || 1
  el.width = Math.round(width * dpr); el.height = Math.round(height * dpr)
  const ctx = el.getContext('2d')
  if (!ctx) return
  ctx.scale(dpr, dpr); ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, width, height)
  ctx.font = '11px sans-serif'
  const padded = (range: [number, number]): [number, number] => {
    const gap = Math.max(range[1] - range[0], 1e-6) * .05
    return [range[0] - gap, range[1] + gap]
  }
  function axes(top: number, bottom: number, xr: [number, number], yr: [number, number], label: string) {
    const c = ctx!
    const left = 62, right = width - 20
    const x = (v: number) => left + (v - xr[0]) / (xr[1] - xr[0]) * (right - left)
    const y = (v: number) => bottom - (v - yr[0]) / (yr[1] - yr[0]) * (bottom - top)
    c.fillStyle = '#253749'; c.textAlign = 'left'; c.fillText(label, left, top - 10)
    for (let i = 0; i <= 4; i++) {
      const px = left + (right - left) * i / 4, py = bottom - (bottom - top) * i / 4
      c.strokeStyle = '#e2e8ef'; c.lineWidth = 1; c.beginPath()
      c.moveTo(left, py); c.lineTo(right, py); c.moveTo(px, top); c.lineTo(px, bottom); c.stroke()
      c.fillStyle = '#62758b'; c.textAlign = 'right'; c.fillText((yr[0] + (yr[1] - yr[0]) * i / 4).toFixed(2), left - 8, py + 4)
      const digits = xr[1] - xr[0] < .001 ? 6 : xr[1] - xr[0] < .1 ? 4 : 2
      c.textAlign = 'center'; c.fillText((xr[0] + (xr[1] - xr[0]) * i / 4).toFixed(digits), px, bottom + 18)
    }
    return { x, y }
  }
  const view = props.view
  if (props.mode === 'xy') {
    const { x, y } = axes(32, height - 38, padded(view.bounds.scan), padded(view.bounds.beam), `BEAM (${props.units.beam})`)
    ctx.fillStyle = '#14845b'; ctx.globalAlpha = .42
    for (const point of view.xy_points) ctx.fillRect(x(point[0]), y(point[1]), 1.5, 1.5)
    ctx.globalAlpha = 1; ctx.textAlign = 'center'; ctx.fillStyle = '#253749'
    ctx.fillText(`SCAN (${props.units.scan})`, width / 2, height - 5)
  } else {
    for (const [index, key, color] of [[1, 'scan', '#2877b9'], [2, 'beam', '#14845b']] as const) {
      const top = index === 1 ? 30 : height / 2 + 24
      const bottom = index === 1 ? height / 2 - 28 : height - 32
      const { x, y } = axes(top, bottom, [view.start_s, view.end_s], padded(view.bounds[key]), `${key.toUpperCase()} (${props.units[key]})`)
      ctx.strokeStyle = color; ctx.lineWidth = 1; ctx.beginPath()
      view.time_points.forEach((point, i) => { if (i === 0) ctx.moveTo(x(point[0]), y(point[index])); else ctx.lineTo(x(point[0]), y(point[index])) })
      ctx.stroke()
    }
    ctx.textAlign = 'center'; ctx.fillStyle = '#253749'; ctx.fillText('相对时间 (s)', width / 2, height - 3)
  }
}
watch(() => [props.view, props.mode, props.units], draw, { flush: 'post' })
onMounted(() => { observer = new ResizeObserver(draw); if (canvas.value) observer.observe(canvas.value); draw() })
onBeforeUnmount(() => observer?.disconnect())
</script>

<template><canvas ref="canvas" class="raw-canvas" role="img" :aria-label="mode === 'xy' ? '同步 SCAN–BEAM XY 点图' : 'SCAN 与 BEAM 同步时域波形'"/></template>
<style scoped>.raw-canvas{display:block;width:100%;height:350px;border-radius:6px}@media(max-height:800px){.raw-canvas{height:290px}}</style>
