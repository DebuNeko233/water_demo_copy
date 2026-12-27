<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import type { WaveAlarm } from '../services/waveform-video'
import WaveScope from './WaveScope.vue'

const props = defineProps<{alarm: WaveAlarm}>()
const emit = defineEmits<{read: []}>()
const dialog = ref<HTMLDialogElement>()
const timestamp = computed(() => {
  if (props.alarm.clock) return props.alarm.clock
  const tenths = Math.round(props.alarm.time_s * 10)
  return String(Math.floor(tenths / 600)).padStart(2,'0') + ':' +
    ((tenths % 600) / 10).toFixed(1).padStart(4,'0')
})

// 原生对话框管理焦点，不调用暂停、停止检测或归档已读接口。
onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" role="alertdialog" aria-labelledby="wave-alarm-title" aria-describedby="wave-alarm-issue"
          class="wave-alarm" @cancel.prevent="emit('read')" @keydown.esc.stop>
    <header>
      <svg width="25" height="25" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M10.3 3.4a2 2 0 0 1 3.4 0l9 15.6a2 2 0 0 1-1.7 3H3a2 2 0 0 1-1.7-3Z" fill="#ff6468"/>
        <path d="M12 9v5m0 3.4v.1" stroke="#101f30" stroke-width="2.4" stroke-linecap="round"/>
      </svg>
      <h2 id="wave-alarm-title">波形报警</h2>
      <button class="modal-close" aria-label="关闭报警" @click="emit('read')">×</button>
    </header>
    <section>
      <div id="wave-alarm-issue">
        <strong :class="{multiple:alarm.titles.length>1}">{{alarm.titles.join('、')}}</strong>
        <span v-if="alarm.regions.length">区域 {{alarm.regions.join('、')}}</span>
      </div>
      <div class="stamp">{{alarm.clock?'发生时间':'回放位置'}}<time>{{timestamp}}</time></div>
      <div v-if="alarm.display?.batches.length" class="alarm-wave" aria-label="报警时波形">
        <WaveScope recorded :display="alarm.display" :layout="alarm.layout"
                   :bad="alarm.regions" :baseline-bad="alarm.regions.includes(7)"/>
      </div>
      <p v-else>报警时无可显示的波形</p>
    </section>
    <footer><button class="btn btn-primary" autofocus @click="emit('read')">已读</button></footer>
  </dialog>
</template>

<style scoped>
.wave-alarm{width:min(600px,92vw,max(420px,calc((100vh - 245px)*4/3 + 48px)));max-height:94vh;margin:auto;
  padding:0 22px;border:1px solid #486881;border-top:4px solid #ff6267;border-radius:10px;
  color:#f3f8ff;background:linear-gradient(145deg,#12293e,#0b1d2e);box-shadow:0 18px 70px #0009;
  -webkit-app-region:no-drag}
.wave-alarm[open]{display:flex;flex-direction:column}
.wave-alarm::backdrop{background:#01091299;backdrop-filter:blur(2px)}
header,footer,#wave-alarm-issue{display:flex;align-items:center;gap:12px}
header{padding:12px 0;border-bottom:1px solid #34516a}
h2{font-size:19px;margin:0;flex:1}
section{min-height:0;overflow:auto;padding:14px 0 0}
#wave-alarm-issue{flex-wrap:wrap;gap:6px 12px;line-height:1.32}
strong{font-size:27px}
strong.multiple{font-size:20px}
span{background:#562b36;color:#ff8c8d;padding:4px 10px;font-size:14px;border-radius:5px;font-weight:600}
.stamp,p{font-size:14px;color:#aac5db;margin:6px 0 14px}
time{margin-left:10px;font-variant-numeric:tabular-nums}
.alarm-wave{width:100%;aspect-ratio:4/3;border:1px solid #2e4d62;border-radius:6px;overflow:hidden;background:#071721}
footer{padding:14px 0 17px;justify-content:flex-end}
footer button{font-size:15px;width:112px}
</style>
