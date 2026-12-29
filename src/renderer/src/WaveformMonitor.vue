<script setup lang="ts">
import { MONITOR_TITLE } from '../../shared/monitor-title'
import { detailedMode, changeDisplayMode } from './services/display-mode'
import DisplayModeSwitch from './components/DisplayModeSwitch.vue'
import { alarmRegions, regionFeatures, monitorScores, scoreLabels, rawHitLabel, isSideCheck, sideLabel } from './utils/region-features'
import { pendingVerdict, verdictLabel, WAITING_VERDICT } from './utils/verdict-label'
import WaveAlarmDialog from './components/WaveAlarmDialog.vue'
import WaveScope from './components/WaveScope.vue'
import WaveViewPad from './components/WaveViewPad.vue'
import SignalDiagnostics from './components/SignalDiagnostics.vue'
import { shallowRef, watch } from 'vue'
import type { XYDisplay } from './services/scope-data'
import MonitorSettings from './components/settings/MonitorSettings.vue'
import SourceSettings from './components/settings/SourceSettings.vue'
import DetectionSettings from './components/settings/DetectionSettings.vue'
import { recordings } from './services/recordings'
import RecordingTools from './components/RecordingTools.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { REGION_COLORS as colors } from './utils/waveform-colors.mjs'
import IncidentHistory from './components/IncidentHistory.vue'
import { useIncidentNotice } from './composables/useIncidentNotice'
import OperationHistory from './components/OperationHistory.vue'
import { roles, signIn, type Session } from './services/accounts'
import { alignWaveform, loadAlgorithms, type Algorithm } from './services/waveform-video'
import LoginDialog from './components/LoginDialog.vue'
import ConfirmLogoutDialog from './components/ConfirmLogoutDialog.vue'
import WaveformCalibrationOverlay from './components/WaveformCalibrationOverlay.vue'
import { rawScenarios, type RawScenario } from './services/raw-signal'
import { useWaveformVideoStream } from './composables/useWaveformVideoStream'
import { activeLayout, reprojectCalibration, defaultLayout, validateLayout, withBaseline, rectangles, type WaveLayout } from './utils/waveform-layout.mjs'
import { loadWaveProfile, loadWaveDefaults, saveWaveProfile, exportWaveArchive, importWaveArchive, type WaveProfile, type WaveSettings, type WaveDefaults } from './services/waveform-video'
import { loadUserStatus, logoutAdministrator } from './services/user-management'
import { publicVideoSource, adminVideoSource, adminSourceProfiles, type SourceProfiles, saveVideoSource, inspectRecording, type RecordingInfo, waveformSnapshot, DEFAULT_VIDEO_SOURCE, type VideoSourceSettings, type VideoSourceStatus, type AutoCalibration } from './services/video-source'
import brandIconUrl from './assets/brand-icon.ico?url'

const token=ref('')
const incidentsOpen=ref(false)
const user=ref<Session>()
const operationsOpen=ref(false)
const algorithms=ref<Algorithm[]>([])
const isAdmin=computed(()=>user.value?.role==='developer')
function setMode(value:boolean){
  if (token.value && isAdmin.value) changeDisplayMode(user.value,value)
}
const canDetect=computed(()=>!!token.value && !!user.value)
const canReview=computed(()=>user.value?.role==='supervisor'||isAdmin.value)
const {unread,markViewed}=useIncidentNotice(()=>canReview.value?user.value:undefined,incidentsOpen)
const monitorScope=ref<InstanceType<typeof WaveScope>>()
const d=useWaveformVideoStream(()=>isAdmin.value?token.value:undefined,()=>!!token.value,
  ()=>monitorScope.value?.viewState())
