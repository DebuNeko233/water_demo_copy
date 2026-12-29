<script setup lang="ts">
import { historyRoles as roles } from '../services/accounts'
import WaveScope from './WaveScope.vue'
import IncidentPlayback from './IncidentPlayback.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getIncident, getPlot, listIncidents, type Incident, type IncidentDetail, type IncidentPlot } from '../services/incidents'
import { regionLabel } from '../utils/incident-replay'

const props=defineProps<{token:string;liveState:string;detailed:boolean}>()
const emit=defineEmits<{close:[];viewed:[latest:Incident|undefined]}>()
const dialog=ref<HTMLDialogElement>()
const rows=ref<Incident[]>([]), selected=ref<IncidentDetail>(), plot=ref<IncidentPlot>()
const busy=ref(false), more=ref(false), error=ref(''), warning=ref('')
const tabs={snapshot:'异常波形',wave:'同步波形',rules:'判定依据',audit:'邻近操作'}
const visibleTabs=computed(()=>(Object.keys(tabs) as (keyof typeof tabs)[])
  .filter(key=>key!=='rules'||selected.value?.can_view_rules))
const boxes=computed(()=>selected.value?regionLabel(selected.value.regions,selected.value.baseline_bad):'')
const tab=ref<keyof typeof tabs>('snapshot')
const annotated=ref(true)
const currentId=ref<number>()
const position=computed(()=>rows.value.findIndex(row=>row.id===currentId.value))
const day=(at:string)=>new Date(at).toLocaleDateString('sv-SE')
const clock=(at:string)=>new Date(at).toLocaleTimeString('zh-CN',{hourCycle:'h23'})
function step(offset:number){
  const row=rows.value[position.value+offset]
  if(!row)return
  void choose(row)
  dialog.value?.querySelector('[data-event="'+row.id+'"]')?.scrollIntoView({block:'nearest'})
}
const mode=ref<'split'|'xy'>('split'), zoom=ref(false), cursor=ref(0)
const sources={demo:'离线模拟',live_demo:'实时模拟',csv:'导入数据',file:'本地视频',usb:'USB 摄像头',rtsp:'RTSP',hantek:'HT6004BX'}

const outcomes={active:'持续中',interrupted:'已中断',recovered:'已恢复'}
const evidence={partial:'证据不完整',writing:'写入中',complete:''}
const local=(v:string)=>new Date(v).toLocaleString('zh-CN',{hour12:false})
const wave=computed(()=>selected.value?.wave)
const range=computed(()=>{
  const w=wave.value
  if(!w)return {start:0,count:0}
  const start=zoom.value?Math.max(0,w.geometry[0]-w.first):0
  const end=zoom.value?Math.min(w.count,w.geometry[1]-w.first):w.count
  return {start,count:Math.max(0,end-start)}
})
let request=0
async function load(older=false){
  if(busy.value)return
  busy.value=true
  error.value=''
  const current=++request
  try {
    const data=await listIncidents(props.token,older?rows.value.at(-1)?.id:undefined)
    if(current!==request)return
    rows.value=older?[...rows.value,...data.rows]:data.rows
    if(!older)emit('viewed',data.rows[0])
    more.value=data.more
    warning.value=data.failed?'归档写入异常':data.enabled?'':'新归档已关闭'
    const item=rows.value.find(r=>r.id===selected.value?.id)??rows.value[0]
    if(!older && item && props.detailed)await choose(item)
    else if(!item)selected.value=undefined
  } catch {
    if(current===request){error.value='读取失败，请检查连接和岗位权限'}
  } finally {if(current===request)busy.value=false}
}
let pending:ReturnType<typeof setTimeout>|undefined
async function choose(item:Incident,refresh=false){
  clearTimeout(pending)
  currentId.value=item.id
  const current=++request
  if(!refresh)selected.value=undefined
  plot.value=undefined
  error.value=''
  busy.value=true
  try {
    const data=await getIncident(props.token,item.id)
    if(current!==request)return
    selected.value=data
    Object.assign(item,{evidence:data.evidence,outcome:data.outcome,duration:data.duration})
    if(!refresh){
      tab.value=data.display||data.evidence==='writing'?'snapshot':data.wave?'wave':data.can_view_rules?'rules':'audit'
      mode.value='split'
      zoom.value=false
    }
    if(data.evidence==='writing')pending=setTimeout(function poll(){
      if(currentId.value!==item.id)return
      if(busy.value)pending=setTimeout(poll,1500)
      else void choose(item,true)
    },1500)
    if(tab.value==='wave'&&data.wave)await draw()
  } catch {if(current===request)error.value='无法读取该事件，请刷新列表'}
  finally {if(current===request)busy.value=false}
}
async function draw(reset=true){
  const event=selected.value
  if(!event?.wave)return
  const current=++request
  const {start,count}=range.value
  if(!count){
    plot.value=undefined
    busy.value=false
    return
  }
  if(reset)cursor.value=Math.min(count-1,Math.max(0,event.wave.geometry[0]-event.wave.first-start))
  busy.value=true
  if(reset||plot.value?.display.mode!==mode.value)plot.value=undefined
  error.value=''
  try {
    const data=await getPlot(props.token,event.id,start,count,cursor.value,mode.value)
    if(current===request)plot.value=data
  } catch {if(current===request&&tab.value==='wave')error.value='波形不可用，请刷新后检查证据状态'}
  finally {if(current===request)busy.value=false}
}
function show(key:keyof typeof tabs){
  tab.value=key
  error.value=''
  if(key==='wave' && !plot.value)void draw()
}
onMounted(()=>{dialog.value?.showModal();void load()})
onBeforeUnmount(()=>{request++;clearTimeout(pending);dialog.value?.close()})
</script>

