<script setup lang="ts">
import { historyRoles as roles } from '../services/accounts'
import WaveScope from './WaveScope.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { getIncident, getPlot, listIncidents, type Incident, type IncidentDetail, type IncidentPlot } from '../services/incidents'

const props=defineProps<{token:string;liveState:string}>()
const emit=defineEmits<{close:[];viewed:[latest:Incident|undefined]}>()
const dialog=ref<HTMLDialogElement>()
const rows=ref<Incident[]>([]), selected=ref<IncidentDetail>(), plot=ref<IncidentPlot>()
const busy=ref(false), more=ref(false), error=ref(''), warning=ref('')
const tabs={annotated:'标注图', original:'原图', wave:'同步波形', rules:'判定依据', audit:'邻近操作'}
const tab=ref<keyof typeof tabs>('annotated')
const archived=ref(false)
const picture=computed(()=>tab.value==='annotated'||tab.value==='original')
const mode=ref<'split'|'xy'>('split'), zoom=ref(false), cursor=ref(0)
const sources={demo:'离线模拟',live_demo:'实时模拟',csv:'导入数据',file:'本地视频',usb:'USB 摄像头',rtsp:'RTSP',hantek:'HT6004BX'}

const outcomes={active:'持续中',interrupted:'已中断',recovered:'已恢复'}
const evidence={partial:'证据不完整',writing:'写入中',complete:''}
const local=(v:string)=>new Date(v).toLocaleString('zh-CN',{hour12:false})
const image=computed(()=>tab.value==='original'?selected.value?.images.original:selected.value?.images.annotated)
const wave=computed(()=>selected.value?.wave)
const range=computed(()=>{
  const w=wave.value
  if(!w)return {start:0,count:0}
  const start=zoom.value?Math.max(0,w.geometry[0]-w.first):0
  const end=zoom.value?Math.min(w.count,w.geometry[1]-w.first):w.count
  return {start,count:end-start}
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
    if(!older && item)await choose(item)
    else if(!item)selected.value=undefined
  } catch {
    if(current===request){rows.value=[];selected.value=undefined;error.value='读取失败，请检查连接和岗位权限'}
  } finally {if(current===request)busy.value=false}
}
async function choose(item:Incident){
  const current=++request
  selected.value=undefined
  plot.value=undefined
  error.value=''
  busy.value=true
  try {
    const data=await getIncident(props.token,item.id)
    if(current!==request)return
    selected.value=data
    Object.assign(item,{evidence:data.evidence,outcome:data.outcome})
    archived.value=false
    tab.value=data.display||data.images.annotated?'annotated':data.images.original?'original':'rules'
    mode.value='split'
    zoom.value=false
  } catch {if(current===request)error.value='无法读取该事件，请刷新列表'}
  finally {if(current===request)busy.value=false}
}
async function draw(reset=true){
  const event=selected.value
  if(!event?.wave)return
  const current=++request
  const {start,count}=range.value
  if(reset)cursor.value=Math.min(count-1,Math.max(0,event.wave.geometry[0]-event.wave.first-start))
  busy.value=true
  plot.value=undefined
  error.value=''
  try {
    const data=await getPlot(props.token,event.id,start,count,cursor.value,mode.value)
    if(current===request)plot.value=data
  } catch {if(current===request)error.value='波形不可用，请刷新后检查证据状态'}
  finally {if(current===request)busy.value=false}
}
function show(key:keyof typeof tabs){
  tab.value=key
  error.value=''
  if(key==='wave' && !plot.value)void draw()
}
onMounted(()=>{dialog.value?.showModal();void load()})
onBeforeUnmount(()=>{request++;dialog.value?.close()})
</script>