const scenarios=ref<RawScenario[]>([])
const csvFile=ref<File|null>(null)
const recordingInfo=ref<RecordingInfo|null>(null)
const previewError=ref('')
const requestedPart=ref<string>()
let beforeRecording:Partial<VideoSourceSettings>|null=null
const selectedRecording=computed(()=>/\.(zwraw|zst|zstd|tzst)$|^metadata\.json$/i.test(csvFile.value?.name??''))
const mappingChanged=computed(()=>{
  const mapping=recordingInfo.value?.mapping
  const draft=sourceDraft.value
  return !mapping||mapping.scan_channel!==draft.scan_channel||mapping.beam_channel!==draft.beam_channel
    ||mapping.ttlb_channel!==draft.ttlb_channel
})
const {alarm,pendingAlarms,status,result,acquisition,error,records,frameGeometry,renderedFrame,currentTime,duration,isLive,isPlaying,hasSession,isDetecting}=d
const profile=ref<WaveProfile|null>(null)
const draft=ref<WaveProfile|null>(null)
const defaults=ref<WaveDefaults|null>(null)
const usingDefaults=ref(false)
const source=ref<VideoSourceStatus>({kind:'csv'})
const sourceDraft=ref<VideoSourceSettings>({...DEFAULT_VIDEO_SOURCE})
const sourceProfiles=shallowRef<SourceProfiles>()
const configured=ref<boolean|null>(null)
const loginBusy=ref(false), loginError=ref('')
const loginOpen=ref(false)
const logoutConfirmOpen=ref(false)
const busy=ref(false), message=ref('')
const modal=ref<'calibration'|'settings'|null>(null)
const snapshot=shallowRef<XYDisplay>()
let originalBounds: XYDisplay['bounds'] | undefined, draftBounds: XYDisplay['bounds'] | undefined
const snapshotTime=ref(0), snapshotDuration=ref(0)
const layout=ref<WaveLayout|null>(null)
const suggestion=ref<AutoCalibration|null>(null)
const centerAnchor=ref<number|null>(null)
const widthAnchor=ref<[number,number,number]|null>(null)
const rawTracking=computed(()=>profile.value?.settings.raw_check.mode==='decide')
const autoOnStart=computed(()=>rawTracking.value&&profile.value?.settings.track_points!==false)
function canOpenWaveform(detect:boolean){
  return !!profile.value?.layout || (detect ? autoOnStart.value : source.value.kind==='csv')
}
const displayLayout=computed(()=>activeLayout(profile.value?.layout,frameGeometry.value))
const scores=computed(()=>monitorScores(result.value,profile.value?.settings))
const regionColors=[...colors,'#ebd291']
const regions=computed(()=>regionFeatures(result.value,profile.value?.settings))
const highlighted=computed(()=>detailedMode.value ? alarmRegions(result.value) : [])
// 两套序列同时缓存，切换显示时不需要重新取帧或清空趋势。
const history=shallowRef<{time:number;values:(number|null)[];levels:(number|null)[]}[]>([])
watch(result,(r,prev)=>{
  if(!r){history.value=[];return}
  const t=r.time_s
  const same=prev && prev.session_id===r.session_id && t>=prev.time_s && t-prev.time_s<1
  const points=same?history.value.filter(p=>p.time>=t-5 && p.time<t):[]
  history.value=[...points,{time:t,values:scores.value,levels:regions.value.map(f=>f.level)}].slice(-300)
})
const followTop=ref(false)
const heightAnchor=ref<[number,number]|null>(null)
const chartMode=ref<'body'|'baseline'>('body')
const aligning=ref(false)
async function alignCurrent(){
  const session=d.currentSession()
  if(!session || aligning.value || !renderedFrame.value)return
  aligning.value=true
  try {
    const aligned=await alignWaveform(session)
    if(session!==d.currentSession())return
    frameGeometry.value={active_layout:aligned.active_layout}
    message.value='已按基线中心对框'
  } catch {
    if(session===d.currentSession())message.value='对框失败，请检查当前波形和基线是否完整'
  } finally {aligning.value=false}
}
// display 是增量包。切换工作区时直接移动同一个画布，保留已经累积的样点和跟踪框。
const collectorStage=shallowRef<HTMLElement|null>(null)
const settingsStage=shallowRef<HTMLElement|null>(null)
function fitMonitor(){
  message.value=monitorScope.value?.fitView()?'':'当前没有可适应的完整波形'
}
function panMonitor(dx:number,dy:number){
  monitorScope.value?.adjustView({dx,dy})
}
const scopeStage=computed(()=>settingsStage.value ?? collectorStage.value)
const workspace=ref<HTMLElement|null>(null)
const defaultVideoRatio=1.8/2.8
const videoRatio=ref(defaultVideoRatio)
const workspaceWidth=ref(0)
const resizingPanels=ref(false)
const splitterWidth=14
let workspaceObserver:ResizeObserver|undefined
let panelDrag:{pointer:number;startX:number;ratio:number}|null=null
// 比例限制外，再按实际窗口宽度保证两侧面板的最小可读宽度。
const panelBounds=computed(()=>{
  const width=Math.max(1,workspaceWidth.value-splitterWidth)
  return {min:Math.max(.35,Math.min(.5,360/width)),max:Math.min(.75,Math.max(.5,1-300/width))}
})
const clampVideoRatio=(value:number)=>Math.max(panelBounds.value.min,Math.min(panelBounds.value.max,value))
const actualVideoRatio=computed(()=>clampVideoRatio(videoRatio.value))
const panelColumns=computed(()=>`${actualVideoRatio.value}fr ${splitterWidth}px ${1-actualVideoRatio.value}fr`)
function beginPanelResize(e:PointerEvent){
  if(e.button!==0)return
  const handle=e.currentTarget as HTMLElement
  handle.focus()
  handle.setPointerCapture(e.pointerId)
  panelDrag={pointer:e.pointerId,startX:e.clientX,ratio:actualVideoRatio.value}
  resizingPanels.value=true
}
function movePanelResize(e:PointerEvent){
  if(!panelDrag||panelDrag.pointer!==e.pointerId)return
  videoRatio.value=clampVideoRatio(panelDrag.ratio+(e.clientX-panelDrag.startX)/Math.max(1,workspaceWidth.value-splitterWidth))
}
function endPanelResize(e:PointerEvent){
  if(panelDrag?.pointer!==e.pointerId)return
  panelDrag=null
  resizingPanels.value=false
}
function keyPanelResize(e:KeyboardEvent){
  const values:Record<string,number>={ArrowLeft:actualVideoRatio.value-.02,ArrowRight:actualVideoRatio.value+.02,Home:panelBounds.value.min,End:panelBounds.value.max}
  if(!(e.key in values))return
  e.preventDefault()
  videoRatio.value=clampVideoRatio(values[e.key])
}
const seekDraft=ref<number|null>(null)
const resumeSeek=ref(false)
let resumeModal=false
let snapshotVersion=0
let offSession: (()=>void)|undefined
let off: (()=>void)|undefined
const isWaveLive=computed(()=>['live_demo','hantek'].includes(source.value.kind))
const sourceLabel=computed(()=>({live_demo:'实时模拟',hantek:'HT6004BX',demo:'模拟数据',csv:'SCAN/BEAM 数据'}[source.value.kind]))
const sourceIsLive=computed(()=>isWaveLive.value)
const openSourceLabel=computed(()=>isWaveLive.value?'连接采集源':'打开数据')
const frozen=computed(()=>!!token.value&&isWaveLive.value&&hasSession.value&&!isPlaying.value&&isDetecting.value)
const offline=computed(()=>!error.value && (acquisition.value?.offline ?? (result.value?.reason==='ACQUISITION_OFFLINE')))
const retryWithDetection=computed(()=>isDetecting.value||d.retryDetection.value)
const canReopen=computed(()=>canDetect.value&&(isAdmin.value||retryWithDetection.value))
const filePreview=computed(()=>source.value.kind==='csv' && !!renderedFrame.value && !isDetecting.value)
const state=computed(()=>{
  if(!token.value)return '--'
  if(status.value==='error')return isWaveLive.value?'采集失败':'读取失败'
  if(offline.value)return '重连中'
  if(status.value==='connecting')return '连接中'
  if(frozen.value)return '已冻结'
  if(status.value==='retrying')return '重试中'
  if(filePreview.value || (isDetecting.value && !result.value))return WAITING_VERDICT
  return verdictLabel(result.value,d.lastConfirmed.value)
})
const abnormalTime=computed(()=>{
  const r=result.value
  if(offline.value)return '—'
  if(r && pendingVerdict(r) && d.lastConfirmed.value){
    const {duration}=d.lastConfirmed.value
    return duration==null?'—':fmt(duration,2)
  }
  return r?.raw_check?.inferred_blocks?'—':fmt(r?.abnormal_run_s,2)
})
const rawLabel=computed(()=>{
  const c=result.value?.raw_check
  if(!c)return ''
  if(c.phase==='changeover')return '换片等待 '+c.baseline_s
  if(c.phase==='timeout')return 'NG · 换片等待超时'
  if(c.phase==='standby')return '仅有基线，等待波形'
  if(c.status==='WARMUP')return ''
  if(isSideCheck(c))return sideLabel(c)
  if(c.status==='UNKNOWN'){
    if(c.phase==='invalid_scan')return '扫描幅度不足'
    const labels:Record<string,string>={missing_index:'缺少触发索引',algorithm_error:'计算失败',clipping:'疑似削波',
      gate:'无有效门控样点',trigger_gap:'触发缺口',scan:'扫描幅度不足',capacity:'采样窗过大',
      no_rules:'未启用判定项',few_contours:'有效轮廓不足',few_points:'有效样点不足',
      coverage:'轮廓覆盖不足',flat:'仅有基线',nonfinite:'采样值无效'}
    return labels[c.quality]??'采样无效'
  }
  return c.status
})
const reason=computed(()=>{
  const r=result.value
  if(offline.value||error.value||status.value==='connecting')return ''
  if(frozen.value)return '画面已冻结，后台检测继续'
  if(status.value==='retrying')return '正在恢复实时画面'
  if(filePreview.value)return canOpenWaveform(true)?'':'请先完成区域标定'
  if(!r) return !isDetecting.value && (profile.value?.layout||autoOnStart.value)?WAITING_VERDICT:''
  if(pendingVerdict(r))return ''
  const parts=[]
  if(r.reason==='ACQUISITION_WAITING') return '等待新的采集块'
  if(r.reason==='ACQUISITION_GAP') return '采样中断，已重置连续计时'
  if(!detailedMode.value && r.status==='NG')return ''
  if(r.raw_check?.mode==='decide'){
    const c=r.raw_check
    if(isSideCheck(c))return rawLabel.value
    const label=rawHitLabel(c)
    if(c.phase==='measuring')return label || '原始波形判定'
    return rawLabel.value
  }
  if(r.reason==='NO_DECISION_RULE') parts.push('未启用参与判定的算法')
  if(r.reason==='ALGORITHM_ERROR') parts.push('检测算法执行失败，结果不可用')
  if(r.reason==='INPUT_UNAVAILABLE') parts.push('判定所需输入缺失')
  if(r.reason==='INVALID_TRACE') parts.push('未识别到完整波形')
  if(!detailedMode.value)return parts.join(' · ')
  if(r.baseline_bad) parts.push('基线越过基线框警戒线')
  if(r.reason==='HEIGHT_UNAVAILABLE') parts.push('无法稳定定位顶部或基线，请检查波形和显示量程')
  if(r.reason==='REFERENCE_REQUIRED') parts.push(r.continuity_unverified
    ?'七区缺少参考，可在检测参数中选择原始波形主判定'
    :r.role_detection?'未建立正常轮廓参考':'未标定正常熵值范围')
  if(r.invalid_regions.length) parts.push('无有效波形：'+r.invalid_regions.map(n=>`区域${n}`).join('、'))
  for(const key of r.triggered_algorithms??[]){
    if(!r.algorithms?.[key]?.hits.length) parts.push((algorithms.value.find(a=>a.key===key)?.title??key)+'异常')
  }
  const entropyBad=r.bad_regions.filter(n=>n!==7)
  if(r.role_detection){
    if(entropyBad.some(n=>n===1||n===2))parts.push('向两侧扩展：'+entropyBad.filter(n=>n<=2).map(n=>`区域${n}`).join('、'))
    if(entropyBad.some(n=>n===3||n===4))parts.push('侧边轮廓异常：'+entropyBad.filter(n=>n===3||n===4).map(n=>`区域${n}`).join('、'))
    if(entropyBad.some(n=>n===5||n===6))parts.push('顶端异常：'+entropyBad.filter(n=>n===5||n===6).map(n=>`区域${n}`).join('、'))
  }else if(entropyBad.length) parts.push('熵异常：'+entropyBad.map(n=>`区域${n}`).join('、'))
  if(r.bad_pairs.length) parts.push('对称异常：'+r.bad_pairs.map(pairLabel).join('、'))
  return parts.join('；') || (r.status==='NG'?'等待恢复':'')
})
// 现场结论保留异常与停用项，普通观察结果可在诊断明细中查看。
const auxiliary = computed(()=>{
  const r=result.value
  if(!r?.algorithms)return []
  return algorithms.value.flatMap(a=>{
    if(a.requires.includes('signal')&&!r.signal)return []
    const item=r.algorithms?.[a.key]
    if(!item || item.mode==='off')return [{key:a.key,title:a.title,status:'已停用'}]
    if(item.reason==='ALGORITHM_ERROR')return [{key:a.key,title:a.title,status:'执行失败'}]
    if(item.mode!=='observe')return []
    // 交叉已有独立摘要，避免重复显示同一条观察结果。
    if(a.key==='multi_trace' && r.signal){
      const trace=r.signal.trace_state
      if(trace==='candidate' || (!item.triggered && ['insufficient','no_evidence'].includes(trace)))return []
    }
    return [{key:a.key,title:a.title,status:item.triggered?'观察命中':'仅观察'}]
  })
})
const alerts=computed(()=>auxiliary.value.filter(row=>row.status==='已停用'||row.status==='执行失败'))
const showTrace=computed(()=>{
  const modes=profile.value?.settings.raw_check.check_modes
  const groups=result.value?.signal?.trace_groups
  if(!modes || !result.value?.raw_check)return true
  if(!groups)return modes.dual!=='off'||modes.multiple!=='off'
  return modes[groups>2?'multiple':'dual']!=='off'
})
const observationHits=computed(()=>{
  const raw=result.value?.raw_check
  const hits=Object.entries(raw?.checks??{}).flatMap(([key,c])=>
    c.hit && (c.mode==='observe'||raw?.mode==='observe') ? [{key:'raw_'+key,title:c.title}] : [])
  return [...auxiliary.value.filter(row=>row.status==='观察命中'),...hits]
})
const observing=computed(()=>auxiliary.value.filter(row=>row.status==='仅观察'))
const sourceNotice=computed(()=>{
  if(source.value.kind==='live_demo'||source.value.kind==='demo')return '非实测'
  if(source.value.kind==='csv')return ''
  if(source.value.notice===reason.value)return ''
  return source.value.notice
})
const pairLabel=(pair:string)=>'区域'+pair.replace(/[–-]/g,'–区域')
const timeLabel=(v:number)=>v.toFixed(1)
const fmt=(v:number|null|undefined,digits=3)=>v==null?'--':v.toFixed(digits)
const percent=(v:number|null|undefined)=>v==null?'--':(100*v).toFixed(1)
const copy=<T,>(v:T):T=>JSON.parse(JSON.stringify(v)) as T
const progress=computed(()=>100*(seekDraft.value??currentTime.value)/Math.max(.01,duration.value))
// 图例与曲线共用同一组标签/颜色，切换指标时同步更新。
const chartMax=computed(()=>{
  if (!detailedMode.value) return 100
  let max=1
  for (const p of history.value) for (const v of p.levels) if (v!=null) max=Math.max(max,v)
  return Math.ceil(max*2)/2
})
const chartSeries=computed(()=>detailedMode.value
  ? regionColors.map((color,index)=>({index,label:'区域'+(index+1),color}))
  : (chartMode.value==='body'?[0,2,3]:[1]).map(index=>({
  index, label:scoreLabels[index].split(' · ').pop(), color:colors[index]
})))
const chartPaths=computed(()=>{
  const end=result.value?.time_s??0
  return chartSeries.value.map(({index})=>{
    let path='',last=false
    for(const p of history.value){
      const value=(detailedMode.value?p.levels:p.values)[index]
      if(value==null){last=false;continue}
      const x=470*Math.max(0,Math.min(1,(p.time-end+5)/5))
      const y=78*(1-Math.max(0,value)/chartMax.value)
      path+=(last?'L':'M')+x.toFixed(1)+' '+y.toFixed(1)+' '
      last=true
    }
    return path
  })
})
async function refresh(){
  const identity=token.value
  if(!identity)return
  try{
    const [p,s,items]=await Promise.all([loadWaveProfile(),publicVideoSource(),loadAlgorithms()])
    if(identity!==token.value)return
    algorithms.value=items
    profile.value=p;source.value=s;message.value=''
  }catch{message.value='Python 后端尚未就绪，请重试连接'}
}
let boot=0
async function bootstrap(){
  const epoch=++boot
  if(token.value)return
  loginError.value=''
  try{
    const status=await loadUserStatus()
    if(epoch!==boot)return
    const session=await window.desktop.backend.developmentLogin()
    if(epoch!==boot)return
    if(session)await enter(session)
    else configured.value=status.admin_configured
  }catch{if(epoch===boot){configured.value=null;loginError.value='无法连接登录服务'}}
}
async function reconnect(){
  try{await window.desktop.backend.retry();if(token.value)await refresh();else await bootstrap()}
  catch{loginError.value=message.value='重连失败，请查看启动日志'}
}
async function confirmLogout(){
  if(!logoutConfirmOpen.value||!token.value)return
  logoutConfirmOpen.value=false
  loginBusy.value=true
  d.pause()
  try{
    await logoutAdministrator(token.value)
    clearIdentity()
  }catch{message.value='退出失败，请检查连接并重试';if(token.value)d.play()}
  finally{loginBusy.value=false}
}
function clearIdentity(){
  ++boot
  d.suspendDisplay()
  profile.value=null;algorithms.value=[];message.value=''
  source.value={kind:'csv'}
  seekDraft.value=null;chartMode.value='body'
  user.value=undefined;token.value='';operationsOpen.value=false;incidentsOpen.value=false
  logoutConfirmOpen.value=false
  sourceDraft.value={...DEFAULT_VIDEO_SOURCE};sourceProfiles.value=undefined;csvFile.value=null
  closeModal(false)
  loginError.value=''
}
function accountAction(){
  if(user.value)logoutConfirmOpen.value=true
  else{
    if(configured.value!==null)loginError.value=''
    loginOpen.value=true
  }
}
async function enter(session:Session){
  loginOpen.value=false
  user.value=session;token.value=session.admin_token;configured.value=true
  await refresh()
  if(hasSession.value && token.value && isDetecting.value)d.play()
}
async function authorize(name:string,password:string){
  if(configured.value===null || loginBusy.value)return
  loginBusy.value=true;loginError.value=''
  const epoch=++boot
  try{
    const session=await signIn(name,password,!configured.value)
    if(epoch===boot)await enter(session)
  }catch(e){
    loginError.value=String(e).includes('LOGIN_LOCKED')?'尝试次数过多，请 30 秒后重试':'登录失败，请检查用户名、密码和连接'
  }finally{loginBusy.value=false}
}
async function openVideo(detect=false){
  if(!canDetect.value||busy.value||loginBusy.value||status.value==='connecting')return
  const resume=detect||retryWithDetection.value
  if(!resume&&!isAdmin.value)return
  message.value=''
  if(!canOpenWaveform(resume)){
    if(isAdmin.value) await openCalibration()
    else message.value='请开发者先完成区域标定'
    return
  }
  busy.value=true
  try{
    if(!await confirmSessionChange(isWaveLive.value?'重新连接采集源':'从头打开数据',resume))return
    await d.open(0,true,resume)
  }finally{busy.value=false}
}
async function runDetection(){
  if(!canDetect.value||busy.value||loginBusy.value)return
  if(!hasSession.value||error.value||!canOpenWaveform(true)){await openVideo(true);return}
  busy.value=true
  try{await d.startDetection();if(!isPlaying.value)d.play()}catch{message.value='启动检测失败'}
  finally{busy.value=false}
}
async function stopDetection(){
  if(!canDetect.value||busy.value||loginBusy.value)return
  busy.value=true
  try{await d.stopDetection()}catch{message.value='停止检测失败'}
  finally{busy.value=false}
}
function togglePlay(){isPlaying.value?d.pause():d.play()}
function inputSeek(e:Event){
  if(seekDraft.value===null){resumeSeek.value=isPlaying.value;d.pause()}
  seekDraft.value=Number((e.target as HTMLInputElement).value)
}
function commitSeek(){
  if(seekDraft.value===null)return
  const t=seekDraft.value;seekDraft.value=null;void d.seek(t,resumeSeek.value)
}
function jump(delta:number){void d.seek(Math.max(0,Math.min(duration.value,currentTime.value+delta)))}
function beginModal(name:'settings'|'calibration'){
  // 设置里的显示调整不暂停采集或回放。只有标定快照需要冻结当前位置。
  resumeModal=name==='calibration' && isPlaying.value
  if(name==='calibration')d.pause()
  modal.value=name;message.value=''
}
function closeModal(resume=true){
  if(modal.value==='settings'){
    sourceDraft.value=copy(DEFAULT_VIDEO_SOURCE)
    sourceProfiles.value=undefined
    message.value=''
  }
  originalBounds=draftBounds=undefined
  snapshotVersion++;modal.value=null;draft.value=null;layout.value=null;snapshot.value=undefined
  followTop.value=false
  suggestion.value=null;heightAnchor.value=null;centerAnchor.value=null;widthAnchor.value=null
  csvFile.value=null;recordingInfo.value=null;previewError.value='';beforeRecording=null
  defaults.value=null;usingDefaults.value=false
  if(resume&&resumeModal)d.play()
  resumeModal=false
}
async function openCalibration(){
  if(!isAdmin.value||busy.value||modal.value)return
  beginModal('calibration')
  snapshotTime.value=isLive.value?0:currentTime.value
  snapshotDuration.value=0
  await getSnapshot()
}
async function getSnapshot(){
  if(!token.value||modal.value!=='calibration'||busy.value)return
  const v=++snapshotVersion
  busy.value=true;message.value=''
  try{
    const previous=draftBounds
    const s=await waveformSnapshot(token.value,snapshotTime.value,previous)
    if(v!==snapshotVersion||modal.value!=='calibration')return
    originalBounds=s.original_bounds
    draftBounds=s.display.bounds
    const from=previous??originalBounds
    let restore=!!layout.value
    suggestion.value=s.auto_calibration
    snapshot.value=s.display
    snapshotTime.value=s.time_s;snapshotDuration.value=s.duration_s
    if(!layout.value||layout.value.width!==s.width||layout.value.height!==s.height){
      const l=profile.value?.layout
      if(l&&l.width===s.width&&l.height===s.height){
        restore=true
        layout.value=withBaseline(copy(l))
        heightAnchor.value=copy(profile.value?.settings.height_anchor??null)
        centerAnchor.value=heightAnchor.value?(profile.value?.settings.center_anchor??l.center_x):null
        widthAnchor.value=copy(profile.value?.settings.width_anchor??null)
        // 打开标定始终编辑原布局，避免把检测时的顶框位置写回侧框。
        followTop.value=rawTracking.value?profile.value?.settings.track_points!==false:!!heightAnchor.value
      }else{
        layout.value=withBaseline(defaultLayout(s.width,s.height))
        heightAnchor.value=null;centerAnchor.value=null
        useAutoLayout()
      }
    }
    if(restore && layout.value && from && String(from)!==String(s.display.bounds)){
      const mapped=reprojectCalibration(layout.value,from,s.display.bounds,heightAnchor.value)
      layout.value=mapped.layout
      heightAnchor.value=mapped.anchor
      const l=mapped.layout
      centerAnchor.value=mapped.anchor?l.center_x:null
      widthAnchor.value=mapped.anchor&&widthAnchor.value?[l.outer_half_width,l.inner_half_width,l.top_half_width]:null
    }
  }catch{
    if(v===snapshotVersion){
      suggestion.value=null
      snapshot.value=undefined
      message.value='无法读取标定画面，请检查数据来源'
    }
  }
  finally{busy.value=false}
}
function useAutoLayout(){
  const proposal=suggestion.value
  if(!proposal||!validateLayout(proposal.layout)){
    message.value='未可靠识别顶部和基线，已保留当前框。请核对通道与量程或手动标定。'
    return
  }
  layout.value=copy(proposal.layout)
  heightAnchor.value=copy(proposal.height_anchor)
  centerAnchor.value=proposal.layout.center_x
  const l=proposal.layout
  widthAnchor.value=rawTracking.value?[l.outer_half_width,l.inner_half_width,l.top_half_width]:null
  followTop.value=true
  message.value='已按当前波形定框，请核对后保存。'
}
function resetLayout(){
  followTop.value=false
  if(layout.value)layout.value=withBaseline(defaultLayout(layout.value.width,layout.value.height))
  heightAnchor.value=null;centerAnchor.value=null;widthAnchor.value=null
  message.value='已恢复固定框，可拖动调整。'
}
async function applyCalibration(){
  if(!token.value||!profile.value||!layout.value||!validateLayout(layout.value)||busy.value)return
  const p=copy(profile.value)
  const expanded=!!snapshot.value && !!originalBounds && String(snapshot.value.bounds)!==String(originalBounds)
  if(expanded)p.calibration_bounds=snapshot.value!.bounds
  if(expanded || !p.layout || JSON.stringify(rectangles(p.layout))!==JSON.stringify(rectangles(layout.value))
      || JSON.stringify(p.layout.baseline)!==JSON.stringify(layout.value.baseline)
      || (p.settings.height_anchor&&(p.settings.center_anchor??p.layout.center_x)!==centerAnchor.value)
      || JSON.stringify(p.settings.height_anchor)!==JSON.stringify(heightAnchor.value)){
    p.settings.entropy_ranges=[];p.settings.role_reference=[]
  }
  if(!layout.value.baseline)return
  p.layout=copy(layout.value)
  p.settings.height_anchor=copy(heightAnchor.value)
  p.settings.center_anchor=centerAnchor.value
  p.settings.width_anchor=copy(widthAnchor.value)
  p.settings.track_points=followTop.value
  const t=snapshotTime.value
  busy.value=true
  try{
    if(!await confirmSessionChange('保存标定',false,'请确认当前画面为正常波形，基线框紧贴基线下方且框内没有波形。'))return
    profile.value=await saveWaveProfile(p,token.value)
    closeModal(false);d.invalidate()
    await d.open(sourceIsLive.value?0:t,true,false)
    const hasReference=p.settings.role_detection?p.settings.role_reference.length:p.settings.entropy_ranges.length
    message.value=p.settings.raw_check.mode==='decide'?'标定已保存，可直接检测原始波形'
      :hasReference?'标定已保存':'标定已保存，请用已确认正常的数据建立正常参考'
  }catch{message.value='标定保存失败'}
  finally{busy.value=false}
}
async function openSettings(){
  if(!isAdmin.value||busy.value||modal.value)return
  // 所有配置到齐后再挂载表单，避免用户编辑默认值时被迟到的响应覆盖。
  const identity=token.value
  busy.value=true
  try{
    const [p,s,preset,catalog,cases]=await Promise.all([
      loadWaveProfile(),adminSourceProfiles(identity),loadWaveDefaults(),loadAlgorithms(),rawScenarios()
    ])
    if(!isAdmin.value||token.value!==identity||modal.value)return
    algorithms.value=catalog
    draft.value=copy(p)
    for(const a of catalog) draft.value.settings.algorithm_modes[a.key]??=(a.key==='baseline'&&draft.value.layout&&!draft.value.layout.baseline?'off':a.default)
    sourceProfiles.value=s.profiles
    sourceDraft.value=copy(s.profiles[s.active])
    csvFile.value=null
    requestedPart.value=undefined
    defaults.value=preset
    usingDefaults.value=false
    scenarios.value=cases
    beginModal('settings')
  }catch{message.value='读取设置失败，请检查后端连接'}
  finally{busy.value=false}
}
function displayRanges(s:VideoSourceSettings){
  const {scan_min,scan_max,beam_min,beam_max}=s
  return {scan_min,scan_max,beam_min,beam_max}
}
function resetDisplayRanges(){
  Object.assign(sourceDraft.value,displayRanges(DEFAULT_VIDEO_SOURCE))
}
async function selectDataFile(event:Event){
  const input=event.target as HTMLInputElement
  const file=input.files?.[0]??null
  input.value=''
  // 放弃上一次预览时，不把自动填入的通道和量程带给另一份文件。
  if(beforeRecording)Object.assign(sourceDraft.value,beforeRecording)
  beforeRecording=null
  csvFile.value=file
  recordingInfo.value=null;previewError.value='';message.value=''
  if(file?.name.toLowerCase().endsWith('.json')&&!selectedRecording.value){
    previewError.value='请选择录制目录中的 metadata.json'
    return
  }
  if(selectedRecording.value){
    const {scan_channel,beam_channel,ttlb_channel,recording_start_s,recording_duration_s}=sourceDraft.value
    beforeRecording={scan_channel,beam_channel,ttlb_channel,recording_start_s,recording_duration_s,...displayRanges(sourceDraft.value)}
    await previewRecording()
  }
}