<template>
  <dialog ref="dialog" aria-label="异常记录" :class="{compact:!detailed}" @cancel.prevent="emit('close')">
    <header>
      <svg class="pulse" viewBox="0 0 24 24" aria-hidden="true"><path d="M2 12h5l3-9 4 18 3-9h5"/></svg>
      <h2>异常记录</h2>
      <span v-if="warning" class="warn">{{warning}}</span>
      <span class="live" :class="{danger:liveState==='波形异常'}">现场 <b>{{liveState}}</b></span>
      <button class="icon" aria-label="刷新异常记录" title="刷新" :disabled="busy" @click="load()">
        <svg viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2 6M20 5v6h-6"/></svg>
      </button>
      <button class="icon" aria-label="关闭异常记录" title="关闭" @click="emit('close')">
        <svg viewBox="0 0 24 24"><path d="m6 6 12 12M6 18 18 6"/></svg>
      </button>
    </header>
    <div v-if="!detailed" class="brief-history">
      <p v-if="error" role="alert" class="warn">{{error}}</p>
      <p v-else-if="!rows.length">{{busy?'读取中…':'暂无异常记录'}}</p>
      <table v-if="rows.length">
        <thead><tr><th>发生时间</th><th>检测结果</th><th>持续时间</th><th>状态</th></tr></thead>
        <tbody><tr v-for="row in rows" :key="row.id">
          <td>{{day(row.at)}}　{{clock(row.at)}}</td><td>波形异常</td>
          <td>{{row.duration==null?'—':row.duration.toFixed(2)+' s'}}</td>
          <td :class="row.outcome">{{outcomes[row.outcome]}}</td>
        </tr></tbody>
      </table>
      <button v-if="more" class="older" :disabled="busy" @click="load(true)">加载更早记录</button>
    </div>
    <div v-else class="body">
      <aside aria-label="异常列表">
        <template v-for="(row,i) in rows" :key="row.id">
          <h4 v-if="i===0||day(rows[i-1].at)!==day(row.at)">{{day(row.at)}}</h4>
          <button class="record" :data-event="row.id" :aria-pressed="currentId===row.id" @click="choose(row)">
            <time>{{clock(row.at)}}</time>
            <span class="outcome" :class="row.outcome">{{outcomes[row.outcome]}}</span>
            <span>{{sources[row.source]}}</span>
            <span v-if="evidence[row.evidence]" class="warn">{{evidence[row.evidence]}}</span>
            <span v-else-if="row.duration!==null">{{row.duration.toFixed(2)}} s</span>
          </button>
        </template>
        <button v-if="more" class="older" :disabled="busy" @click="load(true)">加载更早记录</button>
      </aside>
      <main>
        <p v-if="error" role="alert" class="warn">{{error}}</p>
        <template v-if="selected">
          <div class="summary">
            <div class="info">
              <h3>{{selected.hits.join('、') || '波形异常'}}</h3>
              <div class="meta">
                <time>{{day(selected.at)}}　{{clock(selected.at)}}</time>
                <span>{{sources[selected.source]}}</span>
                <span>帧 {{selected.frame}}</span>
                <span v-if="boxes">{{boxes}}</span>
                <span v-if="selected.duration!==null">持续 {{selected.duration.toFixed(2)}} s</span>
                <span v-if="evidence[selected.evidence]" class="warn">{{evidence[selected.evidence]}}</span>
              </div>
            </div>
            <div class="pager">
              <span>#{{selected.id}}</span>
              <button class="icon" aria-label="上一条" title="上一条" :disabled="position<=0" @click="step(-1)"><svg viewBox="0 0 24 24"><path d="m6 15 6-6 6 6"/></svg></button>
              <button class="icon" aria-label="下一条" title="下一条" :disabled="position<0||position>=rows.length-1" @click="step(1)"><svg viewBox="0 0 24 24"><path d="m6 9 6 6 6-6"/></svg></button>
            </div>
          </div>
          <nav aria-label="异常证据">
            <button v-for="key in visibleTabs" :key="key" :aria-pressed="tab===key" @click="show(key)">{{tabs[key]}}</button>
            <label v-if="tab==='snapshot'&&selected.display&&selected.layout">
              <input v-model="annotated" type="checkbox" role="switch">显示标注
            </label>
          </nav>
          <template v-if="tab==='snapshot'">
            <IncidentPlayback v-if="selected.display&&selected.replay" :key="selected.id" :incident="selected" :token="token" :annotated="annotated"/>
            <div v-else-if="selected.display" class="picture">
              <WaveScope detailed recorded :display="selected.display" :layout="annotated?selected.layout:null"
                         :bad="selected.regions" :baseline-bad="selected.baseline_bad"/>
              <small v-if="selected.reconstructed">判定窗重绘</small>
            </div>
            <p v-else>{{selected.evidence==='writing'?'写入中…':'波形缺失或损坏'}}</p>
          </template>
          <template v-else-if="tab==='wave'">
            <p v-if="!wave">{{!selected.signal?'没有同步采样':selected.evidence==='writing'?'波形写入中…':'波形缺失或损坏'}}</p>
            <template v-else>
              <div class="tools">
                <div class="segment">
                  <button :aria-pressed="mode==='split'" @click="mode='split';draw(false)">分轨</button>
                  <button :aria-pressed="mode==='xy'" @click="mode='xy';draw(false)">XY 轨迹</button>
                </div>
                <label><input type="checkbox" v-model="zoom" @change="draw()">仅判定窗</label>
                <span>{{Math.round(wave.rate).toLocaleString()}} Sa/s · {{range.count.toLocaleString()}} 点</span>
              </div>
              <p v-if="!range.count">未保存该判定窗</p>
              <WaveScope v-else-if="plot" :display="plot.display"/>
              <p v-else-if="busy">读取中…</p>
              <template v-if="mode==='split'&&range.count">
                <input type="range" aria-label="样点游标" min="0" :max="range.count-1" v-model.number="cursor" @change="draw(false)">
                <div v-if="plot" class="readout">
                  <span>样点 {{plot.sample}} · {{plot.t.toFixed(6)}} s</span>
                  <strong>SCAN　{{plot.scan.toPrecision(6)}}</strong>
                  <strong>BEAM　{{plot.beam.toPrecision(6)}}</strong>
                </div>
              </template>
            </template>
          </template>
          <section v-else-if="tab==='rules'&&selected.can_view_rules">
            <dl>
              <template v-if="selected.actor"><dt>启动账号</dt><dd>{{selected.actor.username}} · {{roles[selected.actor.role]}}</dd></template>
              <dt>监测时间</dt><dd>{{selected.time_s.toFixed(3)}} s</dd>
              <dt>配置</dt><dd>{{selected.version}}</dd>
              <dt>参考</dt><dd>{{selected.reference||'无'}}</dd>
              <template v-if="!selected.rules.raw_check&&selected.baseline_pixels!==null"><dt>基线越界像素</dt><dd>{{selected.baseline_pixels}}</dd></template>
            </dl>
            <table>
              <thead><tr><th>检测项</th><th>版本</th><th>模式</th><th>命中</th></tr></thead>
              <tbody><tr v-for="(rule,key) in selected.rules" :key="key">
                <td>{{rule.title}}</td><td>{{rule.version}}</td><td>{{rule.mode==='observe'?'仅观察':'参与判定'}}</td>
                <td><b v-if="selected.reports[key]?.triggered" class="warn">命中</b><span v-else>—</span></td>
              </tr></tbody>
            </table>
          </section>
          <section v-else>
            <p v-if="!selected.operations.length">暂无邻近操作</p>
            <table v-else>
              <thead><tr><th>时间 · 前后 60 秒</th><th>账号</th><th>操作</th><th>结果</th></tr></thead>
              <tbody><tr v-for="op in selected.operations" :key="op.id">
                <td>{{local(op.at)}}</td><td>{{op.username}} · {{roles[op.role]}}</td><td>{{op.action}}</td>
                <td :class="{warn:op.status>=400}">{{op.status<400?'成功':'未完成'}}</td>
              </tr></tbody>
            </table>
          </section>
        </template>
        <p v-else-if="!error">{{busy?'读取中…':'暂无异常记录'}}</p>
      </main>
    </div>
  </dialog>
