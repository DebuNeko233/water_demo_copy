<script setup lang="ts">
const emit = defineEmits<{
  pan: [dx: number, dy: number]
  zoom: [factor: number]
  center: []
}>()
const arrows = [
  { label: '向左平移', icon: '←', dx: -48, dy: 0 },
  { label: '向上平移', icon: '↑', dx: 0, dy: -48 },
  { label: '向下平移', icon: '↓', dx: 0, dy: 48 },
  { label: '向右平移', icon: '→', dx: 48, dy: 0 },
]
</script>

<template>
  <div class="crt-control-pad" role="group" aria-label="波形视图控制">
    <button v-for="arrow in arrows" :key="arrow.label" type="button"
      :title="arrow.label" :aria-label="arrow.label"
      @click="emit('pan', arrow.dx, arrow.dy)">{{ arrow.icon }}</button>
    <button type="button" title="放大" aria-label="放大" @click="emit('zoom', 1.25)">＋</button>
    <button type="button" title="缩小" aria-label="缩小" @click="emit('zoom', 0.8)">－</button>
    <button type="button" title="中心回零" aria-label="中心回零" @click="emit('center')">⌖</button>
  </div>
</template>

<style scoped>
.crt-control-pad {
  position:absolute; right:14px; bottom:14px; z-index:1;
  display:grid; grid-template-columns:repeat(4,30px); grid-auto-rows:30px; gap:4px;
  opacity:0; pointer-events:none; transition:opacity .15s;
}
.point-viewport:hover .crt-control-pad, .video-stage:hover .crt-control-pad,
.crt-control-pad:has(button:focus-visible) { opacity:1; pointer-events:auto }
@media (hover:none) {
  .crt-control-pad { opacity:1; pointer-events:auto }
}
button {
  border:1px solid #415366; background:rgba(13,25,35,.86); border-radius:5px;
  color:#d4efe1; font-size:16px; cursor:pointer; padding:0;
}
button:hover, button:focus-visible { background:#28506a; border-color:#79abc5 }
</style>