async function previewRecording(part?:string,manual=false){
  const file=csvFile.value
  if(!file||!token.value||busy.value)return
  requestedPart.value=part
  busy.value=true;previewError.value='';message.value=''
  try{
    const path=window.desktop.system.getPathForFile?.(file)
    if(!path)throw new Error('请在桌面软件中选择录制文件')
    const info=await inspectRecording(token.value,path,part,manual)
    if(csvFile.value!==file||!token.value||modal.value!=='settings')return
    const previous=recordingInfo.value
    requestedPart.value=info.part
    recordingInfo.value=info
    const draft=sourceDraft.value
    if(info.mapping){
      // 同一清单切换分段时，保留操作员已核对过的通道和量程。
      if(!previous?.mapping)Object.assign(draft,info.mapping,info.ranges)
    }else if(!info.channels.includes(draft.ttlb_channel)||info.channels.length===2){
      draft.ttlb_channel=''
    }
    // 每次切换录制或分段，时间轴从该范围的起点开始，不沿用上一段的截取长度。
    if(!previous || previous.part!==info.part){
      draft.recording_start_s=0
      draft.recording_duration_s=0
    }
  }catch(e){
    if(csvFile.value===file)previewError.value='无法匹配录制信息，请核对文件。'+String(e)
  }finally{busy.value=false}
}
// 所有替换会话的入口共享一次确认。检测和跟随录制可以各自运行。
async function confirmSessionChange(action:string, restart=false, warning=''){
  const identity=token.value, sid=d.currentSession()
  if(!identity)return false
  const notes=warning?[warning]:[]
  if(sid&&isWaveLive.value){
    if(isAdmin.value){
      try{
        const recorder=await recordings(identity,'status')
        if(recorder.state==='recording')notes.push('跟随录制将中断并标为部分保存。建议先停止录制。')
      }catch{
        notes.push('无法确认录制状态，继续可能中断录制。')
      }
    }else notes.push('如有跟随录制，将中断并标为部分保存。')
  }
  if(identity!==token.value||sid!==d.currentSession())return false
  if(isDetecting.value)notes.push(restart?'将重新开始检测。':'当前检测将停止。')
  if(notes.length&&!window.confirm(notes.join('\n')+'\n确定'+action+'吗？'))return false
  if(modal.value==='settings' && isPlaying.value){resumeModal=true;d.pause()}
  return true
}
async function applySource(settings:VideoSourceSettings){
  if(!token.value||busy.value)return
  busy.value=true
  try{
    const file=sourceDraft.value.kind==='csv'?csvFile.value:null
    const isRecording=!!file&&selectedRecording.value
    if(file&&previewError.value)return
    if(isRecording&&!recordingInfo.value)throw new Error('请重新选择录制文件')
    if(file&&file.size>(isRecording?8_000_000_000:256_000_000))throw new Error(isRecording?'ZWRAW 文件不能超过 8 GB':'CSV 文件不能超过 256 MB')
    let csv:string|undefined, csvPath:string|undefined
    if(file){
      // 原生录制只传本机路径；CSV仍保留有界文本兼容，不经IPC复制大文件。
      csvPath=window.desktop.system.getPathForFile?.(file)||undefined
      if(!csvPath){
        if(isRecording)throw new Error('请在桌面软件中选择 ZWRAW 录制文件')
        if(file.size>12_000_000)throw new Error('无法获取本机文件，请在桌面软件中重新选择 CSV')
        csv=await file.text()
      }
    }
    const part=isRecording&&recordingInfo.value?.parts.length?recordingInfo.value.part:undefined
    if(!await confirmSessionChange('保存数据来源'))return
    if(file)message.value='正在导入数据，请稍候…'
    const r=await saveVideoSource(settings,token.value,csv,csvPath,part,isRecording&&mappingChanged.value)
    // 保存成功时后端已关闭旧会话，刷新配置失败也不能把画面接回旧来源。
    d.invalidate();closeModal(false)
    seekDraft.value=null
    if(!token.value)return
    source.value={kind:r.source.kind}
    try{
      const identity=token.value
      const [p,s]=await Promise.all([loadWaveProfile(),publicVideoSource()])
      if(token.value!==identity)return
      profile.value=p
      source.value=s
      // 复用主画面读帧路径。导入只读选区首帧，不恢复旧会话的播放或检测状态。
      if(s.kind==='csv'){
        await d.open(0,false,false)
        if(token.value!==identity)return
      }
      message.value=r.reference_invalidated&&profile.value.settings.raw_check.mode!=='decide'?'数据来源已保存，请核对区域并重新建立正常参考':'数据来源已保存'
    }catch{message.value='数据来源已保存，读取检测参数失败，请重新登录'}
  }catch(e){message.value='数据来源保存失败：'+String(e)}
  finally{busy.value=false}
}
function enableRanges(e:Event){
  if(!draft.value)return
  draft.value.settings.entropy_ranges=(e.target as HTMLInputElement).checked
    ?Array.from({length:6},()=>[0,1] as [number,number]):[]
}
function useSimulationDefaults(){
  if(!draft.value||!defaults.value||source.value.kind!=='csv'||sourceDraft.value.kind!=='csv'||csvFile.value){
    message.value='请先在数据来源中导入并保存模拟 CSV';return
  }
  if(sourceDraft.value.raw_collector){message.value='采集片段连续性未验证，请先核实，不能直接套用模拟正常参考';return}
  const raw=copy(draft.value.settings.raw_check)
  draft.value=copy(defaults.value.profile)
  draft.value.settings.raw_check=raw
  for(const a of algorithms.value) draft.value.settings.algorithm_modes[a.key]??=(a.key==='baseline'&&draft.value.layout&&!draft.value.layout.baseline?'off':a.default)
  usingDefaults.value=true
  message.value=defaults.value.notice+' 点击保存后生效。'
}
function useNormalSamples(){
  if(!draft.value)return
  if(usingDefaults.value){message.value='请先保存模拟默认值，再播放正常数据重新采样';return}
  if(!profile.value||!samePreprocessing(draft.value.settings,profile.value.settings)){
    message.value='波形提取参数已变更，请先保存并重新采集正常样本';return
  }
  if(autoOnStart.value){message.value='本轮使用临时标定。建立七区参考前，请先保存区域标定，切换到七区主判定并重新采集';return}
  const observations=records.value.filter(x=>x.signal?.geometry_updated!==false)
  const last=observations.at(-1)
  if(last?.continuity_unverified){message.value='该采集片段连续性未验证，暂不用于建立正常参考';return}
  if(!last||!isDetecting.value){message.value='请先播放已确认正常的数据并开始检测';return}
  if(source.value.kind==='hantek'||last.acquisition?.quality){message.value='当前采集质量不支持建立参考';return}
  const recent=observations.filter(x=>x.time_s>=last.time_s-5&&x.time_s<=last.time_s
    && !x.acquisition?.quality && x.acquisition?.gaps===last.acquisition?.gaps)
  if(recent.length<20||last.time_s-(recent[0]?.time_s??last.time_s)<1||recent.some(x=>!x.role_features||x.role_features.coverage.some(v=>v<.6))){
    message.value='需要最近至少 20 帧且跨越 1 秒的有效波形数据';return
  }
  if(recent.some(x=>isSideCheck(x.raw_check))){message.value='侧边判定不能用于建立完整波形参考';return}
  if(recent.some(x=>x.baseline_bad)){message.value='近期波形越过基线框，不能建立正常参考';return}
  if(recent.some(x=>x.role_features!.expansion_pixels.some(v=>v>=draft.value!.settings.expansion_min_pixels))){
    message.value='正常轨迹进入了 1/2 扩展区，请把两区内边界放到正常侧边之外，再重新采样';return
  }
  if(!window.confirm('确认最近这段数据为正常工况？将学习两侧和顶端轮廓，仍需现场验证。'))return
  const reference:([number,number]|null)[][]=[]
  for(let j=0;j<4;j++){
    const bins:([number,number]|null)[]=[]
    for(let k=0;k<16;k++){
      const values=recent.map(r=>r.role_features!.profiles[j][k]).filter((v):v is number=>v!==null&&Number.isFinite(v))
      // 窄顶框两端可正常为空，保留固定空格，不伪造高度参考。
      bins.push(values.length?[Math.min(...values),Math.max(...values)]:null)
    }
    reference.push(bins)
  }
  draft.value.settings.role_detection=true
  draft.value.settings.role_reference=reference
  message.value='两侧及顶端正常参考已生成，可微调阈值后保存'
}
function samePreprocessing(a:WaveSettings,b:WaveSettings){
  return (['grid_size','hue_min','hue_max','saturation_min','value_min','green_margin'] as const).every(k=>a[k]===b[k])
}
async function applyDetector(){
  if(!token.value||!draft.value||busy.value)return
  const detect=isDetecting.value
  busy.value=true
  try{
    if(!await confirmSessionChange('保存检测参数',detect))return
    const t=currentTime.value,resume=resumeModal,opened=hasSession.value
    const next=copy(draft.value)
    if(usingDefaults.value&&defaults.value){
      // 使用当前已批准的 CSV，仅更新预设要求的显示参数；不顺带保存来源页的其它草稿。
      const current=await adminVideoSource(token.value)
      if(current.kind!=='csv'||current.raw_collector||current.raw_id!==sourceDraft.value.raw_id)
        throw new Error('CSV 来源已改变，请重新打开设置')
      await saveVideoSource({...current,...defaults.value.display},token.value)
      // 来源保存已关闭后端会话；后续保存失败时也不能恢复旧会话。
      d.invalidate();resumeModal=false
    }
    const referenceSettings=usingDefaults.value?defaults.value?.profile.settings:profile.value?.settings
    const changed=referenceSettings&&!samePreprocessing(next.settings,referenceSettings)
    // Entropy references from a different mask/grid definition are not comparable.
    if(changed){next.settings.entropy_ranges=[];next.settings.role_reference=[]}
    profile.value=await saveWaveProfile(next,token.value)
    closeModal(false);d.invalidate()
    if(opened&&canOpenWaveform(detect))await d.open(sourceIsLive.value?0:t,resume,detect)
    message.value=changed&&next.settings.raw_check.mode!=='decide'?'提取参数已保存，请重新建立正常参考':'检测参数已保存'
  }catch{message.value='参数无效或保存失败，请检查取值范围'}
  finally{busy.value=false}
}
async function archive(action:'import'|'export'){
  if(!token.value||busy.value)return
  busy.value=true
  try{
    const path=action==='import'?await window.desktop.system.chooseProfileArchive(token.value):await window.desktop.system.saveProfileArchive(token.value)
    if(!path||!token.value)return
    if(action==='import'){
      if(!await confirmSessionChange('导入配置',false,'导入将替换区域标定和检测参数。'))return
      profile.value=await importWaveArchive(path,token.value)
      d.invalidate();closeModal(false)
      message.value='配置已导入'
    }else{
      await exportWaveArchive(path,token.value);message.value='配置已导出'
    }
  }catch{message.value='配置导入或导出失败'}
  finally{busy.value=false}
}
function windowAction(a:'minimize'|'toggleMaximize'|'closeWindow'){void window.desktop.system[a]()}
function esc(e:KeyboardEvent){if(e.key==='Escape'&&!busy.value){if(operationsOpen.value)operationsOpen.value=false;else if(logoutConfirmOpen.value)logoutConfirmOpen.value=false;else if(modal.value==='calibration')closeModal()}}
onMounted(()=>{
  workspaceObserver=new ResizeObserver(entries=>{workspaceWidth.value=entries[0].contentRect.width})
  if(workspace.value)workspaceObserver.observe(workspace.value)
  offSession=window.desktop.backend.onSessionEnded(clearIdentity)
  void bootstrap()
  off=window.desktop.backend.onStatus(s=>{
    if(s==='ready'&&!token.value){void bootstrap()}
    if(s==='offline'||s==='failed'){clearIdentity();configured.value=null;d.invalidate();loginError.value='Python 后端已断开'}
  })
  window.addEventListener('keydown',esc)
})
onBeforeUnmount(()=>{offSession?.();workspaceObserver?.disconnect();off?.();window.removeEventListener('keydown',esc)})
</script>

