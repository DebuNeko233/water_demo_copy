<script setup lang="ts">
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { ElIcon } from 'element-plus'
import { Refresh, Upload, VideoPlay, VideoPause, ArrowLeft, ArrowRight, Download, Files, Aim } from '@element-plus/icons-vue'
import SplineControls from '../components/SplineControls.vue'
import WaveScope from '../components/WaveScope.vue'
import WaveViewPad from '../components/WaveViewPad.vue'
import { recordings, type Playback, type RecentCapture, type RecordingItem, type ScopeFrame } from '../services/recordings'

const props=defineProps<{token:string; visible:boolean; recent:RecentCapture[]; revision:string}>()
const emit=defineEmits<{remember:[item:RecentCapture]}>()
const saving=ref(false)
type FileRef={id:string}|{selected:string;physical?:boolean}
const activeKey=ref(''), title=ref('')
const importFile=ref<HTMLInputElement>()
const catalogIssue=ref('')
const expanded=ref(false)
const refreshing=ref(false)
const keyOf=(file:FileRef)=>'id' in file?file.id:file.selected
const rows=computed(()=>[
  ...props.recent.map(item=>({...item,file:{selected:item.path,physical:item.source!=='external'},complete:true,readable:true})),
  ...catalog.value.map(item=>({...item,file:{id:item.id}}))
].sort((a,b)=>b.created-a.created))
function date(ms:number){
  return new Date(ms).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false})
}
function sourceLabel(source?:string){
  if(source==='live_demo')return '实时模拟'
  if(source==='mock')return '模拟设备'
  if(source==='external')return '外部录制'
  return 'HT6004BX'
}
const catalog = ref<RecordingItem[]>([])
const selected = ref<Playback>()
const frame = shallowRef<ScopeFrame>()
const mode = ref('xy'), channels = ref<string[]>([]), x = ref(''), y = ref(''), ttl = ref('')
const start = ref(0), width = ref(10000), playing = ref(false), interval = ref(400)
const first = ref(0), end = ref(0), notice = ref(''), loading = ref(false)
const scope = ref<InstanceType<typeof WaveScope>>()
const scopeKey = ref('')
const windowMs = ref(250)
const monitor = computed(()=>mode.value==='monitor')
const modes = {monitor:'检测画面',xy:'XY 轨迹',split:'分轨',overlay:'叠加',crt:'CRT 余辉'}
const fit = ref(false)
const recordedScale = computed(()=>selected.value?.recorded_scale && selected.value.x===x.value && selected.value.y===y.value)
const plotDisplay = computed(()=>{
  const display=frame.value?.display
  // 量程在工具提示中可见，曲线内部与检测页一致。
  return display?.format==='xy-f32le-link-v1' ? {...display,mode:undefined} : display
})
const axisTitle = computed(()=>{
  const d=frame.value?.display
  if(d?.format!=='xy-f32le-link-v1')return ''
  const [a,b,c,e]=d.bounds.map(v=>Number(v.toPrecision(4)))
  return 'X '+a+' … '+b+'   Y '+c+' … '+e+' '+d.unit
})
const count = computed(()=>{
  const data=selected.value
  if(!data)return 0
  const samples=monitor.value ? Math.max(1,Math.round(data.rate*windowMs.value/1000)) : width.value
  return Math.min(samples,data.frames)
})
const maxStart = computed(()=>Math.max(0,(selected.value?.frames??0)-(monitor.value?count.value:1)))
const pair = computed(()=>monitor.value||mode.value==='xy'||mode.value==='crt')
let tick=0
function nextStart(current:ScopeFrame){
  if(!monitor.value)return current.start+current.count
  // 每次移动约 1/30 秒，保留重叠部分。末尾停在最后一个完整视窗。
  // 按累计时间取整，避免 1.25 MSa/s 等档位每帧积累误差。
  const rate=selected.value!.rate
  const offset=(i:number)=>Math.ceil(i*rate/30-1e-7)
  const step=Math.min(current.count,Math.max(1,offset(tick+1)-offset(tick)))
  tick++
  return Math.min(maxStart.value,current.start+step)
}
function fitMonitor(){
  notice.value=scope.value?.fitView()?'':'当前没有可适应的完整波形'
}
function pan(dx:number,dy:number){scope.value?.adjustView({dx,dy})}
const channelName = (name:string)=>'CH'+(['X1','Y1','X2','Y2'].indexOf(name)+1)
const format = (n:number)=>n.toLocaleString()

