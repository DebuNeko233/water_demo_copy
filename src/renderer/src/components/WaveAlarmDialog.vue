<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import type { WaveAlarm } from '../services/waveform-video'
import { regionLabel } from '../utils/incident-replay'
import WaveScope from './WaveScope.vue'

const props = defineProps<{alarm: WaveAlarm; pending: WaveAlarm[]; detailed:boolean}>()
const emit = defineEmits<{read: []; snooze: []; select: [id:number]}>()
const dialog = ref<HTMLDialogElement>()
function timestamp(alarm: WaveAlarm) {
  if (alarm.clock) return alarm.clock
  const tenths = Math.round(alarm.time_s * 10)
  return String(Math.floor(tenths / 600)).padStart(2,'0') + ':' +
    ((tenths % 600) / 10).toFixed(1).padStart(4,'0')
}

async function moveTab(delta: number) {
  const items = props.pending
  const i = items.findIndex(item => item.id === props.alarm.id)
  emit('select', items[(i + delta + items.length) % items.length]!.id)
  await nextTick()
  dialog.value?.querySelector<HTMLButtonElement>('[aria-selected="true"]')?.focus()
}

// 原生对话框管理焦点，不调用暂停、停止检测或归档已读接口。
onMounted(() => dialog.value?.showModal())
onBeforeUnmount(() => dialog.value?.close())
</script>

<template>
  <dialog ref="dialog" role="alertdialog" aria-labelledby="wave-alarm-title" aria-describedby="wave-alarm-issue"
          class="wave-alarm" :class="{stacked:pending.length>1,compact:!detailed}" @cancel.prevent="emit('read')" @keydown.esc.stop>
    <header>
      <svg width="25" height="25" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M10.3 3.4a2 2 0 0 1 3.4 0l9 15.6a2 2 0 0 1-1.7 3H3a2 2 0 0 1-1.7-3Z" fill="#ff6468"/>
        <path d="M12 9v5m0 3.4v.1" stroke="#101f30" stroke-width="2.4" stroke-linecap="round"/>
      </svg>
      <h2 id="wave-alarm-title">波形报警</h2>
      <button class="modal-close" aria-label="关闭报警" @click="emit('read')">×</button>
    </header>
    <div class="body">
      <div v-if="pending.length>1" class="tabs" role="tablist" aria-label="未读报警" aria-orientation="vertical"
           @keydown.up.prevent="moveTab(-1)" @keydown.down.prevent="moveTab(1)">
        <button v-for="item in pending" :id="'alarm-tab-'+item.id" :key="item.incident_id ?? item.id" role="tab"
                :aria-selected="item.id===alarm.id" :tabindex="item.id===alarm.id?0:-1"
                aria-controls="alarm-detail" @click="emit('select',item.id)">
          <b v-if="detailed">{{item.titles.join('、')}}</b>
          <time>{{timestamp(item)}}</time>
        </button>
      </div>
      <section id="alarm-detail" :role="pending.length>1?'tabpanel':undefined"
               :aria-labelledby="pending.length>1?'alarm-tab-'+alarm.id:undefined">
        <strong v-if="detailed" id="wave-alarm-issue" :class="{multiple:alarm.titles.length>1}">{{alarm.titles.join('、')}}</strong>
        <strong v-else id="wave-alarm-issue">波形异常</strong>
        <div class="stamp">{{alarm.clock?'发生时间':'回放位置'}}<time>{{timestamp(alarm)}}</time><span v-if="detailed && alarm.regions?.length">{{regionLabel(alarm.regions)}}</span></div>
        <div v-if="detailed && alarm.display?.batches.length" class="alarm-wave" aria-label="报警时波形">
          <WaveScope :key="alarm.incident_id ?? alarm.id" recorded :display="alarm.display"/>
        </div>
        <p v-else-if="detailed">报警时无可显示的波形</p>
      </section>
    </div>
    <footer>
      <button type="button" class="btn btn-muted" @click="emit('snooze')">1分钟内不再提醒</button>
      <button type="button" class="btn btn-primary" autofocus @click="emit('read')">已读</button>
    </footer>
  </dialog>
</template>

<style scoped>
.wave-alarm{--single:min(600px,max(420px,calc((100vh - 245px)*4/3 + 48px)));width:min(var(--single),92vw);max-height:94vh;margin:auto;
  padding:0 22px;border:1px solid #486881;border-top:4px solid #ff6267;border-radius:10px;
  color:#f3f8ff;background:linear-gradient(145deg,#12293e,#0b1d2e);box-shadow:0 18px 70px #0009;
  -webkit-app-region:no-drag}
.wave-alarm.compact{--single:354px}
.compact section{text-align:center;padding:24px 0 10px}
.compact strong{color:#ff898e}
.compact .tabs{padding-top:5px}
.compact .tabs button{padding:8px 10px}
.compact .tabs time{color:inherit}
.compact.stacked .body{grid-template-columns:124px minmax(0,1fr)}
.compact footer{justify-content:center}
.stamp span{margin-left:16px}
.wave-alarm[open]{display:flex;flex-direction:column}
.wave-alarm::backdrop{background:#01091299;backdrop-filter:blur(2px)}
.wave-alarm.stacked{width:min(94vw,calc(var(--single) + 185px))}
.body{display:grid;grid-template-columns:minmax(0,1fr);min-height:0}
.stacked .body{grid-template-columns:clamp(115px,20vw,165px) minmax(0,1fr);gap:20px}
.tabs{min-height:100%;height:0;overflow:auto;padding-top:14px;scrollbar-width:thin}
.tabs button{display:grid;width:100%;gap:6px;margin-bottom:8px;padding:12px;text-align:left;
  color:#dae6ef;border:1px solid #34516a;border-radius:6px;background:#132c41;cursor:pointer}
.tabs b{font-size:15px;line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.tabs time{margin:0;color:#adc3d5;font-size:13px}
.tabs button:hover{background:#213e53}
.tabs button[aria-selected=true]{border-color:#ff7b80;background:#382634;color:#ff999c;box-shadow:inset 3px 0 #ff686c}
.tabs button:focus-visible{outline:2px solid #69cdfb;outline-offset:-3px}
header,footer{display:flex;align-items:center;gap:12px}
header{padding:12px 0;border-bottom:1px solid #34516a}
h2{font-size:19px;margin:0;flex:1}
section{min-height:0;overflow:auto;padding:14px 0 0}
strong{display:block;font-size:27px;line-height:1.32}
strong.multiple{font-size:20px}
.stamp,p{font-size:14px;color:#aac5db;margin:6px 0 14px}
time{margin-left:10px;font-variant-numeric:tabular-nums}
.alarm-wave{width:100%;aspect-ratio:1.84;border:1px solid #2e4d62;border-radius:6px;overflow:hidden;background:#071721}
footer{padding:14px 0 17px;justify-content:flex-end;flex-wrap:wrap}
footer button{font-size:15px}
footer .btn-primary{width:112px}
</style>