<template>
  <dialog ref="dialog" aria-label="异常记录" @cancel.prevent="emit('close')">
    <header>
      <h2>异常记录</h2>
      <span v-if="warning" class="warn">{{warning}}</span>
      <span class="live" :class="{danger:liveState==='NG'}">现场 · {{liveState}}</span>
      <button @click="load()" :disabled="busy">刷新</button>
      <button class="close" aria-label="关闭异常记录" @click="emit('close')">×</button>
    </header>
    <div class="body">
      <aside>
        <button v-for="row in rows" :key="row.id" :aria-pressed="selected?.id===row.id" @click="choose(row)">
          <strong>{{local(row.at)}}</strong>
          <span>{{sources[row.source]}} · {{outcomes[row.outcome]}}</span>
          <span v-if="evidence[row.evidence]" class="warn">{{evidence[row.evidence]}}</span>
        </button>
        <button v-if="more" :disabled="busy" @click="load(true)">更早记录</button>
      </aside>
      <main>
        <p v-if="error" role="alert" class="warn">{{error}}</p>
        <template v-if="selected">
          <div class="summary">
            <h3>{{selected.hits.join('、') || '波形异常'}}</h3>
            <span v-if="selected.continuity_unverified" class="warn">仅覆盖已采窗口 · 连续性未验证</span>
            <span>#{{selected.id}} · 帧 {{selected.frame}}</span>
            <span v-if="selected.duration!==null">确认后 {{selected.duration.toFixed(2)}} s</span>
            <span v-if="evidence[selected.evidence]" class="warn">{{evidence[selected.evidence]}}</span>
          </div>
          <nav aria-label="异常证据">
            <button v-for="(title,key) in tabs" :key="key" :aria-pressed="tab===key" @click="show(key)">{{title}}</button>
            <template v-if="picture && selected.display">
              <span v-if="selected.reconstructed && !(archived && image)">判定窗重绘</span>
              <label v-if="image" class="archive"><input type="checkbox" v-model="archived">存档图</label>
            </template>
          </nav>
          <template v-if="picture">
            <div v-if="selected.display && !(archived && image)" class="picture">
              <WaveScope :display="selected.display" :layout="tab==='annotated'?selected.layout:null"
                         :bad="selected.regions" :baseline-bad="selected.baseline_bad"/>
            </div>
            <img v-else-if="image" :src="'data:image/png;base64,'+image" :alt="tabs[tab]">
            <p v-else>{{selected.evidence==='writing'?'写入中':'图片缺失或损坏'}}</p>
          </template>
          <template v-else-if="tab==='wave'">
            <p v-if="!wave">{{!selected.signal?'视频来源无同步电压数据':selected.evidence==='writing'?'波形写入中':'波形缺失或损坏'}}</p>
            <template v-else>
              <div class="tools">
                <button :aria-pressed="mode==='split'" @click="mode='split';draw(false)">分轨</button>
                <button :aria-pressed="mode==='xy'" @click="mode='xy';draw(false)">XY 轨迹</button>
                <label><input type="checkbox" v-model="zoom" @change="draw()">仅判定窗</label>
                <span>{{Math.round(wave.rate).toLocaleString()}} Sa/s · {{range.count.toLocaleString()}} 点</span>
                <span v-if="mode==='split'" class="warn">━ 判定窗</span>
              </div>
              <WaveScope v-if="plot" :display="plot.display"/>
              <p v-else-if="busy">读取中…</p>
              <template v-if="mode==='split'">
                <input type="range" aria-label="样点游标" min="0" :max="range.count-1" v-model.number="cursor" @change="draw(false)">
                <div v-if="plot" class="tools">
                  <span>样点 {{plot.sample}} · {{plot.t.toFixed(6)}} s</span>
                  <strong>SCAN {{plot.scan.toPrecision(6)}}</strong><strong>BEAM {{plot.beam.toPrecision(6)}}</strong>
                </div>
              </template>
            </template>
          </template>
          <section v-else-if="tab==='rules'">
            <div v-if="selected.actor">启动账号 {{selected.actor.username}} · {{roles[selected.actor.role]}}</div>
            <div>监测时间 {{selected.time_s.toFixed(3)}} s · 配置 {{selected.version}} · 参考 {{selected.reference || '无'}}</div>
            <div v-if="selected.baseline_pixels!==null">区域 7 · {{selected.baseline_pixels}} px</div>
            <div v-if="selected.regions.length">命中区域 {{selected.regions.join('、')}}</div>
            <div v-if="selected.pairs.length">对称异常 {{selected.pairs.join('、')}}</div>
            <div v-for="(rule,key) in selected.rules" :key="key">
              {{rule.title}} · v{{rule.version}} · {{rule.mode==='observe'?'仅观察':'参与判定'}}
              <strong v-if="selected.reports[key]?.triggered" class="warn">命中</strong>
            </div>
          </section>
          <section v-else>
            <span>确认时间前后 60 秒 · 最多 20 条</span>
            <p v-if="!selected.operations.length">暂无邻近操作</p>
            <div v-for="op in selected.operations" :key="op.id">
              {{local(op.at)}}　{{op.username}} {{roles[op.role]}}　{{op.action}}　{{op.status<400?'成功':'未完成'}}
            </div>
          </section>
        </template>
        <p v-else-if="!error">{{busy?'读取中…':'暂无异常记录'}}</p>
      </main>
    </div>
  </dialog>