let requestId=0, timer:ReturnType<typeof setTimeout>|undefined
let disposed=false
let refreshSerial=0
async function refresh(){
  const id=++refreshSerial
  refreshing.value=true
  try{
    const items=await recordings(props.token,'list')
    if(id!==refreshSerial)return
    catalog.value=items
    catalogIssue.value=''
  } catch { if(id===refreshSerial)catalogIssue.value='无法读取录制目录' }
  finally {if(id===refreshSerial)refreshing.value=false}
}
function pause(){
  playing.value=false
  clearTimeout(timer)
}
async function load(file:FileRef, label=''){
  if(saving.value)return
  activeKey.value=keyOf(file)
  title.value=label || ('selected' in file ? file.selected.split(/[\\/]/).slice(-2).join(' / ') : '本机录制')
  expanded.value=false
  pause()
  const id=++requestId
  loading.value=true
  selected.value=undefined
  frame.value=undefined
  notice.value=''
  try {
    const data=await recordings(props.token,'open',file)
    if(id!==requestId)return
    if('selected' in file && !props.recent.some(item=>item.path===file.selected))
      emit('remember',{path:file.selected,created:Date.now(),frames:data.frames,rate:data.rate,source:'external'})
    selected.value=data
    mode.value=data.channels.length<2?'split':'monitor'
    windowMs.value=data.display_window_ms??250
    fit.value=false
    x.value=data.x;y.value=data.y;ttl.value=data.ttl
    channels.value=data.channels.slice()
    start.value=0
    width.value=Math.min(data.frames,250000,Math.max(1,Math.round(data.rate*data.window_s)))
    first.value=0;end.value=count.value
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
  if(path)void load({selected:path},file.name)
}
async function draw(cursor?:string){
  const data=selected.value
  if(!data||disposed)return
  clearTimeout(timer)
  const id=++requestId
  loading.value=true
  notice.value=''
  windowMs.value=Math.max(20,Math.min(2000,Math.round(Number(windowMs.value)||250)))
  start.value=Math.max(0,Math.min(maxStart.value,Math.trunc(Number(start.value)||0)))
  width.value=Math.max(1,Math.min(250000,Math.trunc(Number(width.value)||1)))
  if(!pair.value&&!channels.value.length){
    pause();frame.value=undefined;loading.value=false;notice.value='至少选择一路时域通道';return
  }
  if(!cursor)tick=0
  const began=performance.now()
  const key=[data.handle,mode.value,x.value,y.value,ttl.value].join(':')
  const delay=monitor.value?Math.min(1000/30,windowMs.value):interval.value
  try{
    const next=await recordings(props.token,'view',{handle:data.handle,mode:mode.value,start:start.value,
      count:count.value,cursor,channels:channels.value.slice(),...(pair.value?{x:x.value,y:y.value,ttl:ttl.value,recorded_scale:!!recordedScale.value&&!fit.value}:{})})
    if(id!==requestId)return
    scopeKey.value=key
    frame.value=next
    if(playing.value && props.visible){
      if(next.start+next.count>=data.frames)pause()
      else timer=setTimeout(()=>{
        start.value=nextStart(next)
        void draw(next.cursor)
      },Math.max(0,delay-(performance.now()-began)))
    }
  } catch {
    if(id===requestId){pause();frame.value=undefined;notice.value='读取失败，请核对通道、文件及样点范围'}
  } finally { if(id===requestId)loading.value=false }
}
function axis(which:'x'|'y'){
  if(x.value===y.value){
    const available=selected.value!.channels.filter(ch=>ch!==x.value)
    const other=available.find(ch=>ch!==ttl.value)??available[0]
    if(which==='x')y.value=other!
    else x.value=other!
  }
  if(ttl.value===x.value||ttl.value===y.value)ttl.value=''
  void draw()
}
function play(){
  if(playing.value){pause();return}
  const current=frame.value
  let cursor:string|undefined
  if(current && current.start===start.value){
    if(current.start+current.count>=selected.value!.frames) start.value=0
    else {
      start.value=nextStart(current)
      cursor=current.cursor
    }
  }
  playing.value=true
  void draw(cursor)
}
function move(n:number){
  pause()
  start.value=Math.min(maxStart.value,Math.max(0,start.value+n*count.value))
  void draw()
}
function useWindow(){
  if(frame.value){
    pause()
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

function review(file:FileRef){
  void load(file)
}
watch(()=>props.visible,visible=>{
  if(!visible){pause();return}
  void refresh()
},{immediate:true})
watch(()=>props.revision,()=>{if(props.visible)void refresh()})
onBeforeUnmount(()=>{disposed=true;pause();requestId++;refreshSerial++})
defineExpose({review,saving})
</script>

<template>
  <div class="review-layout">
    <aside class="library">
      <div class="row">
        <h2>录制文件</h2>
        <button class="wc-tool push" title="刷新录制列表" aria-label="刷新录制列表" :disabled="refreshing" @click="refresh"><el-icon><Refresh/></el-icon></button>
      </div>
      <button class="wc-btn import" :disabled="saving" title="选择 metadata.json、ZWRAW 或 Zstd 录制包，自动合并同次录制" @click="importFile?.click()"><el-icon><Upload/></el-icon>打开外部录制</button>
      <input ref="importFile" hidden type="file" accept=".zwraw,.json,.zst,.zstd,.tzst" @change="external">
      <div v-if="catalogIssue" class="issue">{{catalogIssue}}</div>
      <div class="file-list">
        <button v-for="item in rows" :key="keyOf(item.file)" class="file-row"
          :aria-pressed="activeKey===keyOf(item.file)" :disabled="!item.readable||saving"
          :title="'selected' in item.file?item.file.selected:new Date(item.created).toLocaleString()"
          @click="load(item.file,item.source==='external'?'':sourceLabel(item.source)+' · '+date(item.created))">
          <strong>{{'selected' in item.file&&item.source==='external'?item.file.selected.split(/[\\/]/).pop():date(item.created)}}</strong>
          <small>{{item.readable?sourceLabel(item.source):'未完成或损坏'}}
            <template v-if="item.rate&&item.frames"> · {{(item.frames/item.rate).toFixed(2)}} s</template>
          </small>
          <small v-if="item.readable&&!item.complete" class="issue">部分录制 · 请核对断点</small>
        </button>
        <p v-if="!rows.length&&!refreshing">暂无录制</p>
      </div>
    </aside>
    <main class="player">
      <div v-if="!selected" class="empty">
        <el-icon :size="38"><Files/></el-icon>
        <strong>{{loading?'正在读取…':rows.length?'选择要回放的录制':'打开录制文件'}}</strong>
        <button v-if="!loading" class="wc-btn primary" @click="importFile?.click()">选择文件</button>
      </div>
      <template v-else>
        <div class="row summary">
          <h2>{{title}}</h2>
          <span class="push">{{selected.rate.toLocaleString()}} Sa/s · {{selected.segments}} 段 · {{format(selected.frames)}} 帧 · {{selected.unit}}</span>
        </div>
        <div class="review-scope">
          <div class="row options">
            <div class="mode-list">
              <button v-for="(label,key) in modes" :key="key" :disabled="selected.channels.length<2&&(key==='monitor'||key==='xy'||key==='crt')"
                :aria-pressed="mode===key" @click="mode=key;draw()">{{label}}</button>
            </div>
            <div v-if="pair" class="row push">
              <button v-if="monitor" class="wc-tool" title="适应当前波形" aria-label="适应当前波形" @click="fitMonitor"><el-icon><Aim/></el-icon></button>
              <button v-else-if="recordedScale" class="wc-tool" :aria-pressed="fit" :title="fit?'恢复录制量程':'自动适配当前窗口'"
                aria-label="自动适配当前窗口" @click="fit=!fit;draw()"><el-icon><Aim/></el-icon></button>
              <label>X<select v-model="x" @change="axis('x')"><option v-for="ch in selected.channels" :key="ch" :value="ch">{{channelName(ch)}}</option></select></label>
              <label>Y<select v-model="y" @change="axis('y')"><option v-for="ch in selected.channels" :key="ch" :value="ch">{{channelName(ch)}}</option></select></label>
              <label>TTLB<select v-model="ttl" @change="draw()"><option value="">关闭</option>
                <option v-for="ch in selected.channels.filter(v=>v!==x&&v!==y)" :key="ch" :value="ch">{{channelName(ch)}} 低有效</option>
              </select></label>
            </div>
            <div v-else class="row push">
              <label v-for="ch in selected.channels" :key="ch"><input v-model="channels" type="checkbox" :value="ch"
                :disabled="channels.length===1&&channels.includes(ch)" @change="draw()">{{channelName(ch)}}</label>
            </div>
          </div>
          <div class="plot point-viewport" :title="monitor?'':axisTitle" :class="{paired:!monitor&&plotDisplay?.format==='xy-f32le-link-v1'}">
            <!-- 切页只暂停，不销毁承载增量批次的画布。 -->
            <WaveScope v-if="plotDisplay" :key="scopeKey" ref="scope" :display="plotDisplay"/>
            <WaveViewPad v-if="monitor&&frame?.cursor" @pan="pan" @zoom="scope?.adjustView({zoom:$event})"
                         @center="scope?.adjustView({center:true})"/>
            <span v-if="loading&&!playing">读取中…</span>
          </div>
          <div class="row metadata">
            <SplineControls v-if="pair"/>
            <span v-if="frame">[{{format(frame.start)}}, {{format(frame.start+frame.count)}}) 帧</span>
            <span v-if="frame?.breaks" class="issue">{{frame.breaks}} 处断开</span>
            <span v-if="selected.complete===false" class="issue">部分录制</span>
            <span v-if="!selected.indexed" class="issue">无触发索引</span>
            <span class="push">{{selected.independent?'跨触发连续性未知':'模拟数据'}}</span>
          </div>
        </div>
        <div class="transport">
          <div class="row">
            <span class="clock">{{(start/selected.rate).toFixed(3)}} s</span>
            <input v-model.number="start" class="slider" aria-label="回放位置" type="range" min="0" :max="maxStart" @change="move(0)" @pointerdown="pause" @keydown="pause">
            <span class="clock">{{(selected.frames/selected.rate).toFixed(3)}} s</span>
          </div>
          <div class="row">
            <button class="wc-tool" title="上一窗" aria-label="上一窗" :disabled="start<=0" @click="move(-1)"><el-icon><ArrowLeft/></el-icon></button>
            <button class="wc-btn primary" @click="play"><el-icon><component :is="playing?VideoPause:VideoPlay"/></el-icon>{{playing?'暂停':'播放'}}</button>
            <button class="wc-tool" title="下一窗" aria-label="下一窗" :disabled="start+count>=selected.frames" @click="move(1)"><el-icon><ArrowRight/></el-icon></button>
            <select v-if="!monitor" v-model.number="interval" aria-label="播放间隔"><option :value="1000">1 秒/窗</option><option :value="400">0.4 秒/窗</option><option :value="150">0.15 秒/窗</option><option :value="1000/30">30 帧/秒</option></select>
            <label class="push">起始帧<input v-model.number="start" type="number" min="0" :max="maxStart" @focus="pause" @change="move(0)"></label>
            <label v-if="monitor">显示窗口 (ms)<input v-model.number="windowMs" type="number" min="20" max="2000" @focus="pause" @change="move(0)"></label>
            <label v-else>每窗帧数<input v-model.number="width" type="number" min="1" max="250000" @focus="pause" @change="move(0)"></label>
            <button class="wc-btn" :aria-expanded="expanded" @click="expanded=!expanded;if(expanded)useWindow()"><el-icon><Download/></el-icon>区间导出</button>
          </div>
          <div v-if="expanded" class="row clip">
            <button class="wc-btn" :disabled="!frame" @click="useWindow">取当前窗</button>
            <label>起始帧<input v-model.number="first" type="number" min="0"></label>
            <label>结束帧（不含）<input v-model.number="end" type="number" min="1"></label>
            <button class="wc-btn primary push" :disabled="saving" @click="save">{{saving?'正在导出…':'导出全通道 CSV'}}</button>
          </div>
        </div>
      </template>
      <footer v-if="notice" role="status">{{notice}}</footer>
    </main>
  </div>
</template>

<style scoped>
.review-layout{display:grid;grid-template-columns:clamp(216px,19vw,296px) minmax(0,1fr);min-height:0;flex:1;color:#abc2d7;font-size:13px;font-variant-numeric:tabular-nums}
.row,label{display:flex;align-items:center;gap:9px}
.row{flex-wrap:wrap}
.push{margin-left:auto}
h2{font-size:15px;color:#e1effc;margin:0}
.library,.player,.review-scope,.file-list,.empty{display:flex;flex-direction:column;min-height:0}
.library{padding:16px;background:#0e1c2b;border-right:1px solid var(--line);gap:14px}
.library .row{gap:4px}
.file-list{overflow:auto;gap:6px}
.file-row strong{max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.file-row,.mode-list button{background:transparent;color:#adbed1;border:1px solid transparent;border-radius:6px}
.file-row{padding:12px;text-align:left;display:grid;gap:6px;border-bottom-color:#213449}
.file-row strong{font-size:14px;color:#d6e6f4;letter-spacing:.03em}
.file-row small{font-size:12px}
.file-row:hover,.mode-list button:hover{background:#182f43}
button[aria-pressed=true]{border-color:#2c718b;background:#15354a;color:#85dcff}
.issue{color:#ffc186}
.player{overflow:auto;padding:16px 20px;gap:14px}
.summary h2{max-width:60%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.empty,.review-scope,.transport{border:1px solid var(--line);background:#101e2d;border-radius:10px}
.empty{flex:1;align-items:center;justify-content:center;gap:14px}
.empty strong{font-size:17px;color:#dfedfb}
.empty .el-icon{color:#62caef}
.review-scope{overflow:hidden;flex:1;min-height:230px}
.plot{flex:1;position:relative;min-height:0;display:flex;align-items:center;justify-content:center;container-type:size;background:#071824}
.plot.paired .wave-scope{width:min(100%,133.33333cqh);height:auto;aspect-ratio:4/3}
.plot span{position:absolute;right:10px;top:10px}
.options,.metadata{padding:10px 14px}
.metadata{font-size:12px}
.mode-list{display:flex;gap:2px;background:#091524;padding:3px;border-radius:7px}
.mode-list button{padding:5px 11px}
input,select{accent-color:#43c5ed;color-scheme:dark}
select,input[type=number]{padding:6px;border-radius:5px;color:#d4e9fa;background:#0a1726;border:1px solid #314559;font:inherit}
input[type=number]{width:98px}
.slider{flex:1;min-width:80px;cursor:pointer}
.transport{padding:12px 16px;display:grid;gap:12px}
.clock{font:13px Consolas,monospace}
.clip{padding-top:12px;border-top:1px solid var(--line)}
footer{overflow-wrap:anywhere}
@media(max-width:1180px){.player{padding:12px;gap:10px}.row{gap:6px}.transport{padding:10px}.mode-list button{padding:4px 7px}input[type=number]{width:78px}.player{font-size:12px}}
</style>