</template>
<style scoped>
dialog{--line:#253e53;--hint:#9cb4c8;--accent:#5fd5ff;margin:auto;padding:0;width:min(1280px,96vw);height:min(875px,93vh);max-width:96vw;max-height:93vh;border:1px solid #35556f;border-radius:14px;color:#e9f4ff;background:#0e1e2f;box-shadow:0 24px 88px #0009;font:14px/1.45 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums;overflow:hidden;-webkit-app-region:no-drag}
dialog.compact{width:min(740px,94vw);height:min(580px,80vh)}
.brief-history{overflow:auto;padding:12px 18px 20px}
.brief-history td,.brief-history th{white-space:nowrap;text-align:left;padding:12px 10px}
.brief-history p{text-align:center;padding:28px}
dialog[open]{display:flex;flex-direction:column}
dialog::backdrop{background:#010913b8;backdrop-filter:blur(3px)}
header,.summary,nav,.tools,.readout,.pager,.meta,.segment,label,.live,.outcome{display:flex;align-items:center}
header{padding:13px 20px;gap:9px;background:#112437;border-bottom:1px solid var(--line)}
h2,h3,h4,p,dl,dd{margin:0}
h2{font-size:18px}
svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round}
.pulse{width:24px;height:24px;color:var(--accent)}
.live{margin-left:auto;gap:8px;font-size:13px;padding-right:15px;border-right:1px solid #345069;margin-right:5px}
.live b{color:#dbeeff}
span,p,dt{color:var(--hint)}
.warn{color:#ffc477}.danger b,.active{color:#ff8992}.recovered{color:#5addba}
button{color:#b6ccdf;background:none;border:0;font:inherit;cursor:pointer}
button:enabled:hover{color:white;background:#1c374d}
button:disabled{opacity:.36;cursor:default}
button.icon{display:grid;place-items:center;width:32px;height:32px;border-radius:6px;padding:0}
.body{display:grid;grid-template-columns:clamp(220px,21vw,272px) minmax(0,1fr);min-height:0;flex:1}
aside,main,section{overflow:auto;min-height:0;scrollbar-width:thin;scrollbar-color:#37536c transparent}
aside{border-right:1px solid var(--line);background:#0a1827;padding:0 12px 12px;scroll-padding-top:42px}
h4{position:sticky;top:0;background:#0a1827;padding:15px 10px 8px;color:var(--hint);font-size:13px;font-weight:500;letter-spacing:.4px}
.record{width:100%;padding:12px 13px;text-align:left;display:grid;grid-template-columns:1fr auto;align-items:center;gap:5px 8px;border-radius:7px;margin-bottom:3px;border:1px solid transparent}
.record time{font-size:16px;font-weight:600;letter-spacing:.4px;color:#e4f0fd}
.record span{font-size:12px}
.record span:last-child{text-align:right}
.record[aria-pressed=true]{background:#12354d;border-color:#276687;box-shadow:inset 3px 0 var(--accent)}
.record[aria-pressed=true] time{color:var(--accent)}
.outcome{gap:6px;justify-content:flex-end}
.outcome:before{content:"";background:currentColor;border-radius:50%;width:6px;height:6px}
.older{width:100%;padding:10px;border:1px solid var(--line);border-radius:6px}
main{display:flex;flex-direction:column;padding:20px 24px;gap:14px}
main>p,section p{margin:auto;text-align:center}
.info{flex:1;min-width:0}
h3{font-size:20px;overflow-wrap:anywhere}
.meta{gap:4px 16px;flex-wrap:wrap;margin-top:5px;color:var(--hint);font-size:13px}
.pager{gap:4px}
.pager span{margin-right:9px}
.pager button{border:1px solid #31506a}
nav{gap:22px;border-bottom:1px solid var(--line);flex-wrap:wrap}
nav button{border-radius:0;padding:6px 0 12px}
nav button:enabled:hover{background:none;color:#d7efff}
nav button[aria-pressed=true]{box-shadow:inset 0 -2px var(--accent);color:var(--accent);font-weight:600}
label{gap:7px;color:#c2d7e9;font-size:13px;cursor:pointer}
nav label{margin-left:auto;padding-bottom:6px}
input{accent-color:#34c5fb;cursor:pointer}
input[type=checkbox]{margin:0;width:15px;height:15px}
input[type=range]{width:100%;margin:0}
.picture,main>.wave-scope{width:100%;min-height:155px;flex:1;border:1px solid var(--line);background:#071824;border-radius:9px;overflow:hidden}
.picture{position:relative;container-type:size;display:grid;place-items:center}
.picture>.wave-scope{width:100cqw;height:100cqh}
.picture small{position:absolute;bottom:10px;right:12px;color:var(--hint)}
.tools,.readout{flex-wrap:wrap;gap:8px 16px;font-size:13px}
.tools span{margin-left:auto}
.segment{padding:3px;background:#081725;border:1px solid var(--line);border-radius:7px}
.segment button{padding:5px 14px;border-radius:4px}
.segment button[aria-pressed=true]{background:#1d4e6a;color:#a6e6ff}
.readout{justify-content:space-between}
.readout strong{color:#57dbaf;font-weight:500}.readout strong:last-child{color:#70bcff}
section{flex:1}
dl{display:grid;grid-template-columns:auto 1fr auto 1fr;gap:10px 15px;background:#12283b;border-radius:8px;padding:16px;margin-bottom:16px}
dd{overflow-wrap:anywhere}
table{width:100%;border-collapse:collapse;text-align:left}
th,td{padding:12px;border-bottom:1px solid var(--line)}
th{font-weight:500;color:var(--hint);background:#12273b}
@media(max-width:990px),(max-height:670px){
  header{padding:8px 12px}
  aside{padding:0 7px 8px}
  main{padding:12px;gap:9px}
  .meta,nav,.tools{gap:8px 12px}
  .body{grid-template-columns:190px minmax(0,1fr)}
  .record{padding:9px}
  h3{font-size:17px}
  th,td{padding:8px}
}
</style>
