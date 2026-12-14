<script setup lang="ts">
import RecordingTools from './components/RecordingTools.vue'
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { REGION_COLORS as colors } from './utils/waveform-colors.mjs'
import OperationHistory from './components/OperationHistory.vue'
import { loginSupervisor, saveSupervisorPassword } from './services/user-management'
import { loadAlgorithms, type Algorithm } from './services/waveform-video'
import AdminAccessDialog from './components/AdminAccessDialog.vue'
import ConfirmLogoutDialog from './components/ConfirmLogoutDialog.vue'
import WaveformCalibrationOverlay from './components/WaveformCalibrationOverlay.vue'
import { rawScenarios, type RawScenario } from './services/raw-signal'
import { useWaveformVideoStream } from './composables/useWaveformVideoStream'
import { defaultLayout, validateLayout, withBaseline, rectangles, type WaveLayout } from './utils/waveform-layout.mjs'
import { loadWaveProfile, loadWaveDefaults, saveWaveProfile, exportWaveArchive, importWaveArchive, type WaveProfile, type WaveSettings, type WaveDefaults } from './services/waveform-video'
import { loadUserStatus, setupAdministrator, loginAdministrator, logoutAdministrator } from './services/user-management'
import { publicVideoSource, adminVideoSource, saveVideoSource, inspectRecording, type RecordingInfo, cameraSnapshot, DEFAULT_VIDEO_SOURCE, type VideoSourceSettings, type VideoSourceStatus, type AutoCalibration } from './services/video-source'
import brandIconUrl from './assets/brand-icon.ico?url'

const token=ref('')
const supervisor=ref(false), canLoginSupervisor=ref(false), operationsOpen=ref(false)
const supervisorPassword=ref(''), supervisorRepeat=ref('')
const algorithms=ref<Algorithm[]>([])
const isAdmin=computed(()=>!!token.value && !supervisor.value)
const d=useWaveformVideoStream(()=>isAdmin.value?token.value:undefined)
const scenarios=ref<RawScenario[]>([])
const csvFile=ref<File|null>(null)
const recordingInfo=ref<RecordingInfo|null>(null)
const previewError=ref('')
const requestedPart=ref<string>()
let beforeRecording:Partial<VideoSourceSettings>|null=null
const selectedRecording=computed(()=>/\.zwraw$|^metadata\.json$/i.test(csvFile.value?.name??''))
const physicalChannels=['X1','Y1','X2','Y2'] as const
const mappingChanged=computed(()=>{
  const mapping=recordingInfo.value?.mapping
  const draft=sourceDraft.value
  return !mapping||mapping.scan_channel!==draft.scan_channel||mapping.beam_channel!==draft.beam_channel
    ||mapping.ttlb_channel!==draft.ttlb_channel
})
const {status,result,acquisition,error,records,renderedFrame,sourceFrameRate,currentTime,duration,isLive,videoWidth,videoHeight,isPlaying,hasSession,isDetecting}=d
const profile=ref<WaveProfile|null>(null)
const draft=ref<WaveProfile|null>(null)
const defaults=ref<WaveDefaults|null>(null)
const usingDefaults=ref(false)
const source=ref<VideoSourceStatus>({kind:'file',usb_index:0})
const sourceDraft=ref<VideoSourceSettings>({...DEFAULT_VIDEO_SOURCE})
const configured=ref(false)
const loginOpen=ref(false), loginBusy=ref(false), loginError=ref('')
const logoutConfirmOpen=ref(false)
const busy=ref(false), message=ref('')
const modal=ref<'calibration'|'settings'|null>(null)
const tab=ref<'source'|'detector'|'access'>('source')
const snapshot=ref('')
const snapshotTime=ref(0), snapshotDuration=ref(0)
const layout=ref<WaveLayout|null>(null)
const suggestion=ref<AutoCalibration|null>(null)
const heightAnchor=ref<[number,number]|null>(null)
const chartMode=ref<'entropy'|'symmetry'>('entropy')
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
let off: (()=>void)|undefined
const deviceChannels=['X1','Y1','X2','Y2'] as const
const hardwareRanges=[.002,.005,.01,.02,.05,.1,.2,.5,1,2,5,10]
const isWaveLive=computed(()=>['live_demo','hantek'].includes(source.value.kind))
const sourceLabel=computed(()=>({live_demo:'实时模拟',hantek:'HT6004BX',file:'本地视频',rtsp:'RTSP 摄像头',usb:'USB 摄像头',demo:'模拟数据',csv:'SCAN/BEAM 数据'}[source.value.kind]))
const sourceIsLive=computed(()=>isWaveLive.value||source.value.kind==='rtsp'||source.value.kind==='usb')
const openSourceLabel=computed(()=>isWaveLive.value?'连接采集源':sourceIsLive.value?'连接摄像头':source.value.kind==='file'?'打开视频':'打开数据')
const rawSourceDraft=computed(()=>['demo','csv','live_demo','hantek'].includes(sourceDraft.value.kind))
const frozen=computed(()=>isWaveLive.value&&hasSession.value&&!isPlaying.value&&isDetecting.value)
const state=computed(()=>status.value==='error'?'ERROR':status.value==='connecting'?'连接中':frozen.value?'已冻结':result.value?.status??'--')
const reason=computed(()=>{
  const r=result.value
  if(frozen.value)return acquisition.value?.offline?'采集断开，正在重连':'仅冻结画面，后台检测继续'
  if(!r) return profile.value?.layout?'等待检测':'请开发者完成七区域标定'
  const parts=[]
  if(r.reason==='ACQUISITION_OFFLINE') return '采集断开，正在重连'
  if(r.reason==='ACQUISITION_WAITING') return '等待新的采集块'
  if(r.reason==='ACQUISITION_FILLING') return '正在填充形态窗口'
  if(r.reason==='ACQUISITION_GAP') return '采样中断，已重置连续计时'
  if(r.reason==='NO_DECISION_RULE') parts.push('未启用参与判定的算法')
  if(r.reason==='ALGORITHM_ERROR') parts.push('检测算法执行失败，结果不可用')
  if(r.reason==='INPUT_UNAVAILABLE') parts.push('判定所需输入缺失')
  if(r.reason==='INVALID_TRACE') parts.push('未识别到完整波形')
  if(r.reason==='ACQUISITION_CONTINUITY_UNVERIFIED') parts.push('采集窗口连续性未验证，仅显示分区指标')
  if(r.baseline_bad) parts.push('基线越过区域7警戒线')
  if(r.reason==='HEIGHT_UNAVAILABLE') parts.push('无法稳定定位顶部或基线，请检查波形和显示量程')
  if(r.reason==='REFERENCE_REQUIRED') parts.push(r.role_detection?'未建立正常轮廓参考':'未标定正常熵值范围')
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
  return parts.join('；') || (r.status==='WARMUP'?'正在确认连续状态':r.status==='OK'?'波形正常':r.status==='NG'?'等待恢复':'')
})
const pairs=['1–2','3–4','5–6']
const pairLabel=(pair:string)=>'区域'+pair.replace(/[–-]/g,'–区域')
const timeLabel=(v:number)=>v.toFixed(1)+' s'
const fmt=(v:number|null|undefined,digits=3)=>v==null?'--':v.toFixed(digits)
const traceGrades = { high: '高', medium: '中', low: '低' }
const percent=(v:number|null|undefined)=>v==null?'--':(100*v).toFixed(1)+'%'
const copy=<T,>(v:T):T=>JSON.parse(JSON.stringify(v)) as T
const progress=computed(()=>100*(seekDraft.value??currentTime.value)/Math.max(.01,duration.value))
// 图例与曲线共用同一组标签/颜色，切换指标时同步更新。
const chartSeries=computed(()=>chartMode.value==='entropy'
  ? colors.map((color,i)=>({label:`区域${i+1}`,color}))
  : pairs.map((pair,i)=>({label:pairLabel(pair),color:colors[i]})))
