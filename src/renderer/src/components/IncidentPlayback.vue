<script setup lang="ts">
import {computed, onBeforeUnmount, onMounted, ref, shallowRef} from 'vue'
import {getReplay, type IncidentDetail, type ReplayClip} from '../services/incidents'
import {abnormalBands, frameAt, replayAnnotation, replayDisplay} from '../utils/incident-replay'
import WaveScope from './WaveScope.vue'

const props=defineProps<{incident:IncidentDetail;token:string;annotated:boolean}>()
const clip=shallowRef<ReplayClip>()
const display=shallowRef(props.incident.display!)
const index=ref(0), playing=ref(false), speed=ref(1)
const frame=computed(()=>clip.value?.frames[index.value])
const annotation=computed(()=>replayAnnotation(props.incident,frame.value))
const start=computed(()=>clip.value?.frames[0].time??0)
const end=computed(()=>clip.value?.frames.at(-1)?.time??0)
const bands=computed(()=>clip.value?abnormalBands(clip.value.frames):[])
const message=ref(props.incident.replay==='pending'?'回放写入中…':'读取回放…')
let closed=false, initial=true, clock=0, sourceTime=0, animation=0
let timer:ReturnType<typeof setTimeout>|undefined

async function load(){
  try {
    const data=await getReplay(props.token,props.incident.id)
    if(closed)return
    if('pending' in data){
      if(data.pending)timer=setTimeout(load,1000)
      else message.value=''
      return
    }
    const anchor=data.frames.findIndex(f=>f.time===0 && f.frame===props.incident.frame)
    if(anchor<0||data.frames.length<2)throw new Error()
    index.value=anchor
    clip.value=data
  } catch {if(!closed)message.value='回放不可用'}
}

function pause(){
  cancelAnimationFrame(animation)
  playing.value=false
}
function move(to:number, sequential=false){
  if(!clip.value||to===index.value)return
  display.value=replayDisplay(clip.value,to,sequential?index.value:-1)
  index.value=to
}
function seek(time:number){
  pause()
  initial=false
  if(clip.value)move(frameAt(clip.value.frames,time))
}
function tick(now:number){
  if(!playing.value||!clip.value)return
  if(clock)sourceTime+=Math.max(0,now-clock)*speed.value/1000
  clock=now
  // 即便机器忙或加速播放，仍显示一次本条记录的首个 NG。
  const crossed=frame.value!.time<0 && sourceTime>=0
  move(frameAt(clip.value.frames,crossed?0:sourceTime),true)
  if(frame.value!.time>=end.value)pause()
  else animation=requestAnimationFrame(tick)
}
function toggle(){
  if(playing.value)return pause()
  if(initial||index.value===clip.value!.frames.length-1)move(0)
  initial=false
  sourceTime=frame.value!.time
  clock=0
  playing.value=true
  animation=requestAnimationFrame(tick)
}
function label(t:number){return (t>0?'+':'')+t.toFixed(2)+' s'}
onMounted(()=>{timer=setTimeout(load,150)})
onBeforeUnmount(()=>{closed=true;clearTimeout(timer);pause()})
</script>

<template>
  <div class="screen">
    <WaveScope :display="display" :layout="annotated?annotation.layout:null"
               :bad="annotation.regions" :baseline-bad="annotation.baseline_bad"
               :recorded="true"/>
    <small v-if="!clip">{{message}}</small>
  </div>
  <div v-if="frame" class="player">
    <button :aria-label="playing?'暂停回放':'播放回放'" @click="toggle">
      <svg viewBox="0 0 16 16"><path :d="playing?'M3 2h3v12H3zM10 2h3v12h-3z':'M3 1l11 7-11 7z'"/></svg>
    </button>
    <output :class="{ng:frame.ng}">{{label(frame.time)}}</output>
    <div class="track">
      <div class="rail">
        <i v-for="band in bands" :key="band.left" :style="{left:band.left+'%',width:band.width+'%'}"/>
        <b :style="{left:(-100*start/(end-start))+'%'}"/>
      </div>
      <input type="range" aria-label="异常回放进度" :min="start" :max="end" step="any" :value="frame.time"
             :aria-valuetext="label(frame.time)" @input="seek(($event.target as HTMLInputElement).valueAsNumber)">
    </div>
    <select aria-label="回放速度" :value="speed" @change="speed=Number(($event.target as HTMLSelectElement).value)">
      <option v-for="rate in [0.25,0.5,1,2]" :key="rate" :value="rate">{{rate}}×</option>
    </select>
    <button @click="seek(0)">定位异常</button>
  </div>
</template>

<style scoped>
.screen{width:100%;min-height:155px;flex:1;border:1px solid var(--line);background:#071824;border-radius:9px;overflow:hidden;position:relative;container-type:size;display:grid;place-items:center}
.screen>.wave-scope{width:min(100cqw,133.33333cqh);height:auto;aspect-ratio:4/3}
small{position:absolute;bottom:10px;right:12px;color:var(--hint)}
.player{display:flex;align-items:center;gap:12px;font-size:13px;font-variant-numeric:tabular-nums;color:#cfe4f6}
button,select{height:30px;color:inherit;background:#142c40;border:1px solid #31506a;border-radius:6px;font:inherit;cursor:pointer;padding:0 9px}
button:first-child{width:32px;display:grid;place-items:center;padding:0;color:var(--accent)}
button:hover,select:hover{border-color:var(--accent)}
svg{width:15px;fill:currentColor}
output{width:7ch;white-space:nowrap}
.ng{color:#ff8992}
.track{position:relative;flex:1;display:grid;align-items:center}
.rail{position:absolute;inset:50% 7px auto;transform:translateY(-50%);background:#37546b;height:5px;border-radius:4px}
i,b{position:absolute;background:#ff6675;height:100%;min-width:3px;border-radius:4px}
b{top:-4px;width:2px;min-width:2px;height:13px;background:#ff8992}
input{position:relative;width:100%;appearance:none;margin:0;background:transparent;cursor:pointer;height:24px}
input::-webkit-slider-thumb{appearance:none;background:#d8f8ff;border:3px solid #25b7ed;border-radius:50%;width:14px;height:14px}
</style>