<template>
  <div class="zebo-app wave-app">
    <header class="app-header">
      <div class="brand"><div class="brand-icon"><img :src="brandIconUrl" alt=""/></div></div>
      <div class="app-title">{{ MONITOR_TITLE }}</div>
      <div class="header-actions">
        <button v-if="canReview" class="btn btn-muted incident-button" :class="{unread}"
                :aria-label="unread?'异常记录，有新记录':'异常记录'" @click="incidentsOpen=true">异常记录</button>
        <button v-if="canReview" class="btn btn-muted" @click="operationsOpen=true">操作记录</button>
        <button class="role-switch" :title="user?user.username+' · '+roles[user.role]+' · 退出登录':'登录'" :disabled="busy||loginBusy||status==='connecting'" @click="accountAction" :aria-label="user?'退出登录':'登录'" aria-haspopup="dialog"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/></svg><span>{{user?user.username+' · '+roles[user.role]:'登录'}}</span></button>
        <button v-if="isAdmin" class="algorithm-gear" title="系统设置" aria-label="系统设置" :disabled="busy" @click="openSettings"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 1v3m0 16v3M1 12h3m16 0h3M4.2 4.2l2.1 2.1m11.4 11.4 2.1 2.1M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1"/></svg></button>
        <div class="window-controls">
          <button title="最小化" @click="windowAction('minimize')">—</button>
          <button title="最大化或还原" @click="windowAction('toggleMaximize')">□</button>
          <button class="close-window" title="关闭" @click="windowAction('closeWindow')">×</button>
        </div>
      </div>
    </header>
    <main ref="workspace" class="workspace" :class="{'wave-resizing':resizingPanels}" :style="{gridTemplateColumns:panelColumns}">
      <section class="panel video-panel">
        <div class="panel-heading"><div class="monitor-heading">
          <span class="panel-title">检测画面</span>
          <DisplayModeSwitch v-if="isAdmin" @change="setMode"/>
        </div><div class="heading-actions">
          <button v-if="canDetect && rawTracking" class="btn btn-muted" :disabled="busy||aligning||!hasSession||!renderedFrame||frozen||offline" @click="alignCurrent">对框</button>
          <button v-if="isAdmin" class="btn btn-muted" :disabled="busy" @click="openCalibration">区域标定</button>
          <RecordingTools v-if="isAdmin" :token="token" :session="hasSession?d.currentSession():null" :live="isWaveLive" :detecting="isDetecting"
            :playing="isPlaying" :monitor-error="error" @stage="collectorStage=$event" @toggle-display="togglePlay" @disconnected="d.invalidate()"/>
          <button v-if="token" class="btn btn-muted video-open-icon fit-view-icon" title="适应当前波形" aria-label="适应当前波形" :disabled="!renderedFrame" @click="fitMonitor">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 9V3h6m6 0h6v6m0 6v6h-6m-6 0H3v-6M6 14h3l2-5 2 6 2-4h3"/></svg>
          </button>
          <button v-if="isAdmin" class="btn btn-muted video-open-icon" :title="openSourceLabel" :aria-label="openSourceLabel" :disabled="busy||status==='connecting'" @click="openVideo()"><svg v-if="!sourceIsLive" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 8V6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v3"/><path d="M3 9h19l-3 11H5Z"/></svg><svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M20 7v5h-5M4 17v-5h5M5.7 9a7 7 0 0 1 12.1-2L20 12M4 12l2.2 5a7 7 0 0 0 12.1-2"/></svg></button>
        </div></div>
        <div class="video-stage">
          <span v-if="!token" class="data-label">登录后可使用检测</span>
          <Teleport v-else-if="renderedFrame" :to="scopeStage ?? 'body'" :disabled="!scopeStage">
            <div class="scope-fit">
              <WaveScope :display="renderedFrame" ref="monitorScope" :key="d.currentSession()??''" :layout="displayLayout" :detailed="detailedMode" :bad="highlighted"/>
            </div>
          </Teleport>
          <WaveViewPad v-if="token && renderedFrame?.format==='xy-f32le-link-v1' && renderedFrame.viewport && !scopeStage && !error"
            @pan="panMonitor" @zoom="monitorScope?.adjustView({zoom:$event})" @center="monitorScope?.adjustView({center:true})"/>
          <div v-if="token && error" class="video-error" role="alert">
            <span>{{error}}</span>
            <button v-if="canReopen" class="btn btn-muted" :disabled="busy||loginBusy" @click="openVideo()">{{isWaveLive?'手动重连':'重新打开数据'}}</button>
          </div>
          <span v-else-if="token && !renderedFrame" class="data-label">{{!profile?.layout&&!autoOnStart?(isAdmin?'请先完成区域标定':'等待开发者标定'):isAdmin?openSourceLabel:'等待启动检测'}}</span>
        </div>
        <div v-if="isAdmin" class="video-footer">
          <input v-if="!isLive" class="progress-range" type="range" min="0" :max="duration||1" step=".01" :value="seekDraft??currentTime" :style="{'--progress':progress+'%'}" :disabled="!hasSession||!duration" @input="inputSeek" @change="commitSeek"/>
          <div class="playback"><div class="playback-left">
            <button v-if="!isLive" :disabled="!hasSession" title="后退" @click="jump(-5)">↶</button>
            <button :disabled="!hasSession||!!error||busy" :title="isPlaying?'暂停画面':'继续画面'" @click="togglePlay">{{isPlaying?'Ⅱ':'▶'}}</button>
            <button v-if="!isLive" :disabled="!hasSession" title="前进" @click="jump(5)">↷</button>
            <span>{{timeLabel(seekDraft??currentTime)}} {{isLive?' · LIVE':' / '+timeLabel(duration)}}</span>
          </div></div>
        </div>
      </section>
      <div class="wave-panel-splitter" role="separator" tabindex="0" aria-label="调整检测画面宽度" aria-orientation="vertical"
           :aria-valuemin="Math.round(panelBounds.min*100)" :aria-valuemax="Math.round(panelBounds.max*100)" :aria-valuenow="Math.round(actualVideoRatio*100)"
           :aria-valuetext="`检测画面占比 ${Math.round(actualVideoRatio*100)}%`" title="拖动调整左右占比，双击恢复默认"
           @pointerdown.prevent="beginPanelResize" @pointermove="movePanelResize" @pointerup="endPanelResize" @pointercancel="endPanelResize" @lostpointercapture="endPanelResize"
           @keydown="keyPanelResize" @dblclick="videoRatio=defaultVideoRatio"><span aria-hidden="true"></span></div>
      <div class="right-column wave-right">
        <section class="panel wave-verdict">
          <div><div class="data-label">检测结果</div><div class="status-unavailable" :class="{'status-good':state==='波形正常','status-bad':state==='波形异常','status-error':status==='error'||offline}">{{state}}</div></div>
          <div><div class="data-label">异常持续时间</div><strong>{{abnormalTime}}</strong></div>
          <p v-if="state!=='波形正常' && state!=='波形异常' && reason" class="status-description" role="status">{{reason}}</p>
        </section>
        <section class="panel wave-metrics">
          <div class="panel-heading"><span class="panel-title">分区检测特征向量</span></div>
          <template v-if="detailedMode">
            <div class="wave-metric-grid region-grid">
              <div v-for="(feature,i) in regions" :key="i" class="wave-metric feature"
                :class="{bad:highlighted.includes(i+1)}" :title="isAdmin?feature.title:undefined"
                :style="{'--feature-color':regionColors[i],'--level':Math.min(100,100*(feature.level??0))+'%'}">
                <span :style="{color:regionColors[i]}">区域{{i+1}}</span><b>{{feature.text}}</b>
              </div>
            </div>
            <div class="symmetry-row">
              <strong>镜像对称性</strong>
              <span v-for="(pair,i) in ['1–2','3–4','5–6']" :key="pair">{{pair}} <b>{{percent(result?.symmetry?.[i])}}</b></span>
            </div>
          </template>
          <div v-else class="wave-metric-grid">
            <div v-for="(label,i) in scoreLabels" :key="label" class="wave-metric feature"
              :style="{'--feature-color':colors[i],'--level':(scores[i]??0)+'%'}">
              <span :style="{color:colors[i]}">{{label}}</span><b>{{scores[i]?.toFixed(1)??'—'}}</b>
            </div>
          </div>
          <template v-if="isAdmin && detailedMode">
            <div v-if="result?.raw_check?.mode==='observe' && rawLabel" class="algorithm-note">原始波形 · 仅观察 · {{rawLabel}}</div>
            <div v-for="a in alerts" :key="a.key" class="algorithm-note">{{a.title}} · {{a.status}}</div>
          </template>
          <div v-if="isAdmin && acquisition?.dropped" class="algorithm-note">丢块 {{acquisition.dropped}} / {{acquisition.received_blocks}}</div>
          <SignalDiagnostics v-if="isAdmin && detailedMode && (result?.signal || result?.raw_check || acquisition || observing.length || observationHits.length)"
            :crossing-alarm="state==='波形异常' && result?.status==='NG' && result.raw_check?.mode==='decide' && result.raw_check.hit===true && result.raw_check.multi_hit===true"
            :signal="showTrace?result?.signal:undefined" :source="source.kind" :collector="result?.continuity_unverified" :hits="observationHits">
            <template v-if="result?.raw_check">
              <div v-if="rawLabel">原始波形 · {{rawLabel}}</div>
              <div v-if="result.raw_check.checks" class="raw-readings">
                <span v-for="(check,key) in result.raw_check.checks" :key="key" :class="{active:check.hit}">
                  {{check.title}} {{fmt(check.level,2)}}{{check.mode==='observe'?' · 观察':''}}
                </span>
              </div>
              <div v-if="result.raw_check.center_offset_pct!=null">相对基线中心 {{fmt(result.raw_check.center_offset_pct,2)}}%</div>
              <div v-if="result.raw_check.central_cross_pairs!=null">内弧 {{result.raw_check.central_cross_arcs}} · 配对 {{result.raw_check.central_cross_pairs}} · 换序 {{fmt(result.raw_check.central_cross_share,1)}}% · P80 {{fmt(result.raw_check.central_cross_p80,1)}}%</div>
              <div v-if="result.raw_check.shoulder_votes">肩部尖峰 · 左 {{result.raw_check.shoulder_votes[0]}} · 右 {{result.raw_check.shoulder_votes[1]}} / {{result.raw_check.shoulder_count}}</div>
              <template v-if="isSideCheck(result.raw_check)">
                <div>触轨占比 {{fmt(result.raw_check.beam_rail,3)}} · 可比轮廓 {{result.raw_check.n50}}</div>
                <div v-if="!result.raw_check.checks && result.raw_check.left_blocks!=null">外扩块数 · 左 {{result.raw_check.left_blocks}} · 右 {{result.raw_check.right_blocks}}</div>
                <div v-if="!result.raw_check.checks && result.raw_check.center_spread50!=null">半高中心跨度比 {{fmt(result.raw_check.center_spread50,3)}}</div>
              </template>
              <template v-else-if="!result.raw_check.checks">
                <div>基线下移 {{result.raw_check.drop_v==null?'—':fmt(result.raw_check.drop_v*1000,1)}} · 内轨外伸 {{percent(result.raw_check.nest_score??null)}}</div>
                <div>扫幅偏差 {{percent(result.raw_check.span_change??null)}} · 上扫速度偏差 {{percent(result.raw_check.speed_change??null)}}</div>
              </template>
            </template>
            <template v-if="acquisition">
              <div>采样 {{acquisition.sample_rate?.toLocaleString()??'—'}} · 重连 {{acquisition.restarts}}</div>
              <div>检测队列 {{acquisition.queued}}/{{acquisition.capacity}} · 峰值 {{acquisition.queue_peak}}</div>
              <div>排队 {{fmt(acquisition.queue_ms,1)}} ms · 判定延迟 {{fmt(acquisition.processing_ms,1)}} ms</div>
              <div v-if="acquisition.dropped">队满 {{acquisition.dropped_full}} · 过期 {{acquisition.dropped_expired}} · 重连清空 {{acquisition.dropped_restart}}</div>
            </template>
            <div v-for="a in observing" :key="a.key">{{a.title}} · {{a.status}}</div>
            <template v-if="result?.signal">
              <template v-if="showTrace && !isSideCheck(result.raw_check) && ['insufficient','no_evidence'].includes(result.signal.trace_state)">
                <div>{{result.signal.trace_state==='insufficient'?'左右分组 · 样本不足':'未见左右分组'}}</div>
                <div>{{fmt(result.signal.trace_begin_s,2)}}–{{fmt(result.signal.trace_end_s,2)}} · 可比轮廓 {{result.signal.trace_count}}</div>
              </template>
              <div>有效采样 {{result.signal.valid.toLocaleString()}} / {{result.signal.samples.toLocaleString()}}</div>
              <div>起始序号 {{result.signal.start_index.toLocaleString()}} · 视野外 {{result.signal.outside.toLocaleString()}}</div>
              <div v-if="result.raw_check?.inferred_blocks">按块复核 · {{result.raw_check.first_sample}}–{{(result.raw_check.end_sample??1)-1}}</div>
              <div v-else>涉及触发窗 {{result.signal.triggers ?? '无索引'}} · 触及量程 {{result.signal.rail_samples ?? '未知'}}</div>
              <div>SCAN 周期估计 {{result.signal.period_s == null ? '证据不足' : fmt(result.signal.period_s*1000,4)}}</div>
              <div>形态窗峰值命中 {{result.signal.peak_hits.toLocaleString()}}{{result.signal.geometry_updated?'':' · 末窗保持'}}</div>
            </template>
          </SignalDiagnostics>
        </section>
        <section class="panel chart-panel wave-chart" :class="{detailed:detailedMode}">
          <div class="panel-heading"><span class="panel-title">指标趋势</span><div v-if="!detailedMode" class="heading-actions">
            <button class="btn" :class="{'btn-primary':chartMode==='body'}" @click="chartMode='body'">主体</button>
            <button class="btn" :class="{'btn-primary':chartMode==='baseline'}" @click="chartMode='baseline'">基线</button>
          </div></div>
          <div class="chart-body">
            <div class="trend-plot">
              <div class="trend-scale"><span>{{chartMax}}</span><span>{{chartMax/2}}</span><span>0</span></div>
              <svg viewBox="0 0 470 78" preserveAspectRatio="none" role="img" aria-label="最近五秒的指标趋势">
                <path d="M0 0H470 M0 39H470 M0 78H470" class="chart-grid" vector-effect="non-scaling-stroke"/>
                <path v-for="(p,i) in chartPaths" :key="i" :d="p" fill="none" :stroke="chartSeries[i].color" stroke-width="1.6" vector-effect="non-scaling-stroke"/>
              </svg>
              <div class="trend-time"><span>-5</span><span>当前</span></div>
            </div>
            <ul class="wave-chart-legend" :aria-label="detailedMode?'七区曲线图例':chartMode==='body'?'主体曲线图例':'基线曲线图例'">
              <li v-for="series in chartSeries" :key="series.label">
                <span class="wave-chart-swatch" :style="{backgroundColor:series.color}" aria-hidden="true"></span>
                <span>{{series.label}}</span>
              </li>
            </ul>
          </div>
        </section>
      </div>
    </main>
    <footer class="bottom-bar">
      <div v-if="token" class="file-info">
        <strong>{{sourceLabel}}</strong>
        <span v-if="offline" class="offline" role="alert">采集断开，正在重连</span>
        <span v-else-if="sourceNotice">{{sourceNotice}}</span>
        <button v-if="offline&&canReopen" class="btn btn-muted" :disabled="busy||loginBusy" @click="openVideo()">手动重连</button>
        <span v-if="result?.archive_failed" class="offline" role="alert">异常归档失败，请检查存储</span>
        <span v-else-if="result?.archive_disabled" class="offline">异常归档已关闭</span>
        <span v-if="message" class="wave-message" role="status">{{message}}</span>
      </div>
      <div v-else class="file-info" role="status">{{configured===null?loginError:''}}</div>
      <div class="footer-actions">
        <button class="btn btn-primary" :disabled="!canDetect||loginBusy||busy||isDetecting||status==='connecting'" @click="runDetection">开始检测</button>
        <button class="btn btn-danger" :disabled="!canDetect||loginBusy||busy||!isDetecting" @click="stopDetection">停止检测</button>
      </div>
    </footer>
    <WaveAlarmDialog v-if="token && alarm" :alarm="alarm" :pending="pendingAlarms" :detailed="detailedMode"
                     @select="d.selectAlarm" @read="d.acknowledgeAlarm"/>
    <IncidentHistory v-if="incidentsOpen && canReview" :key="token" :token="token" :live-state="state" :detailed="detailedMode"
                     @viewed="markViewed" @close="incidentsOpen=false"/>
    <OperationHistory v-if="operationsOpen&&canReview" :token="token" @close="operationsOpen=false"/>
    <LoginDialog v-if="loginOpen && !token" :configured="configured" :error="loginError" :busy="loginBusy"
      @submit="authorize" @retry="reconnect" @cancel="loginOpen=false"/>
    <ConfirmLogoutDialog v-if="logoutConfirmOpen&&token" @cancel="logoutConfirmOpen=false" @confirm="confirmLogout"/>
    <div v-if="modal==='calibration'&&isAdmin" class="modal-mask">
      <section class="calibration-modal wave-calibration" role="dialog" aria-modal="true" aria-label="区域标定">
        <div class="modal-header"><h2>区域标定</h2><button class="modal-close" :disabled="busy" @click="closeModal()">×</button></div>
        <div class="wave-calibration-body">
          <div v-if="snapshot&&layout" class="wave-calibration-frame" :style="{aspectRatio:layout.width+'/'+layout.height,width:'min(100%, calc((100vh - 280px) * '+(layout.width/layout.height)+'))'}">
            <WaveScope :display="snapshot"/>
            <WaveformCalibrationOverlay :detailed="detailedMode" :model-value="layout" :readonly="busy" @update:model-value="layout=$event"/>
          </div>
          <div v-else class="wave-empty">尚未获取标定画面</div>
        </div>
        <div class="wave-calibration-tools">
          <span v-if="detailedMode" class="data-label">1–2 外侧　3–4 侧边　5–6 顶部　7 基线</span>
          <span v-else class="data-label">框 1 · 主体　框 2 · 基线下方</span>
          <input v-if="!sourceIsLive" v-model.number="snapshotTime" type="range" min="0" :max="snapshotDuration||1" step=".01" :disabled="busy||!snapshotDuration" @change="getSnapshot"/>
          <button class="btn btn-muted" :disabled="busy" @click="getSnapshot">刷新画面</button>
        </div>
        <div v-if="message" class="wave-modal-message">{{message}}</div>
        <div class="modal-footer">
          <span>{{followTop?(rawTracking?'跟踪顶部和基线':'跟踪顶部'):'固定标定'}}</span>
          <div>
            <button class="btn btn-muted" :disabled="busy||!snapshot" @click="useAutoLayout">自动标定</button>
            <button class="btn btn-muted" :disabled="busy||!layout" @click="resetLayout">重置</button>
            <button class="btn btn-primary" :disabled="busy||!layout||!snapshot" @click="applyCalibration">保存标定</button>
          </div>
        </div>
      </section>
    </div>
    <MonitorSettings v-if="modal==='settings'&&isAdmin&&draft" :profiles="sourceProfiles"
      :source="sourceDraft" :source-label="sourceLabel" :profile="draft" :file="csvFile" :info="recordingInfo"
      :preview-error="previewError" :preset="usingDefaults" :token="token"
      :live-session="isWaveLive&&hasSession" :message="message" :busy="busy"
      @close="closeModal()" @clear="message=''" @source-save="applySource" @detector-save="applyDetector"
      @archive="archive">
      <template #display>
        <DisplayModeSwitch @change="setMode"/>
        <div v-if="renderedFrame" ref="settingsStage" class="fit-preview"/>
      </template>
      <template #source="{chooseSource, initialSource}">
        <SourceSettings :source="sourceDraft" :initial="initialSource" @choose="chooseSource" :scenarios="scenarios" :file="csvFile" :info="recordingInfo"
          :part="requestedPart" :preview-error="previewError" :manual="mappingChanged" :recording="selectedRecording"
          @select="selectDataFile" @preview="previewRecording" @reset="resetDisplayRanges"/>
      </template>
      <template #detector="{advanced}">
        <DetectionSettings :advanced="advanced" :defaults="defaults" :settings="draft.settings" :algorithms="algorithms" :csv="source.kind==='csv'"
          :unverified="source.kind==='hantek'||(source.kind==='csv'&&!!sourceProfiles?.csv.raw_collector)"
          :can-preset="!!defaults&&sourceDraft.kind==='csv'&&!csvFile"
          @ranges="enableRanges" @learn="useNormalSamples" @preset="useSimulationDefaults"/>
      </template>
    </MonitorSettings>
  </div>