</template>
<style scoped>
dialog{margin:auto;padding:0;width:min(1180px,96vw);height:min(830px,93vh);border:1px solid #34536c;border-radius:12px;color:#dfedf9;background:#0b1928;font-size:13px;font-variant-numeric:tabular-nums;overflow:hidden;-webkit-app-region:no-drag}
dialog[open]{display:flex;flex-direction:column}
dialog::backdrop{background:#020a14b8}
header,.summary,nav,.tools{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header{padding:12px 18px;border-bottom:1px solid #274056}
h2,h3,p{margin:0;font-size:17px}
span,p{color:#a6bbcb}
.live{margin-left:auto}.danger{color:#ff8191}.warn{color:#ffc176}
button{color:#cce0ef;background:#122a40;border:1px solid #345570;border-radius:6px;padding:7px 11px;font-size:13px;cursor:pointer}
button:hover,button[aria-pressed=true]{background:#10394c;border-color:#25afd9;color:#70dfff}
button:disabled{opacity:.5;cursor:default}
.close{font-size:22px;line-height:18px}
.body{display:grid;grid-template-columns:212px minmax(0,1fr);min-height:0;flex:1}
aside,main,section{overflow:auto;min-height:0;padding:14px}
aside{border-right:1px solid #274056}
aside button{width:100%;display:grid;text-align:left;gap:6px;margin-bottom:9px}
main{display:flex;flex-direction:column;gap:14px}
main>p{margin:auto;font-size:14px}
nav{border-bottom:1px solid #274056;gap:18px}
nav button,nav button:hover,nav button[aria-pressed=true]{padding:6px 0 10px;border:0;background:none;border-radius:0}
nav button[aria-pressed=true]{box-shadow:inset 0 -2px #34bfee}
section{background:#102336;border-radius:8px;line-height:1.7}
section div{padding:10px;border-bottom:1px solid #243f55}
img,.picture,main>.wave-scope{object-fit:contain;width:100%;min-height:130px;flex:1;background:#050e16;border-radius:6px}
.archive{margin-left:auto;cursor:pointer}
.picture{container-type:size;display:grid;place-items:center;overflow:hidden}
.picture>.wave-scope{width:min(100cqw,133.33333cqh);height:auto;aspect-ratio:4/3}
input{accent-color:#31b7dd}
@media(max-width:980px),(max-height:670px){aside,main{padding:9px}main,.tools{gap:8px}.body{grid-template-columns:185px minmax(0,1fr)}header{padding:8px 12px}nav{gap:14px}}
</style>
