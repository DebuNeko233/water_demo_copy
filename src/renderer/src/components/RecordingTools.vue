<script setup lang="ts">
import WaveScope from './WaveScope.vue'
import { defineAsyncComponent, computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { recordings, type Playback, type RecorderStatus, type RecordingItem, type ScopeFrame } from '../services/recordings'

const props = defineProps<{token:string; session:string|null; live:boolean;detecting:boolean}>()
const emit=defineEmits<{disconnected:[]}>()
async function disconnect(){
  if(props.detecting||active.value||!props.session||changing.value)return
  changing.value=true
  try{
    await window.desktop.backend.request('POST','/api/video/stop',{admin_token:props.token,session_id:props.session})
    emit('disconnected')
  }catch{notice.value='设备断开失败，请检查当前会话'}
  finally{changing.value=false;void status()}
}
const Collector=defineAsyncComponent(()=>import('../collector/Collector.vue'))
const station=ref(false), sharedSession=ref<string|null>(null)
const workbench=ref<{busy:boolean}>()
function back(){
  if(!workbench.value?.busy)station.value=false
}
async function review(selected:string){
  back()
  mode.value='split'
  await load({selected,physical:true})
}
const open = ref(false), pre = ref(true), changing = ref(false), saving = ref(false)
const state = ref<RecorderStatus>()
const catalog = ref<RecordingItem[]>([])
const selected = ref<Playback>()
const frame = ref<ScopeFrame>()
const mode = ref('split'), channels = ref<string[]>([]), x = ref(''), y = ref(''), ttl = ref('')
const start = ref(0), width = ref(10000), playing = ref(false), interval = ref(400)
const first = ref(0), end = ref(0), notice = ref(''), problem = ref(''), loading = ref(false)
const modes = {split:'分轨',overlay:'叠加',xy:'XY 轨迹',crt:'CRT 余辉'}
const labels = {idle:'未录制',recording:'录制中',stopping:'正在写入',complete:'已保存',partial:'部分保存',error:'写入失败'}
const reasons:Record<string,string> = {
  acquisition_gap:'检测到采集中断，请核对数据缺口',disk_full:'磁盘空间不足',queue_full:'写盘积压，已停止录制',rate_changed:'采样率变化，已停止录制',
  archive_limit:'已达单次录制上限，请开始新录制',source_closed:'来源已关闭',empty:'未收到有效样点',write_failed:'写盘或校验失败，请检查存储设备'
}
const active = computed(()=>state.value?.state==='recording')
const warn = computed(()=>state.value?.state==='partial'||state.value?.state==='error')
const count = computed(()=>Math.min(width.value,selected.value?.frames??0))
const maxStart = computed(()=>Math.max(0,(selected.value?.frames??0)-1))
const pair = computed(()=>mode.value==='xy'||mode.value==='crt')
const channelName = (name:string)=>'CH'+(['X1','Y1','X2','Y2'].indexOf(name)+1)
const format = (n:number)=>n.toLocaleString()
let requestId=0, pollId=0, timer:ReturnType<typeof setTimeout>|undefined
let statusTimer:ReturnType<typeof setInterval>|undefined
let polling=false

async function refresh(){
  try { catalog.value=await recordings(props.token,'list') }
  catch { notice.value='无法读取录制目录' }
}
async function status(){
  if(changing.value||polling)return
  const id=++pollId
  polling=true
  try {
    const next=await recordings(props.token,'status')
    if(id!==pollId)return
    const before=state.value
    state.value=next
    problem.value=''
    if(open.value&&before?.state!==next.state&&['complete','partial','error'].includes(next.state))void refresh()
  } catch { if(id===pollId)problem.value='无法读取录制状态，请检查后端连接' }
  finally {polling=false}
}
async function toggleRecording(){
  if(changing.value)return
  changing.value=true
  pollId++
  try {
    state.value=active.value
      ? await recordings(props.token,'stop',{id:state.value!.id})
      : await recordings(props.token,'start',{session_id:props.session,pre:pre.value})
    notice.value=''
  } catch { notice.value='录制操作未完成，请核对实时来源和设备连接' }
  finally {changing.value=false;void status()}
}
function pause(){
  playing.value=false
  clearTimeout(timer)
}
function close(){
  pause()
  requestId++
  loading.value=false
  open.value=false
}
async function show(){
  open.value=true
  await Promise.all([refresh(),status()])
}
async function load(file:{id:string}|{selected:string;physical?:boolean}){
  pause()
  const id=++requestId
  loading.value=true
  selected.value=undefined
  frame.value=undefined
  notice.value=''
  try {
    const data=await recordings(props.token,'open',file)
    if(id!==requestId)return
    selected.value=data
    if(data.channels.length<2)mode.value='split'
    x.value=data.x;y.value=data.y;ttl.value=data.ttl
    channels.value=data.channels.slice()
    start.value=0
    width.value=Math.min(data.frames,Math.max(1000,Math.min(100000,Math.round(data.rate*.1))))
    first.value=0;end.value=width.value
    await draw()
  } catch { if(id===requestId)notice.value='无法打开录制，请检查清单、分段和采集索引是否完整' }
  finally { if(id===requestId)loading.value=false }
}
function external(e:Event){
  const input=e.target as HTMLInputElement
  const file=input.files?.[0]
  input.value=''
  if(!file)return
  const path=window.desktop.system.getPathForFile(file)
  if(path)void load({selected:path})
}
async function draw(){
  const data=selected.value
  if(!data)return
  clearTimeout(timer)
  const id=++requestId
  loading.value=true
  notice.value=''
  start.value=Math.max(0,Math.min(maxStart.value,Math.trunc(Number(start.value)||0)))
  width.value=Math.max(1,Math.min(250000,Math.trunc(Number(width.value)||1)))
  if(!pair.value&&!channels.value.length){
    pause();frame.value=undefined;loading.value=false;notice.value='至少选择一路时域通道';return
  }
  const began=performance.now()
  try{
    const next=await recordings(props.token,'view',{handle:data.handle,mode:mode.value,start:start.value,
      count:count.value,channels:channels.value.slice(),...(pair.value?{x:x.value,y:y.value,ttl:ttl.value}:{})})
    if(id!==requestId)return
    frame.value=next
    if(playing.value){
      if(next.start+next.count>=data.frames)pause()
      else timer=setTimeout(()=>{
        start.value=next.start+next.count
        void draw()
      },Math.max(0,interval.value-(performance.now()-began)))
    }
  } catch {
    if(id===requestId){pause();frame.value=undefined;notice.value='读取失败，请核对通道、文件及样点范围'}
  } finally { if(id===requestId)loading.value=false }
}
function axis(which:'x'|'y'){
  if(x.value===y.value){
    const other=selected.value!.channels.find(ch=>ch!==x.value&&ch!==ttl.value)
    if(which==='x')y.value=other!
    else x.value=other!
  }
  if(ttl.value===x.value||ttl.value===y.value)ttl.value=''
  void draw()
}
function play(){
  if(playing.value){pause();return}
  if(frame.value&&frame.value.start+frame.value.count>=selected.value!.frames)start.value=0
  playing.value=true
  void draw()
}
function move(n:number){
  pause()
  start.value=Math.min(maxStart.value,Math.max(0,start.value+n*width.value))
  void draw()
}
function useWindow(){
  if(frame.value){
    first.value=frame.value.start
    end.value=frame.value.start+frame.value.count
  }
}
async function save(){
  const data=selected.value
  if(!data||saving.value)return
  if(!Number.isInteger(first.value)||!Number.isInteger(end.value)||first.value<0||end.value<=first.value||
    end.value>data.frames||end.value-first.value>1000000){
    notice.value='请选择有效区间，单次最多导出 100 万行';return
  }
  pause()
  saving.value=true
  try {
    const out=await recordings(props.token,'export',{handle:data.handle,start:first.value,count:end.value-first.value})
    notice.value='已导出 '+format(out.frames)+' 行至 exports/'+out.name
  } catch { notice.value='导出失败，请检查文件和磁盘空间' }
  finally { saving.value=false }
}
async function folder(){
  try {await window.desktop.system.openRecordings(props.token)}
  catch {notice.value='无法打开录制目录'}
}
function escape(e:KeyboardEvent){if(e.key==='Escape'&&open.value){if(station.value)back();else close()}}
onMounted(()=>{
  void status()
  statusTimer=setInterval(status,1000)
  window.addEventListener('keydown',escape)
})
onBeforeUnmount(()=>{
  close();pollId++;clearInterval(statusTimer);window.removeEventListener('keydown',escape)
})
</script>

<template>
  <button class="btn btn-muted" :class="{recording:active,issue:warn||problem}" @click="show">
    {{active?(state?.disconnected?'录制断流':'● 录制中'):warn?'录制需检查':problem?'录制状态未知':'录制与回放'}}
  </button>
  <Teleport to="body">
    <div v-if="open&&station" class="collector-frame">
      <Collector ref="workbench" :token="token" :session="sharedSession" :recorder="state" :changing="changing"
        @toggle-record="toggleRecording" @back="back" @review="review"/>
    </div>
    <div v-else-if="open" class="scope-mask" @click.self="close">
      <section class="scope" role="dialog" aria-modal="true" aria-label="录制与波形回放">
        <header><strong>录制与波形回放</strong>
          <button v-if="state?.hardware_connected&&session" :disabled="detecting||active||changing||state.state==='stopping'" title="停止检测和录制后可释放设备" @click="disconnect">断开监控设备</button>
          <button class="right primary" @click="pause();sharedSession=live?session:null;station=true">Wave Collector</button>
          <button v-if="live&&session" @click="pause();sharedSession=null;station=true">独立采集</button>
          <button @click="folder">录制目录</button><button aria-label="关闭回放" @click="close">关闭</button>
        </header>
        <div class="capture bar">
          <button :disabled="changing||!state||state.state==='stopping'||(!active&&(!live||!session))"
            :class="active?'recording':'primary'" @click="toggleRecording">{{active?'停止录制':'开始录制'}}</button>
          <label><input v-model="pre" :disabled="active" type="checkbox">预录（1 秒内，最多 64 块）</label>
          <span v-if="state && state.state!=='idle'" :class="{issue:warn}">
            {{labels[state.state]}} · {{format(state.frames)}} 行
            <template v-if="state.pre_blocks"> · 预录 {{state.pre_blocks}} 块</template>
            <span v-if="state.gaps" class="issue"> · {{state.gaps}} 处断点</span>
          </span>
          <span v-if="state?.disconnected" class="issue">采集离线，等待重连</span>
          <span v-else-if="state?.reason" class="issue">{{reasons[state.reason]}}</span>
          <span v-else-if="!live||!session">请先连接实时模拟或 HT6004BX</span>
          <span v-else-if="active">关闭面板后继续录制</span>
          <span v-if="active && state?.queued">队列 {{state.queued}} / {{state.capacity}}</span>
        </div>
        <div class="body">
          <aside>
            <div class="bar"><strong>本机录制</strong><button class="right" @click="refresh">刷新</button></div>
            <label class="pick" title="选择 metadata.json 或任一分段，自动合并同一清单中的录制分段">打开外部录制<input type="file" accept=".zwraw,.json" @change="external"></label>
            <button v-for="item in catalog" :key="item.id" class="item" :disabled="!item.readable" @click="load({id:item.id})">
              {{new Date(item.created).toLocaleString()}}
              <small>{{!item.readable?'未完成或损坏':item.source==='live_demo'?'实时模拟':'HT6004BX'}} {{item.frames?format(item.frames)+' 行':''}}</small>
              <small v-if="item.readable&&!item.complete" class="issue">部分录制 · 请核对断点</small>
            </button>
          </aside>
          <main>
            <div v-if="!selected" class="empty">{{loading?'正在读取…':catalog.length?'选择录制文件':'暂无本机录制'}}</div>
            <template v-else>
              <div class="bar"><button v-for="(title,key) in modes" :key="key" :disabled="selected.channels.length<2&&(key==='xy'||key==='crt')" :class="{selected:mode===key}" @click="mode=key;draw()">{{title}}</button>
                <span class="right">{{selected.rate.toLocaleString()}} Sa/s · {{selected.segments}} 段 · {{(selected.frames/selected.rate).toFixed(3)}} s · {{selected.unit}}</span>
              </div>
              <div class="bar">
                <template v-if="pair">
                  <label v-for="a in (['x','y'] as const)" :key="a">{{a.toUpperCase()}}
                    <select v-if="a==='x'" v-model="x" @change="axis('x')"><option v-for="ch in selected.channels" :value="ch" :key="ch">{{channelName(ch)}}</option></select>
                    <select v-else v-model="y" @change="axis('y')"><option v-for="ch in selected.channels" :value="ch" :key="ch">{{channelName(ch)}}</option></select>
                  </label>
                  <label>TTLB <select v-model="ttl" @change="draw"><option value="">关闭</option>
                    <option v-for="ch in selected.channels.filter(v=>v!==x&&v!==y)" :key="ch" :value="ch">{{channelName(ch)}} 低有效</option>
                  </select></label>
                </template>
                <template v-else><label v-for="ch in selected.channels" :key="ch"><input v-model="channels" type="checkbox" :value="ch" @change="draw">{{channelName(ch)}}</label></template>
                <span class="right">{{selected.independent?'样点时间 · 跨触发连续性未知':'模拟数据'}} · 自动量程</span>
              </div>
              <div class="plot"><WaveScope v-if="frame" :display="frame.display"/><span v-if="loading">读取中…</span></div>
              <div class="bar">
                <span v-if="frame">{{(frame.start/selected.rate).toFixed(3)}}–{{((frame.start+frame.count)/selected.rate).toFixed(3)}} s · 样点 [{{format(frame.start)}}, {{format(frame.start+frame.count)}}) / {{format(selected.frames)}}<template v-if="frame.breaks"> · {{frame.breaks}} 处断开</template></span>
                <span v-if="selected.complete===false" class="issue">部分录制</span>
                <span v-if="!selected.indexed" class="issue">无触发索引</span>
              </div>
              <input v-model.number="start" class="slider" type="range" min="0" :max="maxStart" @change="move(0)" @pointerdown="pause">
              <div class="bar">
                <button @click="move(-1)">上一窗</button><button class="primary" @click="play">{{playing?'暂停':'播放'}}</button>
                <button :disabled="frame!=null&&frame.start+frame.count>=selected.frames" @click="move(1)">下一窗</button>
                <select v-model.number="interval" aria-label="播放间隔"><option :value="1000">1 秒/窗</option><option :value="400">0.4 秒/窗</option><option :value="150">0.15 秒/窗</option><option :value="1000/30">30 帧/秒</option></select>
                <label>播放起点 <input v-model.number="start" type="number" min="0" :max="maxStart" @change="move(0)"></label>
                <label>每窗 <input v-model.number="width" type="number" min="1" max="250000" @change="move(0)"></label>
              </div>
              <div class="bar export">
                <button @click="useWindow">取当前窗</button>
                <label>导出起点 <input v-model.number="first" type="number" min="0"></label>
                <label>终点（不含） <input v-model.number="end" type="number" min="1"></label>
                <button :disabled="saving" @click="save">{{saving?'正在导出…':'全通道 CSV'}}</button>
              </div>
            </template>
          </main>
        </div>
        <footer v-if="problem || notice" role="status">{{problem || notice}}</footer>
      </section>
    </div>
  </Teleport>
</template>

<style scoped>
.collector-frame{position:fixed;inset:0;z-index:1250;overflow:auto;background:#0c111b;-webkit-app-region:no-drag}
.collector-frame>:deep(.application){min-width:1040px}
.scope-mask{position:fixed;inset:0;z-index:1200;background:#020a14b8;display:grid;place-items:center;-webkit-app-region:no-drag}
.scope{display:flex;flex-direction:column;width:min(1380px,96vw);height:min(920px,94vh);background:#0b1928;border:1px solid #33506a;border-radius:12px;overflow:hidden;box-shadow:0 20px 60px #0008;font-size:13px;color:#dceafa;font-variant-numeric:tabular-nums}
header,.bar{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header,footer,.capture{padding:12px 18px;border-bottom:1px solid #263d53}
header strong{font-size:18px}span,small,footer,p{color:#98afc6}footer{border-top:1px solid #263d53;overflow-wrap:anywhere}
.capture{background:#102337}.body{display:grid;grid-template-columns:222px minmax(0,1fr);min-height:0;flex:1}
aside,main{overflow:auto;padding:14px}aside{border-right:1px solid #263d53}main{display:flex;flex-direction:column;gap:10px}
.scope button,.pick,select,input[type=number]{font:inherit;color:#d8e9fa;padding:6px 10px;background:#122a40;border:1px solid #345570;border-radius:5px}
button,.pick,select{cursor:pointer}.scope button:hover,.pick:hover,.scope .selected{color:#70dfff;border-color:#25afd9;background:#103848}
.scope button:disabled{opacity:.45;cursor:default}.scope .primary{background:#10668b;border-color:#229fc2;color:white}
.recording,.scope .recording{color:#ff9c9c;border-color:#ad5359;background:#542536}.issue{color:#ffb278!important}
.right{margin-left:auto}.item,.pick{display:block;width:100%;margin:10px 0;text-align:left}.item small{display:block;margin-top:4px}
.pick input{position:absolute;inset:0;width:100%;opacity:0;cursor:pointer}.pick{position:relative;text-align:center}.pick:focus-within{outline:2px solid #56caff}input[type=number]{width:101px}input{accent-color:#31b7dd}
.plot,.empty{position:relative;background:#0c141c;flex:1;min-height:175px;display:grid;place-items:center;border:1px solid #22394e;border-radius:6px;overflow:hidden}
.plot .wave-scope{position:absolute;width:100%;height:100%;object-fit:contain}.plot span{position:absolute;right:10px;top:10px}
@media(max-width:1050px){.body{grid-template-columns:178px minmax(0,1fr)}aside,main{padding:9px}.scope{font-size:12px}.bar{gap:6px}}
@media(max-height:660px){header,footer,.capture{padding:8px 12px}main{gap:6px}.plot,.empty{min-height:140px}}
</style>