</template>
<style scoped>
.role-switch span{max-width:145px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.wave-app .app-header{height:60px;padding:0 14px;grid-template-columns:auto minmax(0,1fr) auto;gap:14px}
.wave-app .app-title{text-align:center;font-size:clamp(16px,1.55vw,24px)}
.wave-app .header-actions{gap:8px;-webkit-app-region:no-drag}
.incident-button{position:relative}
.incident-button.unread::after{content:"";position:absolute;top:3px;right:3px;width:8px;height:8px;border-radius:50%;background:#ff485b;pointer-events:none}
.wave-app .header-actions .algorithm-gear{margin-left:0}
.wave-app .workspace{column-gap:0}
.wave-panel-splitter{display:flex;align-items:center;justify-content:center;cursor:col-resize;touch-action:none;user-select:none;min-height:0;outline:none}
.wave-panel-splitter span{width:3px;height:42px;border-radius:3px;background:#36546b;transition:background .15s,box-shadow .15s}
.wave-panel-splitter:hover span,.wave-panel-splitter:focus-visible span,.wave-resizing .wave-panel-splitter span{background:#28b5fa;box-shadow:0 0 8px #28b5fa66}
.wave-panel-splitter:focus-visible{outline:1px solid #56caff;outline-offset:-2px;border-radius:4px}
.wave-resizing,.wave-resizing *{cursor:col-resize!important;user-select:none!important}
.video-panel{container-type:inline-size}
.monitor-heading{display:flex;align-items:center;gap:14px;white-space:nowrap}
@container (max-width:760px){
  .video-panel .panel-heading{height:auto;flex-wrap:wrap;gap:6px;padding-block:6px}
  .monitor-heading{gap:8px}
}
.region-grid .wave-metric{padding:6px 8px;gap:3px}
.region-grid .wave-metric b{font-size:clamp(16px,4.6cqw,25px)}
.region-grid .wave-metric:last-child{grid-column:1/-1;flex-direction:row;justify-content:space-between;align-items:center}
.symmetry-row{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px;margin:0 12px 8px;color:#a7bed0;font-size:clamp(12px,2.8cqw,14px);font-variant-numeric:tabular-nums}
.symmetry-row b,.symmetry-row strong{color:#e2eef7}
.symmetry-row span{white-space:nowrap}
.wave-chart.detailed .wave-chart-legend{display:grid;grid-template-columns:repeat(2,auto);column-gap:7px;row-gap:2px;padding:4px 5px}
.wave-chart.detailed .wave-chart-swatch{width:10px}
.video-panel .heading-actions{gap:8px}
.video-panel .heading-actions .btn{white-space:nowrap}
@container (max-width:610px){
  .video-panel .panel-heading{padding:6px 10px;gap:5px;flex-wrap:wrap}
  .video-panel .heading-actions{gap:5px;flex-wrap:wrap}
  .video-panel .heading-actions :deep(.btn){padding:6px 8px;font-size:12px}
}
.wave-right{overflow:auto;container-type:inline-size;display:grid;grid-template-rows:minmax(100px,3fr) minmax(min-content,5fr) minmax(126px,2fr)}
.algorithm-note{font-size:12px;color:#f5ca83;margin:0 12px}
.wave-verdict{display:grid;grid-template-columns:1.5fr 1fr;gap:8px 12px;padding:12px 4cqw;align-items:center;align-content:center}
.wave-verdict .status-description{grid-column:1/-1;max-width:none;white-space:normal;overflow-wrap:anywhere;margin:0}
.wave-verdict strong{display:block;font-size:clamp(20px,5.8cqw,32px);font-variant-numeric:tabular-nums;margin-top:8px}
.wave-verdict .status-unavailable{font-size:clamp(26px,10.5cqw,58px);white-space:nowrap;letter-spacing:.02em}
.wave-metrics{display:flex;flex-direction:column;min-height:min-content}
.wave-metrics .panel-heading{min-height:36px;padding:0 12px}
.wave-metric-grid{display:grid;flex:1;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;padding:10px 12px}
.wave-metric{display:flex;flex-direction:column;justify-content:center;gap:6px;padding:7px 9px;border:1px solid #294357;border-radius:5px;background:#12263b;font-variant-numeric:tabular-nums}
.wave-metric span{font-size:clamp(12px,2.9cqw,15px);color:#a7bed0}
.wave-metric b{font-size:clamp(20px,5.7cqw,32px);line-height:1.2}
.wave-metric.bad{border-color:#c24b58;color:#ff9198;background:#442631}
.feature{position:relative;overflow:hidden}
.feature::after{content:"";position:absolute;left:0;bottom:0;height:2px;width:var(--level);background:var(--feature-color,#dfc27b)}
.feature.bad::after{background:#ff7784}
.wave-chart{height:auto;min-height:126px}
.wave-chart .panel-heading{min-height:38px;padding:0 12px}
.wave-chart .btn{padding:5px 8px}
.wave-chart .chart-body{display:grid;grid-template-columns:minmax(0,1fr) auto;grid-template-rows:minmax(0,1fr);gap:10px}
.trend-plot{display:grid;grid-template-columns:auto minmax(0,1fr);grid-template-rows:minmax(0,1fr) auto;gap:8px;padding-top:7px;font-size:11px;color:#91acbf}
.trend-plot svg{overflow:visible}
.trend-scale,.trend-time{display:flex;justify-content:space-between}
.trend-scale{flex-direction:column;margin:-7px 0;line-height:14px}
.trend-time{grid-column:2}
.wave-chart-legend{align-self:start;display:flex;flex-direction:column;gap:3px;list-style:none;margin:0;padding:6px 8px;max-height:100%;overflow-y:auto;box-sizing:border-box;background:rgba(9,24,38,.86);border:1px solid #294357;border-radius:5px;color:#b7ccdc;font-size:11px;line-height:14px}
.wave-chart-legend li{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.wave-chart-swatch{width:16px;height:2px;border-radius:1px;flex-shrink:0}
.wave-app .file-info{flex-wrap:wrap;row-gap:2px;white-space:normal}
.wave-app .footer-actions{flex-shrink:0}
.file-info .offline{color:#ffb278}
.wave-message{white-space:normal;color:#b7d6e9;overflow-wrap:anywhere}
.wave-calibration{width:min(1050px,95vw)}
.wave-calibration-body{display:flex;align-items:center;justify-content:center;min-height:120px;padding:10px 16px;background:#040c13;overflow:auto}
.wave-calibration-frame{position:relative;flex:none}
.video-stage{container-type:size}
.fit-preview{container-type:size;height:min(30vh,260px);display:grid;grid-template-columns:100%;place-items:center;background:#071824;border-radius:6px;overflow:hidden}
.scope-fit{width:100cqw;height:100cqh}
.wave-empty{padding:40px;color:#9ab5c9}
.wave-calibration-tools{padding:10px 16px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.wave-calibration-tools input{flex:1;min-width:100px}
.wave-modal-message{padding:8px 20px;color:#ffc67c;font-size:12px}
@media(max-height:880px){
  .wave-right{gap:8px}
  .wave-verdict{padding:8px 12px}
  .wave-metrics .panel-heading{min-height:32px}
  .wave-metric-grid{padding:7px 10px;gap:6px}
  .wave-chart-legend{gap:2px;padding:4px 6px}
}
@container (max-width:395px){
  .wave-metric-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .wave-metric-grid .wave-metric{padding:5px 6px;flex-direction:row;align-items:center;justify-content:space-between;gap:2px}
  .wave-metric-grid b{font-size:15px}
}
@container (max-width:345px){
  .wave-metric-grid{padding-inline:6px;gap:4px}
  .wave-metric-grid .wave-metric{flex-wrap:wrap}
  .wave-verdict .data-label{font-size:12px}
}
@media(max-width:1030px){
  .wave-app .app-header{grid-template-columns:auto 1fr auto;gap:12px}
  .wave-app .app-title{text-align:center;font-size:16px}
}
@media(max-width:905px){
  .wave-app .role-switch span{max-width:80px}
  .wave-app .app-title{letter-spacing:0}
}
@media(max-width:980px){
  .wave-app .app-title{font-size:16px}
  .wave-app .header-actions{gap:4px}
  .wave-app .header-actions .btn,.wave-app .heading-actions .btn{padding:6px 8px}
  .video-panel .panel-heading{padding-inline:8px;gap:6px}
  .video-panel .heading-actions{gap:5px}
}
</style>

<style scoped>
.raw-readings{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:4px 12px;font-variant-numeric:tabular-nums}
.raw-readings .active{color:#ffcb75}
</style>