const chartPaths=computed(()=>{
  const h=result.value?.history??[]
  const end=result.value?.time_s??0
  return chartSeries.value.map((_,i)=>{
    let path='',last=false
    for(const p of h){
      const v=p[chartMode.value][i]
      if(v==null){last=false;continue}
      const x=32+470*Math.max(0,Math.min(1,(p.time_s-end+5)/5))
      const y=90-78*v
      path+=(last?'L':'M')+x.toFixed(1)+' '+y.toFixed(1)+' '
      last=true
    }
    return path
  })
})
async function refresh(){
  try{
    const [p,s,u,items]=await Promise.all([loadWaveProfile(),publicVideoSource(),loadUserStatus(),loadAlgorithms()])
    algorithms.value=items
    profile.value=p;source.value=s;configured.value=u.admin_configured
    message.value=''
  }catch{message.value='Python 后端尚未就绪，请重试连接'}
}
async function reconnect(){
  try{await window.desktop.backend.retry();await refresh()}catch{message.value='重连失败，请查看启动日志'}
}
async function switchRole(){
  if(busy.value||loginBusy.value)return
  if(token.value){
    logoutConfirmOpen.value=true
  }else{
    loginError.value='';loginOpen.value=true
    try{
      const u=await loadUserStatus()
      configured.value=u.admin_configured
      canLoginSupervisor.value=u.supervisor_configured
    }catch{}
  }
}
async function confirmLogout(){
  if(!logoutConfirmOpen.value||!token.value)return
  logoutConfirmOpen.value=false
  loginBusy.value=true
  try{
    await logoutAdministrator(token.value)
    clearIdentity()
    closeModal()
    if(isDetecting.value&&!isPlaying.value)d.play()
  }catch{message.value='退出失败，请检查连接并重试'}
  finally{loginBusy.value=false}
}
function clearIdentity(){
  token.value='';supervisor.value=false;operationsOpen.value=false
  loginOpen.value=false;logoutConfirmOpen.value=false
  sourceDraft.value={...DEFAULT_VIDEO_SOURCE};csvFile.value=null
}
async function authorize(password:string,asSupervisor=false){
  loginBusy.value=true;loginError.value=''
  try{
    if(asSupervisor){
      token.value=(await loginSupervisor(password)).access_token
    }else{
      const r=configured.value?await loginAdministrator(password):await setupAdministrator(password)
      token.value=r.admin_token
    }
    supervisor.value=asSupervisor;configured.value=true;loginOpen.value=false
  }catch{loginError.value='登录失败，请检查岗位、密码或后端连接'}
  finally{loginBusy.value=false}
}
async function saveAccess(){
  if(!isAdmin.value||busy.value)return
  if(supervisorPassword.value.length<8||supervisorPassword.value!==supervisorRepeat.value){
    message.value='请两次输入相同的主管密码，至少 8 位';return
  }
  busy.value=true
  try{
    await saveSupervisorPassword(token.value,supervisorPassword.value)
    canLoginSupervisor.value=true;closeModal();message.value='主管密码已保存'
  }catch{message.value='主管密码保存失败，请确保与开发者密码不同'}
  finally{busy.value=false}
}
async function openVideo(detect=false){
  if(busy.value||supervisor.value||(!detect&&!isAdmin.value))return
  message.value=''
  if(!profile.value?.layout){
    if(isAdmin.value) await openCalibration()
    else message.value='请开发者先完成七区域标定'
    return
  }
  await d.open(0,true,detect)
}
async function runDetection(){
  if(busy.value||supervisor.value)return
  if(!hasSession.value){await openVideo(true);return}
  busy.value=true
  try{await d.startDetection();if(!isPlaying.value)d.play()}catch{message.value='启动检测失败'}
  finally{busy.value=false}
}
async function stopDetection(){
  if(supervisor.value||busy.value)return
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
  resumeModal=isPlaying.value;d.pause();modal.value=name;message.value=''
}
function closeModal(resume=true){
  snapshotVersion++;modal.value=null;draft.value=null;layout.value=null;snapshot.value=''
  suggestion.value=null;heightAnchor.value=null
  csvFile.value=null;recordingInfo.value=null;previewError.value='';beforeRecording=null
  supervisorPassword.value='';supervisorRepeat.value=''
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
    const s=await cameraSnapshot(token.value,snapshotTime.value)
    if(v!==snapshotVersion||modal.value!=='calibration')return
    suggestion.value=s.auto_calibration
    snapshot.value='data:image/jpeg;base64,'+s.jpeg_base64
    snapshotTime.value=s.time_s;snapshotDuration.value=s.duration_s
    if(!layout.value||layout.value.width!==s.width||layout.value.height!==s.height){
      const l=profile.value?.layout
      if(l&&l.width===s.width&&l.height===s.height){
        layout.value=withBaseline(copy(l))
        heightAnchor.value=copy(profile.value?.settings.height_anchor??null)
      }else{
        layout.value=withBaseline(defaultLayout(s.width,s.height))
        heightAnchor.value=null
        useAutoLayout()
      }
    }
  }catch{
    if(v===snapshotVersion){
      suggestion.value=null;snapshot.value=''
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
  message.value='已按当前画面定框。检测时跟随高度，区域7固定。请核对后保存。'
}
function resetLayout(){
  if(layout.value)layout.value=withBaseline(defaultLayout(layout.value.width,layout.value.height))
  heightAnchor.value=null
  message.value='已恢复固定框，可拖动调整。'
}
async function applyCalibration(){
  if(!token.value||!profile.value||!layout.value||!validateLayout(layout.value)||busy.value)return
  const p=copy(profile.value)
  if(!p.layout || JSON.stringify(rectangles(p.layout))!==JSON.stringify(rectangles(layout.value))
      || JSON.stringify(p.layout.baseline)!==JSON.stringify(layout.value.baseline)
      || JSON.stringify(p.settings.height_anchor)!==JSON.stringify(heightAnchor.value)){
    p.settings.entropy_ranges=[];p.settings.role_reference=[]
  }
  if(!layout.value.baseline || !window.confirm('请确认当前画面为正常波形，7 号框紧贴基线下方且框内没有绿色波形。'))return
  p.layout=copy(layout.value)
  p.settings.height_anchor=copy(heightAnchor.value)
  const t=snapshotTime.value
  busy.value=true
  try{
    profile.value=await saveWaveProfile(p,token.value)
    closeModal(false);d.invalidate()
    await d.open(sourceIsLive.value?0:t,true,false)
    message.value=result.value?.reason==='ACQUISITION_CONTINUITY_UNVERIFIED'||source.value.notice?.includes('连续性')?'标定已保存，当前采集数据仅供复核':(p.settings.role_detection?p.settings.role_reference.length:p.settings.entropy_ranges.length)?'标定已保存':'标定已保存，请用已确认正常的数据建立正常参考'
  }catch{message.value='标定保存失败'}
  finally{busy.value=false}
}
async function openSettings(){
  if(!isAdmin.value||busy.value||modal.value)return
  beginModal('settings')
  tab.value='source'
  try{
    const [p,s,preset,catalog]=await Promise.all([loadWaveProfile(),adminVideoSource(token.value),loadWaveDefaults(),loadAlgorithms()])
    if(modal.value!=='settings'||!token.value)return
    algorithms.value=catalog
    draft.value=copy(p)
    for(const a of catalog) draft.value.settings.algorithm_modes[a.key]??=(a.key==='baseline'&&!draft.value.layout?.baseline?'off':a.default)
    sourceDraft.value=s;csvFile.value=null
    defaults.value=preset;usingDefaults.value=false
    scenarios.value=await rawScenarios()
  }catch{message.value='读取设置失败'}
}
async function browse(){
  const path=await window.desktop.system.selectVideoFile(token.value)
  if(path&&isAdmin.value)sourceDraft.value.file_path=path
}
function displayRanges(s:VideoSourceSettings){
  const {scan_min,scan_max,beam_min,beam_max}=s
  return {scan_min,scan_max,beam_min,beam_max}
}
function resetDisplayRanges(){
  Object.assign(sourceDraft.value,displayRanges(DEFAULT_VIDEO_SOURCE))
}
async function selectDataFile(event:Event){
  const file=(event.target as HTMLInputElement).files?.[0]??null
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
    const {scan_channel,beam_channel,ttlb_channel,recording_start_s}=sourceDraft.value
    beforeRecording={scan_channel,beam_channel,ttlb_channel,recording_start_s,...displayRanges(sourceDraft.value)}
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
    // 旧分段的起点不能使新选择的短分段无法打开。
    if(draft.recording_start_s>=info.duration_s)draft.recording_start_s=0
  }catch(e){
    if(csvFile.value===file)previewError.value='无法匹配录制信息，请核对文件。'+String(e)
  }finally{busy.value=false}
}
async function applySource(){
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
      message.value='正在导入数据，请稍候…'
      // 原生录制只传本机路径；CSV仍保留有界文本兼容，不经IPC复制大文件。
      csvPath=window.desktop.system.getPathForFile?.(file)||undefined
      if(!csvPath){
        if(isRecording)throw new Error('请在桌面软件中选择 ZWRAW 录制文件')
        if(file.size>12_000_000)throw new Error('无法获取本机文件，请在桌面软件中重新选择 CSV')
        csv=await file.text()
      }
    }
    const part=isRecording&&recordingInfo.value?.parts.length?recordingInfo.value.part:undefined
    const r=await saveVideoSource({...sourceDraft.value},token.value,csv,csvPath,part,isRecording&&mappingChanged.value)
    source.value=await publicVideoSource()
    profile.value=await loadWaveProfile()
    d.invalidate();closeModal(false);message.value=r.reference_invalidated?'数据来源已保存，请核对区域并重新建立正常参考':'数据来源已保存'
  }catch(e){message.value='数据来源保存失败：'+String(e)}
  finally{busy.value=false}
}
function enableRanges(e:Event){
  if(!draft.value)return
  draft.value.settings.entropy_ranges=(e.target as HTMLInputElement).checked
    ?Array.from({length:6},()=>[0,1] as [number,number]):[]
}
function useSimulationDefaults(){
  if(!defaults.value||source.value.kind!=='csv'||sourceDraft.value.kind!=='csv'||csvFile.value){
    message.value='请先在数据来源中导入并保存模拟 CSV';return
  }
  if(sourceDraft.value.raw_collector){message.value='采集片段连续性未验证，请先核实，不能直接套用模拟正常参考';return}
  draft.value=copy(defaults.value.profile)
  for(const a of algorithms.value) draft.value.settings.algorithm_modes[a.key]??=(a.key==='baseline'&&!draft.value.layout?.baseline?'off':a.default)
  usingDefaults.value=true
  message.value=defaults.value.notice+' 点击保存后生效。'
}
function useNormalSamples(){
  if(!draft.value)return
  if(usingDefaults.value){message.value='请先保存模拟默认值，再播放正常数据重新采样';return}
  if(!profile.value||!samePreprocessing(draft.value.settings,profile.value.settings)){
    message.value='波形提取参数已变更，请先保存并重新采集正常样本';return
  }
  const observations=records.value.filter(x=>x.signal?.geometry_updated!==false)
  const last=observations.at(-1)
  if(last?.reason==='ACQUISITION_CONTINUITY_UNVERIFIED'){message.value='该采集片段连续性未验证，暂不用于建立正常参考';return}
  if(!last||!isDetecting.value){message.value='请先播放已确认正常的数据并开始检测';return}
  if(source.value.kind==='hantek'||last.acquisition?.quality){message.value='当前采集质量不支持建立参考';return}
  const recent=observations.filter(x=>x.time_s>=last.time_s-5&&x.time_s<=last.time_s
    && !x.acquisition?.quality && x.acquisition?.gaps===last.acquisition?.gaps)
  if(recent.length<20||last.time_s-(recent[0]?.time_s??last.time_s)<1||recent.some(x=>!x.role_features||x.role_features.coverage.some(v=>v<.6))){
    message.value='需要最近至少 20 帧且跨越 1 秒的有效波形数据';return
  }
  if(recent.some(x=>x.baseline_bad)){message.value='近期波形越过区域7，不能建立正常参考';return}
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
  const t=currentTime.value,detect=isDetecting.value,resume=resumeModal,opened=hasSession.value
  busy.value=true
  try{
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
    if(opened&&profile.value.layout)await d.open(sourceIsLive.value?0:t,resume,detect)
    message.value=changed?'提取参数已保存，请重新建立正常参考':'检测参数已保存'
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
      if(!window.confirm('导入将替换七区域标定和检测参数，确定继续？'))return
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
function esc(e:KeyboardEvent){if(e.key==='Escape'&&!busy.value){if(operationsOpen.value)operationsOpen.value=false;else if(logoutConfirmOpen.value)logoutConfirmOpen.value=false;else if(loginOpen.value)loginOpen.value=false;else if(modal.value)closeModal()}}
const advanced: {key:keyof Pick<WaveSettings,'min_pixels'|'max_fill'|'grid_size'|'hue_min'|'hue_max'|'saturation_min'|'value_min'|'green_margin'>;label:string;min:number;max:number;step:number}[]=[
  {key:'min_pixels',label:'最少波形像素',min:1,max:100000,step:1},
  {key:'max_fill',label:'最大前景占比',min:.01,max:.99,step:.01},
  {key:'grid_size',label:'熵网格边长',min:2,max:8,step:1},
  {key:'hue_min',label:'色相下限',min:0,max:179,step:1},
  {key:'hue_max',label:'色相上限',min:0,max:179,step:1},
  {key:'saturation_min',label:'饱和度下限',min:0,max:255,step:1},
  {key:'value_min',label:'亮度下限',min:0,max:255,step:1},
  {key:'green_margin',label:'绿色优势',min:0,max:255,step:1}
]
onMounted(()=>{
  workspaceObserver=new ResizeObserver(entries=>{workspaceWidth.value=entries[0].contentRect.width})
  if(workspace.value)workspaceObserver.observe(workspace.value)
  void refresh()
  off=window.desktop.backend.onStatus(s=>{
    if(s==='ready'){clearIdentity();closeModal(false);d.invalidate();void refresh()}
    if(s==='offline'||s==='failed'){clearIdentity();closeModal(false);d.invalidate();message.value='Python 后端已断开'}
  })
  window.addEventListener('keydown',esc)
})
onBeforeUnmount(()=>{workspaceObserver?.disconnect();off?.();window.removeEventListener('keydown',esc)})
</script>

<template>
  <div class="zebo-app wave-app">
    <header class="app-header">
      <div class="brand"><div class="brand-icon"><img :src="brandIconUrl" alt=""/></div><div class="brand-name">ZeboVision</div></div>
      <div class="app-title">注入机波形检测系统</div>
      <div class="header-actions">
        <button v-if="token" class="btn btn-muted" @click="operationsOpen=true">操作记录</button>
        <button class="role-switch" :disabled="busy||loginBusy" @click="switchRole" :aria-label="token?'退出当前岗位':'切换岗位'"><svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 21v-2a8 8 0 0 1 16 0v2"/></svg><span>{{isAdmin?'开发者':supervisor?'主管':'晶圆生产员'}}</span></button>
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
        <div class="panel-heading"><span class="panel-title">检测画面</span><div class="heading-actions">
          <RecordingTools v-if="isAdmin" :token="token" :session="hasSession?d.currentSession():null" :live="isWaveLive"/>
          <button v-if="isAdmin" class="btn btn-muted" :disabled="busy" @click="openCalibration">区域标定</button>
          <button v-if="isAdmin" class="btn btn-muted video-open-icon" :title="openSourceLabel" :aria-label="openSourceLabel" :disabled="busy||status==='connecting'" @click="openVideo()"><svg v-if="!sourceIsLive" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 8V6a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v3"/><path d="M3 9h19l-3 11H5Z"/></svg><svg v-else viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M20 7v5h-5M4 17v-5h5M5.7 9a7 7 0 0 1 12.1-2L20 12M4 12l2.2 5a7 7 0 0 0 12.1-2"/></svg></button>
        </div></div>
        <div class="video-stage">
          <img v-if="renderedFrame" class="video-element" :src="renderedFrame" alt="波形检测画面"/>
          <div v-if="error" class="video-error"><span>{{error}}</span><button class="btn btn-muted" @click="reconnect">重试后端连接</button></div>
          <span v-else-if="!renderedFrame" class="data-label">{{profile?.layout?'打开数据或连接摄像头':'请先完成七区域标定'}}</span>
        </div>
        <div v-if="isAdmin" class="video-footer">
          <input v-if="!isLive" class="progress-range" type="range" min="0" :max="duration||1" step=".01" :value="seekDraft??currentTime" :style="{'--progress':progress+'%'}" :disabled="!hasSession||!duration" @input="inputSeek" @change="commitSeek"/>
          <div class="playback"><div class="playback-left">
            <button v-if="!isLive" :disabled="!hasSession" title="后退 5 秒" @click="jump(-5)">↶</button>
            <button :disabled="!hasSession" :title="isPlaying?'暂停画面':'继续画面'" @click="togglePlay">{{isPlaying?'Ⅱ':'▶'}}</button>
            <button v-if="!isLive" :disabled="!hasSession" title="前进 5 秒" @click="jump(5)">↷</button>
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
          <div><div class="data-label">检测结果</div><div class="status-unavailable" :class="{'status-good':state==='OK','status-bad':state==='NG','status-error':state==='ERROR'}">{{state}}</div></div>
          <div><div class="data-label">异常持续时间</div><strong>{{fmt(result?.abnormal_run_s,2)}} s</strong><p class="status-description">{{reason}}</p></div>
        </section>
        <section class="panel wave-metrics">
          <div class="panel-heading"><span class="panel-title">{{profile?.settings.role_detection?'分区检测指标':'分区熵值'}}</span></div>
          <div class="wave-metric-grid">
            <div v-for="n in 6" :key="n" class="wave-metric" :class="{bad:result?.bad_regions.includes(n),invalid:result?.invalid_regions.includes(n)}">
              <span :style="{color:colors[n-1]}">区域{{n}}</span><b>{{profile?.settings.role_detection?fmt(result?.role_scores?.[n-1],n<=2?0:2):fmt(result?.entropy[n-1])}}<small v-if="profile?.settings.role_detection"> px</small></b>
            </div>
          </div>
          <div class="panel-heading"><span class="panel-title">镜像对称性</span></div>
          <div class="wave-metric-grid symmetry">
            <div v-for="(p,i) in pairs" :key="p" class="wave-metric" :class="{bad:result?.bad_pairs.includes(p.replace('–','-'))}">
              <span>{{pairLabel(p)}}</span><b>{{percent(result?.symmetry[i])}}</b>
            </div>
          </div>
          <div class="panel-heading"><span class="panel-title">区域7</span></div>
          <div class="wave-metric-grid">
            <div class="wave-metric" style="grid-column:span 2" :class="{bad:result?.baseline_bad,invalid:result?.invalid_regions.includes(7)}">
              <span>{{!profile?.layout?.baseline?'未标定':result?.algorithms&&!result.algorithms.baseline?'已停用':result?.algorithms?.baseline?.mode==='observe'?'仅观察':result?.baseline_pixels==null?'未检测':result.baseline_bad?'基线越界':'未越界'}}</span>
              <b>{{result?.baseline_pixels ?? '--'}} px</b>
            </div>
          </div>
          <div v-if="acquisition&&isAdmin" class="algorithm-note">
            <div>实际采样 {{acquisition.sample_rate?.toLocaleString()??'—'}} Sa/s · 排队 {{acquisition.queued}}/{{acquisition.capacity}}</div>
            <div>接收到判定 {{fmt(acquisition.processing_ms,1)}} ms · 丢块 {{acquisition.dropped}} · 重连 {{acquisition.restarts}}</div>
          </div>
          <div v-if="result?.algorithms" class="algorithm-note">
            <template v-for="a in algorithms" :key="a.key">
              <div v-if="(!a.requires.includes('signal')||result.signal)&&(result.algorithms[a.key]?.mode!=='decide'||result.algorithms[a.key]?.reason==='ALGORITHM_ERROR')">
                {{a.title}} · {{!result.algorithms[a.key]?'已停用':result.algorithms[a.key].reason==='ALGORITHM_ERROR'?'执行失败':result.algorithms[a.key].triggered?'观察命中':'仅观察'}}
              </div>
            </template>
          </div>
          <div v-if="result?.signal&&!['disabled','error'].includes(result.signal.trace_state)" class="trace-diagnostic" :class="{candidate: result.signal.trace_state==='candidate'}">
            <div class="trace-label">
              <span>多轨迹辅助诊断</span>
              <strong v-if="result.signal.trace_state==='candidate'">
                {{result.signal.trace_groups}} 组中心 · 分组置信度{{result.signal.trace_confidence && traceGrades[result.signal.trace_confidence]}}
              </strong>
              <strong v-else>{{result.signal.trace_state==='insufficient'?'证据不足':'未见多轨迹特征'}}</strong>
            </div>
            <div>{{fmt(result.signal.trace_begin_s,2)}}–{{fmt(result.signal.trace_end_s,2)}} s · {{result.signal.trace_count}} 条可比轮廓</div>
            <template v-if="result.signal.trace_state==='candidate'">
              <div>切换 {{result.signal.trace_switches}} 次 · 全部分组在 {{result.signal.trace_repeats}}/3 段中复现</div>
              <div class="trace-row">
                <span>中心 {{result.reason==='ACQUISITION_CONTINUITY_UNVERIFIED'?'V':source.kind==='demo'?'a.u.':'（原单位）'}}</span>
                <span>占比</span><span>与前组间距</span>
              </div>
              <div v-for="(center,i) in result.signal.trace_centers" :key="i" class="trace-row">
                <span>{{fmt(center)}}</span><span>{{percent(result.signal.trace_shares?.[i])}}</span>
                <span>{{i ? fmt(result.signal.trace_gaps?.[i-1]) : '—'}}</span>
              </div>
              <div>仅反映分组稳定性，待复核，不触发报警</div>
            </template>
          </div>
          <details v-if="result?.signal" class="signal-summary">
            <summary>原始采样 · 有效 {{result.signal.valid.toLocaleString()}} / {{result.signal.samples.toLocaleString()}}</summary>
            <div>起始序号 {{result.signal.start_index.toLocaleString()}} · 视野外 {{result.signal.outside.toLocaleString()}}</div>
            <div>涉及触发窗 {{result.signal.triggers ?? '无索引'}} · 触及量程 {{result.signal.rail_samples ?? '未知'}}</div>
            <div>SCAN 周期估计 {{result.signal.period_s == null ? '证据不足' : fmt(result.signal.period_s*1000,4)+' ms'}}</div>
            <div>形态窗峰值命中 {{result.signal.peak_hits.toLocaleString()}} 次{{result.signal.geometry_updated?'':' · 末窗保持'}}</div>
          </details>
        </section>
        <section class="panel chart-panel wave-chart">
          <div class="panel-heading"><span class="panel-title">指标趋势</span><div class="heading-actions">
            <button class="btn" :class="{'btn-primary':chartMode==='entropy'}" @click="chartMode='entropy'">熵值</button>
            <button class="btn" :class="{'btn-primary':chartMode==='symmetry'}" @click="chartMode='symmetry'">对称性</button>
          </div></div>
          <div class="chart-body">
            <svg viewBox="0 0 520 110" preserveAspectRatio="none" role="img" aria-label="最近五秒的指标趋势">
              <path d="M32 12H502 M32 51H502 M32 90H502" class="chart-grid"/>
              <text x="6" y="15">1.0</text><text x="6" y="54">0.5</text><text x="6" y="93">0.0</text>
              <text x="32" y="105">-5 s</text><text x="475" y="105">当前</text>
              <path v-for="(p,i) in chartPaths" :key="i" :d="p" fill="none" :stroke="chartSeries[i].color" stroke-width="1.6" vector-effect="non-scaling-stroke"/>
            </svg>
            <ul class="wave-chart-legend" :aria-label="chartMode==='entropy'?'熵值曲线图例':'对称性曲线图例'">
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
      <div class="file-info"><strong>{{sourceLabel}}</strong><span v-if="source.notice">{{source.notice}}</span><span v-if="acquisition?.offline" role="alert">采集断开，正在重连</span><span v-if="videoWidth">{{videoWidth}} × {{videoHeight}} · {{sourceFrameRate.toFixed(1)}} FPS</span><span v-if="message" class="wave-message" role="status">{{message}}</span></div>
      <div class="footer-actions">
        <button v-if="!supervisor" class="btn btn-primary" :disabled="busy||isDetecting||status==='connecting'" @click="runDetection">开始检测</button>
        <button v-if="!supervisor" class="btn btn-danger" :disabled="busy||!isDetecting" @click="stopDetection">停止检测</button>
        <button v-if="isAdmin" class="btn btn-muted" :disabled="!records.length" @click="d.exportCSV">导出结果</button>
      </div>
    </footer>
    <OperationHistory v-if="operationsOpen&&token" :token="token" @close="operationsOpen=false"/>
    <ConfirmLogoutDialog v-if="logoutConfirmOpen&&token" @cancel="logoutConfirmOpen=false" @confirm="confirmLogout"/>
    <AdminAccessDialog v-if="loginOpen" :supervisor="canLoginSupervisor" :configured="configured" :busy="loginBusy" :error="loginError" @cancel="loginOpen=false" @submit="authorize"/>
    <div v-if="modal==='calibration'&&isAdmin" class="modal-mask">
      <section class="calibration-modal wave-calibration" role="dialog" aria-modal="true" aria-label="七区域标定">
        <div class="modal-header"><h2>七区域标定</h2><button class="modal-close" :disabled="busy" @click="closeModal()">×</button></div>
        <div class="wave-calibration-body">
          <div v-if="snapshot&&layout" class="wave-calibration-frame" :style="{aspectRatio:layout.width+'/'+layout.height,width:'min(100%, calc((100vh - 280px) * '+(layout.width/layout.height)+'))'}">
            <img :src="snapshot" alt="原始标定画面"/>
            <WaveformCalibrationOverlay :model-value="layout" :readonly="busy" @update:model-value="layout=$event"/>
          </div>
          <div v-else class="wave-empty">尚未获取标定画面</div>
        </div>
        <div class="wave-calibration-tools">
          <span class="data-label">1–6 联动拖拽；7 独立拖动和缩放，框的上边缘紧贴正常基线下方</span>
          <input v-if="!sourceIsLive" v-model.number="snapshotTime" type="range" min="0" :max="snapshotDuration||1" step=".01" :disabled="busy||!snapshotDuration" @change="getSnapshot"/>
          <button class="btn btn-muted" :disabled="busy" @click="getSnapshot">刷新画面</button>
        </div>
        <div v-if="message" class="wave-modal-message">{{message}}</div>
        <div class="modal-footer">
          <span>{{heightAnchor?'高度跟随 · 区域7固定':'固定标定'}} · 可手动微调</span>
          <div>
            <button class="btn btn-muted" :disabled="busy||!snapshot" @click="useAutoLayout">自动标定</button>
            <button class="btn btn-muted" :disabled="busy||!layout" @click="resetLayout">重置</button>
            <button class="btn btn-primary" :disabled="busy||!layout||!snapshot" @click="applyCalibration">保存标定</button>
          </div>
        </div>
      </section>
    </div>
    <div v-if="modal==='settings'&&isAdmin" class="modal-mask">
      <section class="calibration-modal wave-settings" role="dialog" aria-modal="true" aria-label="系统设置">
        <div class="modal-header"><h2>系统设置</h2><button class="modal-close" :disabled="busy" @click="closeModal()">×</button></div>
        <div class="wave-settings-tabs"><button class="btn" :class="{'btn-primary':tab==='source'}" @click="tab='source'">数据来源</button><button class="btn" :class="{'btn-primary':tab==='detector'}" @click="tab='detector'">检测参数</button><button class="btn" :class="{'btn-primary':tab==='access'}" @click="tab='access'">岗位管理</button><span class="wave-spacer"/><button class="btn btn-muted" :disabled="busy" @click="archive('import')">导入配置</button><button class="btn btn-muted" :disabled="busy" @click="archive('export')">导出配置</button></div>
        <div v-if="tab==='source'" class="wave-settings-body">
          <label>数据来源<select v-model="sourceDraft.kind" :disabled="busy"><option value="demo">模拟 SCAN/BEAM</option><option value="live_demo">实时模拟 SCAN/BEAM</option><option value="hantek">HT6004BX 实时采集</option><option value="csv">导入数据（CSV / ZWRAW）</option><option value="file">本地视频</option><option value="rtsp">RTSP</option><option value="usb">USB 摄像头</option></select></label>
          <label v-if="sourceDraft.kind==='file'">视频文件<div class="wave-inline"><input v-model="sourceDraft.file_path" readonly/><button class="btn" @click="browse">浏览…</button></div></label>
          <label v-if="sourceDraft.kind==='rtsp'">RTSP 地址<input v-model="sourceDraft.rtsp_url" type="password" autocomplete="off"/></label>
          <label v-if="sourceDraft.kind==='usb'">设备编号<input v-model.number="sourceDraft.usb_index" type="number" min="0" max="15"/></label>
          <template v-if="sourceDraft.kind==='hantek'">
            <div class="wave-setting-grid">
              <label>采样档位 (Sa/s)<select v-model.number="sourceDraft.device_rate">
                <option v-for="rate in [50000,125000,250000,500000,1250000,2500000,5000000,12500000]" :key="rate" :value="rate">{{rate.toLocaleString()}}</option>
              </select></label>
              <label v-for="axis in (['scan_channel','beam_channel','ttlb_channel'] as const)" :key="axis">
                {{axis==='scan_channel'?'SCAN':axis==='beam_channel'?'BEAM':'TTLB 低电平有效'}}
                <select v-model="sourceDraft[axis]">
                  <option v-if="axis==='ttlb_channel'" value="">不使用</option>
                  <option v-for="(ch,i) in deviceChannels" :key="ch" :value="ch">CH{{i+1}} · {{ch}}</option>
                </select>
              </label>
              <label v-for="(ch,i) in deviceChannels" :key="ch">CH{{i+1}} (V/div)
                <select v-model.number="sourceDraft.device_ranges[i]">
                  <option v-for="(v,j) in hardwareRanges" :key="j" :value="j">{{v}}</option>
                </select>
              </label>
            </div>
            <p class="data-label">独立触发采集。每次触发单独分析，连续性未验证，总状态保持 UNKNOWN。请核对硬件量程和显示范围。</p>
          </template>
          <template v-if="sourceDraft.kind==='demo'||sourceDraft.kind==='live_demo'">
            <label>模拟场景<select v-model="sourceDraft.demo_case"><option v-for="item in scenarios" :key="item.key" :value="item.key">{{item.label}}</option></select></label>
            <div class="wave-setting-grid">
              <label>随机种子<input v-model.number="sourceDraft.demo_seed" type="number" min="0" max="2147483647"/></label>
              <label>数据时长 (s)<input v-model.number="sourceDraft.demo_duration" type="number" min="1" max="12" step="1"/></label>
              <label>采样率 (Sa/s)<input v-model.number="sourceDraft.demo_sample_rate" type="number" min="10000" max="40000" step="1000"/></label>
            </div>
            <p class="data-label">用于测试流程的模拟数值，幅度单位为 a.u.，不是设备实测数据；最多 240000 点。</p>
          </template>
          <template v-if="sourceDraft.kind==='csv'">
            <label>数据文件<input type="file" accept=".csv,.zwraw,.json,text/csv" :disabled="busy" @change="selectDataFile"/></label>
            <p class="data-label">{{sourceDraft.raw_id?'已保存导入数据；不选文件则继续使用。':'请选择文件。'}} 选择 metadata.json 后可导入整次录制或单段，也可直接选 .zwraw。保留同目录配置即可自动匹配通道。支持 CSV。</p>
            <label v-if="recordingInfo?.parts.length">录制分段
              <select :value="requestedPart" :disabled="busy" @change="previewRecording(($event.target as HTMLSelectElement).value)">
                <option value="*">整次录制（{{recordingInfo.parts.length}} 段）</option>
                <option v-for="part in recordingInfo.parts" :key="part" :value="part">{{part}}</option>
              </select>
            </label>
            <div v-if="previewError" class="wave-modal-message">
              {{previewError}}
              <button v-if="selectedRecording" class="btn btn-muted" :disabled="busy" @click="previewRecording(requestedPart,true)">手动匹配通道</button>
            </div>
            <template v-else-if="recordingInfo">
              <p class="data-label">
                {{recordingInfo.rate_hz.toLocaleString()}} Sa/s · {{recordingInfo.duration_s.toFixed(4)}} s ·
                {{!recordingInfo.mapping?'请手动核对通道':mappingChanged?'已手动修改通道':'已按录制元数据匹配通道'}}
                {{Object.keys(recordingInfo.ranges).length?' · 可在波形显示设置中调整量程':''}}
              </p>
            </template>
            <div class="wave-setting-grid">
              <label>SCAN 通道<select v-model="sourceDraft.scan_channel" :disabled="busy"><option v-for="(ch,i) in physicalChannels" :disabled="!!recordingInfo&&!recordingInfo.channels.includes(ch)" :key="ch" :value="ch">CH{{i+1}} ({{ch}})</option></select></label>
              <label>BEAM 通道<select v-model="sourceDraft.beam_channel" :disabled="busy"><option v-for="(ch,i) in physicalChannels" :disabled="!!recordingInfo&&!recordingInfo.channels.includes(ch)" :key="ch" :value="ch">CH{{i+1}} ({{ch}})</option></select></label>
              <label>ZWRAW 消隐（低于 0.2 V 有效）<select v-model="sourceDraft.ttlb_channel" :disabled="busy"><option value="">关闭</option><option v-for="(ch,i) in physicalChannels" :disabled="!!recordingInfo&&(!recordingInfo.channels.includes(ch)||recordingInfo.channels.length===2)" :key="ch" :value="ch">TTLB · CH{{i+1}}</option></select></label>
            </div>
            <p class="data-label">通道映射用于 ZWRAW 及采集 CSV，更改后需重选文件；采集数据使用 V，三列 CSV 保留输入单位。</p>
          </template>
          <details v-if="sourceDraft.kind==='csv'"><summary>ZWRAW 查看分段</summary>
            <div class="wave-setting-grid wave-recording-range">
              <label>起始时间 (s)<input v-model.number="sourceDraft.recording_start_s" type="number" min="0" max="86400" step=".1"/></label>
              <label>查看时长 (s，0 为剩余全部)<input v-model.number="sourceDraft.recording_duration_s" type="number" min="0" max="86400" step=".1"/></label>
            </div>
            <p class="data-label">按样本量折算时间，相对于整次录制或所选单段。例如起始 60 秒、时长 10 秒，查看第 60–70 秒。保存后只回放选中片段，进度从 0 开始；时长超出文件末尾时取剩余部分。已导入的文件可直接修改范围，无需重新选择或复制。CSV 不受此设置影响。</p>
          </details>
          <details v-if="rawSourceDraft"><summary>波形显示设置</summary>
            <div class="wave-setting-grid">
              <label v-if="sourceDraft.kind!=='hantek'">形态统计窗口 (s)<input v-model.number="sourceDraft.raw_window_s" type="number" min=".02" max="2" step=".02"/></label>
              <label>SCAN 下限<input v-model.number="sourceDraft.scan_min" type="number" step=".1"/></label>
              <label>SCAN 上限<input v-model.number="sourceDraft.scan_max" type="number" step=".1"/></label>
              <label>BEAM 下限<input v-model.number="sourceDraft.beam_min" type="number" step=".1"/></label>
              <label>BEAM 上限<input v-model.number="sourceDraft.beam_max" type="number" step=".1"/></label>
            </div>
            <button v-if="sourceDraft.kind==='csv'" type="button" class="btn btn-muted" :disabled="busy" @click="resetDisplayRanges">恢复默认量程</button>
            <p class="data-label">横轴 SCAN，纵轴 BEAM。量程在回放中固定；超出范围的点不显示。修改量程或窗口后请核对区域并重建正常参考。</p>
          </details>
        </div>
        <div v-else-if="tab==='access'" class="wave-settings-body">
          <p>主管可查看现场和操作记录，不能启停检测或修改配置。</p>
          <label>主管新密码<input v-model="supervisorPassword" type="password" autocomplete="new-password" maxlength="128"/></label>
          <label>再次输入<input v-model="supervisorRepeat" type="password" autocomplete="new-password" maxlength="128"/></label>
        </div>
        <div v-else-if="draft" class="wave-settings-body">
          <div class="wave-setting-grid">
            <label v-for="a in algorithms" :key="a.key">{{a.title}}
              <select v-model="draft.settings.algorithm_modes[a.key]">
                <option v-if="a.decision_allowed" value="decide">参与判定</option><option value="observe">仅观察</option><option value="off">停用</option>
              </select>
            </label>
          </div>
          <p v-if="!Object.values(draft.settings.algorithm_modes).includes('decide')">当前只显示证据，总状态将为 UNKNOWN。</p>
          <div v-if="source.kind==='csv'" class="wave-inline"><button class="btn btn-muted" :disabled="busy||!defaults" @click="useSimulationDefaults">使用模拟测试默认值</button><span class="data-label">中央隆起模拟数据 · 同时应用显示窗、量程和七区域位置</span></div>
          <div class="wave-inline"><span v-if="draft.settings.role_detection" class="data-label">{{draft.settings.role_reference.length?'已建立两侧及顶端正常参考':'尚未建立正常轮廓参考'}}</span><label v-else class="wave-check"><input type="checkbox" :checked="draft.settings.entropy_ranges.length===6" @change="enableRanges"/>已设定正常熵值范围</label><span v-if="sourceDraft.kind==='hantek'||(sourceDraft.kind==='csv'&&sourceDraft.raw_collector)" class="wave-message">采集连续性未验证，不能学习参考</span><button v-else class="btn btn-muted" @click="useNormalSamples">使用最近正常样本</button></div>
          <div v-if="!draft.settings.role_detection&&draft.settings.entropy_ranges.length===6" class="wave-thresholds">
            <span>区域</span><span>熵值下限</span><span>熵值上限</span>
            <template v-for="(r,i) in draft.settings.entropy_ranges" :key="i"><b>区域{{i+1}}</b><input v-model.number="r[0]" type="number" min="0" max="1" step=".01"/><input v-model.number="r[1]" type="number" min="0" max="1" step=".01"/></template>
          </div>
          <p v-if="draft.settings.role_detection" class="data-label">1/2 判断向两边扩展；3/4 比较两侧包络；5/6 比较顶端包络；7 检测基线下移。熵和镜像对称性作为辅助指标。</p>
          <p v-else-if="!draft.settings.entropy_ranges.length" class="data-label">未设置正常范围时只输出指标，不判定 OK。</p>
          <div class="wave-setting-grid">
            <template v-if="draft.settings.role_detection">
              <label>区域1/区域2 最少扩展像素<input v-model.number="draft.settings.expansion_min_pixels" type="number" min="1" max="4194304" step="1"/></label>
              <label>区域3/区域4 侧边容差 (px)<input v-model.number="draft.settings.side_error_px" type="number" min="0" max="4096" step=".5"/></label>
              <label>区域5/区域6 顶端容差 (px)<input v-model.number="draft.settings.top_error_px" type="number" min="0" max="4096" step=".5"/></label>
            </template>
            <template v-else><label v-for="(p,i) in pairs" :key="p">{{pairLabel(p)}} 最低对称性<input v-model.number="draft.settings.symmetry_min[i]" type="number" min="0" max="1" step=".01"/></label></template>
            <label>镜像位置容差比例<input v-model.number="draft.settings.tolerance_ratio" type="number" min="0" max=".15" step=".01"/></label>
            <label>区域7 最少入侵像素<input v-model.number="draft.settings.baseline_min_pixels" type="number" min="1" max="4194304" step="1"/></label>
            <label>异常确认时间 (s)<input v-model.number="draft.settings.ng_hold_s" type="number" min="0" max="30" step=".1"/></label>
            <label>正常恢复时间 (s)<input v-model.number="draft.settings.recover_hold_s" type="number" min="0" max="30" step=".01"/></label>
          </div>
          <details><summary>波形提取参数</summary><div class="wave-setting-grid"><label v-for="a in advanced" :key="a.key">{{a.label}}<input v-model.number="draft.settings[a.key]" type="number" :min="a.min" :max="a.max" :step="a.step"/></label></div></details>
        </div>
        <div v-if="message" class="wave-modal-message">{{message}}</div>
        <div class="modal-footer"><span>仅保存当前页</span><div><button class="btn btn-muted" :disabled="busy" @click="closeModal()">取消</button><button class="btn btn-primary" :disabled="busy||(tab==='detector'&&!draft)||(tab==='source'&&sourceDraft.kind==='csv'&&!!previewError)" @click="tab==='source'?applySource():tab==='access'?saveAccess():applyDetector()">保存</button></div></div>
      </section>
    </div>
  </div>
</template>
<style scoped>
.wave-app .app-header{height:60px;padding:0 14px}
.wave-app .app-title{font-size:20px}
.wave-app .header-actions{gap:8px;-webkit-app-region:no-drag}
.wave-app .header-actions .algorithm-gear{margin-left:0}
.wave-app .workspace{column-gap:0}
.wave-panel-splitter{display:flex;align-items:center;justify-content:center;cursor:col-resize;touch-action:none;user-select:none;min-height:0;outline:none}
.wave-panel-splitter span{width:3px;height:42px;border-radius:3px;background:#36546b;transition:background .15s,box-shadow .15s}
.wave-panel-splitter:hover span,.wave-panel-splitter:focus-visible span,.wave-resizing .wave-panel-splitter span{background:#28b5fa;box-shadow:0 0 8px #28b5fa66}
.wave-panel-splitter:focus-visible{outline:1px solid #56caff;outline-offset:-2px;border-radius:4px}
.wave-resizing,.wave-resizing *{cursor:col-resize!important;user-select:none!important}
.wave-right{overflow:auto}
.algorithm-note{font-size:12px;color:#f5ca83;margin:0 12px}
.trace-diagnostic{margin:8px 12px 0;padding:8px 10px;border:1px solid #8294af44;border-radius:6px;font-size:12px;line-height:1.65;font-variant-numeric:tabular-nums}
.trace-row{display:grid;grid-template-columns:1.2fr .8fr 1fr;text-align:right;border-bottom:1px solid #8294af33}
.trace-row span:first-child{text-align:left}
.trace-label{display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap}
.trace-diagnostic.candidate{border-color:#d69a34;background:#d69a3414}
.trace-diagnostic.candidate strong{color:#cf851c}
.signal-summary{padding:8px 12px;font-size:12px;line-height:1.7;font-variant-numeric:tabular-nums}
.signal-summary summary{cursor:pointer}
.wave-verdict{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:14px 16px;align-items:center;min-height:110px;flex-shrink:0}
.wave-verdict strong{display:block;font-size:20px;margin-top:6px}
.wave-verdict .status-unavailable{font-size:33px}
.wave-metrics{flex-shrink:0}
.wave-metrics .panel-heading{min-height:36px;padding:0 12px}
.wave-metric-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;padding:10px 12px}
.wave-metric{display:flex;flex-direction:column;gap:5px;padding:7px 9px;border:1px solid #294357;border-radius:5px;background:#12263b;font-variant-numeric:tabular-nums}
.wave-metric span{font-size:12px;color:#a7bed0}
.wave-metric b{font-size:18px}
.wave-metric.bad{border-color:#c24b58;color:#ff9198;background:#442631}
.wave-metric.invalid{border-color:#b78b4a;color:#f2c271}
.wave-chart{min-height:180px;flex:1}
.wave-chart .btn{padding:5px 8px}
.wave-chart .chart-body{position:relative}
.wave-chart-legend{position:absolute;right:14px;top:8px;z-index:1;display:flex;flex-direction:column;gap:3px;list-style:none;margin:0;padding:6px 8px;max-height:calc(100% - 12px);overflow-y:auto;box-sizing:border-box;background:rgba(9,24,38,.86);border:1px solid #294357;border-radius:5px;color:#b7ccdc;font-size:11px;line-height:14px}
.wave-chart-legend li{display:inline-flex;align-items:center;gap:5px;white-space:nowrap}
.wave-chart-swatch{width:16px;height:2px;border-radius:1px;flex-shrink:0}
.wave-message{white-space:normal;color:#b7d6e9;overflow-wrap:anywhere}
.wave-calibration{width:min(1050px,95vw)}
.wave-calibration-body{display:flex;align-items:center;justify-content:center;min-height:120px;padding:10px 16px;background:#040c13;overflow:auto}
.wave-calibration-frame{position:relative;flex:none}
.wave-calibration-frame img{display:block;width:100%;height:100%;object-fit:fill}
.wave-empty{padding:40px;color:#9ab5c9}
.wave-calibration-tools,.wave-settings-tabs{padding:10px 16px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
.wave-calibration-tools input{flex:1;min-width:100px}
.wave-settings{width:min(720px,94vw)}
.wave-settings-body{padding:14px 20px;overflow:auto;display:flex;flex-direction:column;gap:12px}
.wave-settings-body label{display:flex;flex-direction:column;gap:6px;color:#c3d8e8;font-size:12px}
.wave-settings-body input:not([type=checkbox]),.wave-settings-body select{width:100%;min-width:0;border:1px solid #36546b;border-radius:4px;padding:7px 8px;color:#edf5fa;background:#091623;font:inherit}
.wave-inline{display:flex;align-items:center;gap:10px}
.wave-settings-body .wave-check{flex-direction:row;align-items:center}
.wave-thresholds{display:grid;grid-template-columns:60px 1fr 1fr;align-items:center;gap:8px;font-size:12px}
.wave-setting-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
.wave-recording-range{grid-template-columns:repeat(2,minmax(0,1fr))}
.wave-spacer{flex:1}
.wave-modal-message{padding:8px 20px;color:#ffc67c;font-size:12px}
.wave-settings-body summary{cursor:pointer;font-size:13px;margin-bottom:10px}
</style>
