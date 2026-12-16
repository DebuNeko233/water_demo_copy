<script setup lang="ts">
import { computed, defineAsyncComponent, nextTick, onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { recordings, type RecorderStatus, type RecentCapture } from '../services/recordings'

const props = defineProps<{token:string; session:string|null; live:boolean; detecting:boolean; playing:boolean; monitorError:string}>()
const emit=defineEmits<{disconnected:[]; stage:[target:HTMLElement|null]; toggleDisplay:[]}>()
const loadFailed=ref(false)
const Collector=defineAsyncComponent({
  loader:()=>import('../collector/Collector.vue'),
  onError(_,retry,fail,attempts){if(attempts===1)retry();else{loadFailed.value=true;fail()}}
})
const open=ref(false), pre=ref(true), changing=ref(false)
const state=ref<RecorderStatus>()
const active=computed(()=>state.value?.state==='recording')
const warn=computed(()=>['error','partial'].includes(state.value?.state??''))
const problem=ref(''), notice=ref('')
const trigger=ref<HTMLButtonElement>()
const workbench=ref<{busy:boolean}>()
const recent=shallowRef<RecentCapture[]>([])
function remember(item:RecentCapture){
  recent.value=[item,...recent.value.filter(x=>x.path!==item.path)].slice(0,20)
}
let pollId=0, polling=false
let statusTimer:ReturnType<typeof setInterval>|undefined
async function status(){
  if(changing.value||polling)return
  const id=++pollId
  polling=true
  try {
    const next=await recordings(props.token,'status')
    if(id!==pollId)return
    state.value=next
    problem.value=''
  } catch { if(id===pollId)problem.value='无法读取录制状态，请检查后端连接' }
  finally {polling=false}
}
async function toggleRecording(){
  if(changing.value||!state.value||state.value.state==='stopping'||(!active.value&&!props.session))return
  changing.value=true
  pollId++
  try {
    state.value=active.value
      ? await recordings(props.token,'stop',{id:state.value.id})
      : await recordings(props.token,'start',{session_id:props.session,pre:pre.value})
    notice.value=''
  } catch { notice.value='录制操作未完成，请核对实时来源和设备连接' }
  finally {changing.value=false;void status()}
}
async function disconnect(){
  if(props.detecting||active.value||state.value?.state==='stopping'||!props.session||changing.value)return
  changing.value=true
  pollId++
  try{
    await window.desktop.backend.request('POST','/api/video/stop',{admin_token:props.token,session_id:props.session})
    emit('disconnected')
    notice.value=''
  }catch{notice.value='设备断开失败，请检查当前会话'}
  finally{changing.value=false;void status()}
}
// 工作区挂在 body 上，打开期间不让 Tab 键进入背后的检测页。
let background:HTMLElement|null=null
function restoreBackground(){
  if(background)background.inert=false
  background=null
}
function close(){
  if(workbench.value?.busy||changing.value)return
  restoreBackground()
  open.value=false
  void nextTick(()=>trigger.value?.focus())
}
function show(){
  notice.value=''
  loadFailed.value=false
  const app=trigger.value?.closest<HTMLElement>('#app')
  if(app&&!app.inert){background=app;app.inert=true}
  open.value=true
  void status()
}
onMounted(()=>{
  void status()
  statusTimer=setInterval(status,1000)
})
onBeforeUnmount(()=>{restoreBackground();pollId++;clearInterval(statusTimer)})
</script>

<template>
  <button ref="trigger" class="btn btn-muted" :class="{recording:active,issue:warn||problem}" @click="show">
    {{active?(state?.disconnected?'录制断流':'● 录制中'):warn?'录制需检查':problem?'录制状态未知':'录制与回放'}}
  </button>
  <Teleport to="body">
    <div v-if="open" class="collector-frame">
      <div v-if="!workbench" class="opening" role="status">
        {{loadFailed?'Wave Collector 加载失败，请重启应用':'正在打开 Wave Collector…'}}
        <button class="btn btn-muted" @click="close">返回检测</button>
      </div>
      <Collector ref="workbench" :token="token" :session="live?session:null" :detecting="detecting"
        :playing="playing" :monitor-error="monitorError" @stage="emit('stage',$event)" @toggle-display="emit('toggleDisplay')"
        :recorder="state" :changing="changing" v-model:pre="pre" :recent="recent"
        @remember="remember" @disconnect="disconnect" @toggle-record="toggleRecording" @back="close">
        <footer v-if="problem || notice" role="status">{{problem || notice}}
          <button v-if="notice" @click="notice=''">关闭</button>
        </footer>
      </Collector>
    </div>
  </Teleport>
</template>

<style scoped>
.collector-frame{position:fixed;inset:0;z-index:1250;overflow:auto;background:#091320;color:#dceafa;-webkit-app-region:no-drag}
.opening{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;gap:18px}
.recording{color:#ff9c9c;border-color:#ad5359;background:#542536}
.issue{color:#ffb278!important}
footer{padding:10px 22px;background:#402918;color:#ffc691;display:flex;align-items:center;justify-content:space-between;font-size:13px}
footer button{background:none;border:0;color:inherit}
</style>
