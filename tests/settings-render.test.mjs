import test, { before, after } from 'node:test'
import assert from 'node:assert/strict'
import { createServer } from 'vite'
import vue from '@vitejs/plugin-vue'
import { h, nextTick, reactive, toRaw } from 'vue'
import { renderToString } from 'vue/server-renderer'

let vite, Source, Detection, Diagnostics, defaults
before(async () => {
  vite = await createServer({
    configFile: false, plugins: [vue()], appType: 'custom',
    server: { middlewareMode: true, hmr: false, watch: null },
    optimizeDeps: { noDiscovery: true },
  })
  const base = '/src/renderer/src/'
  Diagnostics = (await vite.ssrLoadModule(base+'components/SignalDiagnostics.vue')).default
  Source = (await vite.ssrLoadModule(base+'components/settings/SourceSettings.vue')).default
  Detection = (await vite.ssrLoadModule(base+'components/settings/DetectionSettings.vue')).default
  defaults = (await vite.ssrLoadModule(base+'services/video-source.ts')).DEFAULT_VIDEO_SOURCE
})
after(async () => { await vite?.close() })

function source(kind) {
  return renderToString(h(Source, {
    source: { ...defaults, kind }, initial: { ...defaults, kind }, scenarios: [], file: null, info: null,
    previewError: '', manual: false, recording: false,
  }))
}

test('hardware shows the continuity warning with channel controls and accessible bounds', async () => {
  const html = await source('hantek')
  assert.doesNotMatch(html,/自动适应波形/)
  assert.match(html, /独立触发连续性未验证/)
  assert.doesNotMatch(html, /独立触发连续性未验证.*UNKNOWN/)
  assert.match(html, /V\/div/)
  assert.match(html, /单次采样点数<select[^>]*>.*value="8192" selected.*value="4096"/s)
  for (const axis of ['SCAN', 'BEAM']) {
    for (const bound of ['下限', '上限']) assert.ok(html.includes('aria-label="'+axis+' '+bound+'"'))
  }
  assert.doesNotMatch(html, /显示参数已修改|横轴 SCAN，纵轴 BEAM/)
})

test('simulated sources show sample limits without hardware or playback instructions', async () => {
  for (const kind of ['demo', 'live_demo']) {
    const html = await source(kind)
    assert.match(html, /240,000 点/)
    assert.doesNotMatch(html, /生成固定时长|独立触发连续性未验证|显示参数已修改|单次采样点数/)
  }
})

function renderTiming(props) {
  return renderToString(h({...Detection, setup(input,ctx){
    const state=Detection.setup(input,ctx)
    state.page.value=state.pages.value.indexOf('算法与时序')
    return state
  }},{...props,advanced:true}))
}

test('observation hints remain on the controls and missing decision rules are actionable', async () => {
  const render = mode => renderTiming({
    settings: { algorithm_modes: { example: mode }, ng_hold_s: 1, recover_hold_s: 1 },
    algorithms: [{ key: 'example', title: '测试算法', decision_allowed: true }],
    csv: false, unverified: false, canPreset: false,
  })
  const active = await render('decide')
  assert.match(active, /title="只显示结果，不影响总判定"/)
  assert.doesNotMatch(active, /请至少启用一项七区判定|仅观察的算法会显示结果/)
  for (const mode of ['observe', 'off']) {
    const html = await render(mode)
    assert.match(html, /请至少启用一项七区判定/)
    assert.doesNotMatch(html, /UNKNOWN/)
  }
})

test('signed-out startup shows the monitor with disabled controls and no login overlay', async () => {
  const Monitor = (await vite.ssrLoadModule('/src/renderer/src/WaveformMonitor.vue')).default
  const html = await renderToString(h(Monitor))
  assert.match(html, /class="app-title"[^>]*>ZeboVision注入机礼帽图波形检测系统<\/div>/)
  assert.match(html, /class="panel-title"[^>]*>检测画面/)
  assert.match(html, /分区检测特征向量/)
  assert.doesNotMatch(html.replace(/<[^>]*>/g,''), /分区检测指标|分区熵值| px| FPS|-- s|-5 s/)
  assert.match(html, /class="role-switch"[^>]*aria-label="登录"/)
  assert.doesNotMatch(html, /<dialog|系统设置|操作记录|异常记录|导出结果|区域标定|<input/)
  assert.match(html, /<button [^>]*disabled[^>]*>开始检测<\/button>/)
  assert.match(html, /<button [^>]*disabled[^>]*>停止检测<\/button>/)
})

test('主结果静默等待确认，保留换片、基线和无效数据提示', async () => {
  const Monitor = (await vite.ssrLoadModule('/src/renderer/src/WaveformMonitor.vue')).default
  for (const [status,phase,quality,title,hint] of [
    ['OK','measuring','ok','波形正常',null], ['NG','measuring','ok','波形异常',null], ['NG','timeout','flat','波形异常',null],
    ['WARMUP','confirming','ok','等待检测',null],
    ['WARMUP','filling','pending','等待检测',null],
    ['WARMUP','confirming','top_clipped','等待检测',null],
    ['WARMUP','standby','flat','仅基线','仅有基线'],
    ['WARMUP','changeover','flat','仅基线','换片等待'],
    ['UNKNOWN','invalid','few_points','等待波形','有效样点不足'],
    ['UNKNOWN','invalid','gate','检查门控','无有效门控样点'],
    ['UNKNOWN','invalid','algorithm_error','检测失败','计算失败'],
  ]) {
    const html = await renderToString(h({...Monitor, setup(props, ctx) {
      const state = Monitor.setup(props, ctx)
      state.user.value = {role:'operator',username:'user',admin_token:'test'}
      state.token.value = 'test'
      state.result.value = {
        status, abnormal_run_s:2, bad_pairs:[], symmetry:[],
        raw_check:{mode:'decide',status,phase,quality,baseline_s:2,hit:status==='NG',multi_hit:true},
      }
      return state
    }}))
    const verdict = html.match(/<section class="panel wave-verdict".*?<\/section>/s)?.[0] ?? ''
    assert.ok(verdict.includes('>'+title+'<'), verdict)
    assert.doesNotMatch(verdict, /UNKNOWN|WARMUP/)
    assert.match(verdict, /异常持续时间.*2\.00/s)
    if (hint) assert.ok(verdict.includes(hint))
    else assert.doesNotMatch(verdict, /status-description|原始波形判定|交叉|换片等待超时/)
  }
})

test('未确认命中不预报，所有角色的检测页只保留启停操作', async () => {
  const Monitor = (await vite.ssrLoadModule('/src/renderer/src/WaveformMonitor.vue')).default
  for (const role of ['developer','supervisor','operator']) {
    for (const packet of [
      {status:'UNKNOWN', reason:'ACQUISITION_FILLING'},
      {status:'WARMUP', bad_regions:[1], triggered_algorithms:['expansion']},
      ...['ok','top_clipped'].map(quality=>({status:'WARMUP',raw_check:{
        mode:'decide',status:'WARMUP',phase:'confirming',hit:true,multi_hit:true,quality,
      }})),
    ]) {
      const html = await renderToString(h({...Monitor, setup(props,ctx) {
        const page=Monitor.setup(props,ctx)
        page.user.value={role,username:'user',admin_token:'test'}
        page.token.value='test'
        page.isDetecting.value=true
        page.isPlaying.value=true
        page.result.value={bad_pairs:[],invalid_regions:[],symmetry:[],bad_regions:[],...packet}
        page.d.lastConfirmed.value={status:'OK',duration:0}
        return page
      }}))
      const actions=html.match(/<div class="footer-actions"[^>]*>(.+?)<\/div>/s)?.[1] ?? ''
      assert.equal(actions.replace(/<[^>]*>|\s/g,''),'开始检测停止检测')
      const verdict=html.match(/<section class="panel wave-verdict".*?<\/section>/s)?.[0] ?? ''
      assert.match(verdict,/class="[^"]*status-good[^"]*"[^>]*>波形正常</)
      assert.doesNotMatch(verdict,/status-description|等待检测|波形异常|>—</)
      assert.doesNotMatch(html,/导出结果|正在检测|检测中|正在确认|侧边确认中|正在填充形态窗口/)
    }
  }
})

test('verdict labels preserve source errors, ignore observation-only checks and leave status codes intact', async () => {
  const {verdictLabel} = await vite.ssrLoadModule('/src/renderer/src/utils/verdict-label.ts')
  const raw = Object.freeze({mode:'decide',phase:'invalid',quality:'gate'})
  for (const [reason, title] of [
    ['ACQUISITION_GAP','采集中断'], ['ACQUISITION_WAITING','等待采集'], ['ACQUISITION_FILLING','等待检测'],
    ['ACQUISITION_OFFLINE','离线'], ['NO_DECISION_RULE','未设判定'], ['ALGORITHM_ERROR','检测失败'],
    ['REFERENCE_REQUIRED','缺少参考'], ['HEIGHT_UNAVAILABLE','等待波形'],
  ]) {
    const result = Object.freeze({status:'UNKNOWN',reason,raw_check:raw})
    assert.equal(verdictLabel(result), title)
    assert.equal(result.status, 'UNKNOWN')
  }
  const label = changes => verdictLabel({status:'UNKNOWN',reason:'RAW_INVALID',raw_check:{...raw,...changes}})
  assert.equal(label({mode:'observe'}), '无法判定')
  assert.equal(label({quality:'top_clipped'}), '检查量程')
  assert.equal(label({quality:'ok',phase:'invalid_scan'}), '检查扫描')
  assert.equal(label({quality:'unknown_quality'}), '无法判定')
  assert.equal(verdictLabel(null), '等待采集')
})

test('开发者切换全机显示模式，各岗位共用显示，诊断明细仅开发者详细模式可见', async t => {
  const {changeDisplayMode,detailedMode}=await vite.ssrLoadModule('/src/renderer/src/services/display-mode.ts')
  const admin={role:'developer'}
  t.after(()=>changeDisplayMode(admin,false))
  assert.equal(detailedMode.value,false)
  const Monitor = (await vite.ssrLoadModule('/src/renderer/src/WaveformMonitor.vue')).default
  for (const detailed of [false,true]) {
    changeDisplayMode(admin,detailed)
    for (const role of ['developer','supervisor','operator',null]) {
      const html = await renderToString(h({...Monitor, setup(props, ctx) {
        const state = Monitor.setup(props, ctx)
        if (role) {
          state.user.value = {role, username:'user', admin_token:'test'}
          state.token.value = 'test'
        }
        state.algorithms.value = [{key:'expansion',title:'外扩',requires:[]}]
        state.result.value = {
          status:'OK',bad_pairs:[],symmetry:[],raw_check:{mode:'decide',quality:'top_clipped',status:'OK'},
          algorithms:{expansion:{mode:'observe',triggered:true}},
          signal:{valid:100,samples:110,start_index:0,outside:0,peak_hits:0,trace_state:'candidate',trace_groups:2,trace_gap:.25},
        }
        return state
      }}))
      if (role === 'developer' && detailed) assert.match(html, /诊断明细.*有效采样/s)
      else assert.doesNotMatch(html, /诊断明细|signal-summary|有效采样|触轨占比|半高分组|观察命中/)
      if (role) assert.doesNotMatch(html, /status-description/)
      if (role === 'developer' && detailed) assert.match(html, /仅判断侧边/)
      else if (role) assert.doesNotMatch(html, /仅判断侧边/)
      assert.doesNotMatch(html,/简易模式|详细模式|检测显示模式/)
      assert.equal(html.includes('区域7'),detailed)
      if(role!=='developer'){
        changeDisplayMode(role?{role}:undefined,!detailed)
        assert.equal(detailedMode.value,detailed)
      }
      assert.equal(html.includes('异常记录'), role === 'supervisor' || role === 'developer')
    }
  }
})

test('raw decision settings show effective region modes without competing verdict controls', async () => {
  const html = await renderTiming({
    settings: {raw_check:{mode:'decide'}, algorithm_modes:{contour:'decide'},ng_hold_s:1,recover_hold_s:1},
    algorithms: [{key:'contour',title:'轮廓',decision_allowed:true}], csv: true, unverified: true, canPreset:false
  })
  assert.match(html,/主判定/)
  assert.match(html,/七区只展示/)
  assert.match(html,/七区观察/)
  assert.match(html,/aria-pressed="true"[^>]*>仅观察/)
  assert.doesNotMatch(html,/七区状态切换|参与判定<|UNKNOWN/)
  assert.match(html,/结果仅覆盖已采窗口/)
})

test('a selected ZWRAW part exposes the full duration and individual segments', async () => {
  const parts=['part_0001.zwraw','part_0002.zwraw','part_0003.zwraw']
  const html=await renderToString(h(Source,{
    source: {...defaults,kind:'csv'}, initial: defaults, scenarios:[], file:{name:parts[1]},
    info:{parts,part:'*',channels:['X1','Y1'],duration_s:10,rate_hz:10000,mapping:null},
    part:'*',previewError:'',manual:false,recording:true,
  }))
  assert.match(html,/整次录制（共 3 段）/)
  assert.match(html,/10\.0000 s/)
  for (const part of parts) assert.ok(html.includes('value="'+part+'"'))
})


const diagnostic = (signal, extra={}) => renderToString(h(Diagnostics, {
  signal, source:'csv', collector:true, hits:[], ...extra
}))

test('collapsed trace hint keeps the gap visible and reserves evidence for review',async()=>{
  const html=await diagnostic({
    trace_state:'candidate',trace_groups:2,trace_centers:[-.1,.166],trace_gaps:[.266],
    trace_count:636,trace_confidence:'high',trace_shares:[.5,.5],trace_begin_s:4,
    trace_end_s:4.5,trace_switches:151,trace_repeats:3
  },{hits:[{key:'expansion',title:'外扩 · 区域 1 / 2'}]})
  assert.doesNotMatch(html.replace(/<[^>]*>/g,''), /mV|a\.u\.|原单位|%|4\.50 s|151 次|3\/3 段/)
  const [summary,body]=html.split('</summary>')
  assert.match(summary,/交叉.*间距.*266.*诊断明细/s)
  assert.doesNotMatch(summary,/观察命中|置信度|切换|复现|<table| open[ >]|NG/)
  for (const value of ['外扩','轮廓 636','置信度高','-100','166','50.0','4.00–4.50','切换 151','复现 3/3']) assert.ok(body.includes(value),value)
})

test('multi-group review uses the closest pair and preserves signal scaling and missing evidence',async()=>{
  const signal={trace_state:'candidate',trace_groups:3,trace_gaps:[.266,.121]}
  assert.match(await diagnostic(signal),/三重交叉.*最小间距.*121/s)
  assert.match(await diagnostic(signal,{source:'live_demo'}),/0\.121/)
  assert.match(await diagnostic(signal,{collector:false}),/0\.121/)
  assert.doesNotMatch(await diagnostic({trace_state:'no_evidence',trace_gap:.266}),/交叉|间距|<table/)
  assert.doesNotMatch(await diagnostic({trace_state:'candidate',trace_groups:2}),/undefined|NaN|间距/)
})

test('crossing labels follow the number of centers when the count is absent', async () => {
  for (const [count, title] of [[2,'交叉'],[3,'三重交叉'],[4,'四重交叉'],[5,'五重交叉'],[0,'多重交叉']]) {
    const html = await diagnostic({trace_state:'candidate',trace_centers:Array.from({length:count},(_,i)=>i)})
    const label = html.match(/<strong class="trace-title"[^>]*>(.*?)<\/strong>/s)?.[1]
    assert.equal(label?.replace(/<[^>]*>/g, '').trim(), title)
  }
})

const features = () => vite.ssrLoadModule('/src/renderer/src/utils/region-features.ts')
const limits = { expansion_min_pixels:100, side_error_px:2, top_error_px:4, baseline_min_pixels:10, algorithm_modes:{} }
const regions = {
  status:'NG', role_detection:true, role_scores:[20,100,2,4,0,1],
  bad_regions:[2,4], invalid_regions:[], baseline_pixels:5,
  pixel_counts:[0,100,200,300,400,500]
}

test('feature vector uses per-zone thresholds and backend hits, including strict equality',async()=>{
  const {regionFeatures}=await features()
  const v=regionFeatures(regions,limits)
  assert.deepEqual(v.map(f=>f.text),['0.20','1.00','1.00','2.00','0.00','0.25','0.50'])
  assert.deepEqual(v.map(f=>f.tone),['normal','bad','normal','bad','normal','normal','normal'])
  assert.equal(regionFeatures({...regions,baseline_pixels:0,baseline_bad:true},limits)[6].tone,'bad')
  assert.ok(regionFeatures(null,limits).every(f=>f.text==='--'))
  assert.equal(regionFeatures(regions,{...limits,side_error_px:0})[2].text,'--')
  assert.ok(regionFeatures({...regions,status:'PAUSED'},limits).every(f=>f.level===null))
})

test('raw decision keeps observed zones separate from baseline and global alarms',async()=>{
  const {regionFeatures,rawHitLabel}=await features()
  const raw={mode:'decide',status:'NG',hit:true,stability_hit:true,drop_v:.18,drop_limit_v:.12,side_levels:[.36,.77]}
  const sample={...regions,bad_regions:[],raw_check:raw,
    algorithms:{expansion:{mode:'observe',hits:[2]},contour:{mode:'observe',reason:'REFERENCE_REQUIRED',hits:[]}},
    role_features:{coverage:[.8,.6,1,.9]},role_scores:[20,100,null,null,null,null]}
  const v=regionFeatures(sample,limits)
  assert.equal(v[1].tone,'observed')
  assert.deepEqual(v.slice(2,6).map(f=>f.text),['0.36','0.77','0.00','0.25'])
  const legacy=regionFeatures({...sample,raw_check:undefined},limits)
  assert.deepEqual(legacy.slice(2,4).map(f=>f.text),['0.50','1.00'])
  assert.equal(v[6].text,'1.50')
  assert.equal(v[6].tone,'bad')
  assert.equal(rawHitLabel(raw),'基线下移')
  const crossing={mode:'decide',status:'NG',hit:true,multi_hit:true}
  assert.equal(rawHitLabel(crossing),'交叉')
  assert.equal(rawHitLabel({hit:true,center_hit:true}),'轮廓中心分散')
  assert.equal(rawHitLabel({hit:true,outer_hit:true}),'双侧外扩')
  assert.equal(rawHitLabel({hit:null,center_hit:false}),'')
  assert.equal(rawHitLabel({...crossing,hit:false}),'等待恢复')
  const globalHit=regionFeatures({...sample,baseline_pixels:1058,raw_check:crossing},limits)
  assert.ok(globalHit.every(f=>f.tone!=='bad'))
  assert.equal(globalHit[6].text,'--')
  const signal={trace_state:'candidate',trace_groups:2,trace_gap:.266}
  assert.match(await diagnostic(signal,{crossingAlarm:true}),/signal-summary crossing/)
  assert.doesNotMatch(await diagnostic(signal),/signal-summary crossing/)
})

test('side readouts respond independently at full coverage and keep reference and disabled modes',async()=>{
  const {regionFeatures}=await features()
  const sample={...regions,bad_regions:[],role_features:{coverage:[1,1,1,1]},
    algorithms:{contour:{mode:'observe',reason:'REFERENCE_REQUIRED',hits:[]}},
    role_scores:[20,100,null,null,null,null]}
  const read=(values, override={})=>regionFeatures({...sample,
    raw_check:{mode:'decide',quality:'top_clipped',side_levels:values},...override},limits)
    .slice(2,4).map(f=>f.text)
  assert.deepEqual(read([0,1.24]),['0.00','1.24'])
  assert.deepEqual(read([3.14,.52]),['3.14','0.52'])
  assert.deepEqual(read(null),['--','--'])
  assert.deepEqual(read([NaN,-1]),['--','--'])
  assert.deepEqual(read([3,4],{role_scores:regions.role_scores}),['1.00','2.00'])
  assert.deepEqual(read([3,4],{algorithms:{contour:{mode:'off',hits:[]}}}),['--','--'])
})

test('entropy ranges respect both limits and leave absent data blank',async()=>{
  const {regionFeatures}=await features()
  const sample={...regions,role_detection:false,entropy:[.25,.5,.75,1,null,.1]}
  const v=regionFeatures(sample,{...limits,entropy_ranges:Array(5).fill([.25,.75])})
  assert.deepEqual(v.slice(0,6).map(f=>f.text),['1.00','0.00','1.00','2.00','--','--'])
})

test('clipped verdict exposes its scope without masking pending or abnormal windows',async()=>{
  const {isSideCheck,sideLabel}=await features()
  const c={quality:'top_clipped',status:'OK',phase:'sides_ok',hit:false}
  assert.ok(isSideCheck(c))
  assert.ok(isSideCheck({quality:'legacy_sides'}))
  assert.equal(isSideCheck({quality:'ok'}),false)
  assert.equal(sideLabel(c),'仅判断侧边')
  assert.equal(sideLabel({...c,quality:'legacy_sides'}),'仅判断侧边')
  assert.equal(sideLabel({...c,phase:'confirming',status:'WARMUP'}),'侧边确认中')
  assert.equal(sideLabel({...c,status:'UNKNOWN',hit:null,sparse:true}),'削顶 · 轮廓不足')
  assert.equal(sideLabel({...c,status:'NG',phase:'measuring',hit:true,center_hit:true}),'削顶 · 轮廓中心分散')
})

const rules=[{key:'inner_cross',title:'内部波形交叉',group:'内部轮廓',default:'observe',extra:[['cross_share','交叉轨迹占比']]}]
const sample=()=>({mode:'decide',inner_cross:1.5,cross_share:15,timeout_s:5,sections:[30,50,70],check_modes:{inner_cross:'observe'}})
const settingsModule=name=>vite.ssrLoadModule('/src/renderer/src/components/settings/'+name)

test('display settings keep the live preview and offer four bounded framing sliders', async ()=>{
  const Monitor=(await settingsModule('MonitorSettings.vue')).default
  const html=await renderToString(h({...Monitor,setup(props,ctx){
    const state=Monitor.setup(props,ctx)
    state.navigate('display')
    return state
  }},{source:defaults,sourceLabel:'SCAN/BEAM',profile:{settings:{}},file:null,info:null,previewError:'',
    preset:false,token:'test',liveSession:true,message:'',busy:false},{display:()=>h('canvas')}))
  assert.equal((html.match(/aria-label="检测显示模式"/g)??[]).length,1)
  assert.match(html,/简易模式.*详细模式.*分段平滑拟合.*<canvas.*显示调整.*恢复默认/s)
  assert.doesNotMatch(html,/尚未保存|保存将关闭当前采集会话/)
  const sliders=html.match(/<input[^>]*type="range"[^>]*>/g)
  assert.equal(sliders.length,4)
  for(const [index,label,min,max,step,value] of [
    [0,'波形宽高比',1.2,3,.01,2.12],[1,'画面缩放',60,100,1,100],
    [2,'水平位置',-100,100,1,0],[3,'垂直位置',-100,100,1,0],
  ]) {
    for(const [attr,expected] of Object.entries({'aria-label':label,min,max,step,value}))
      assert.ok(sliders[index].includes(attr+'="'+expected+'"'),sliders[index])
  }
})

test('offsets keep both the voltage plane content and oversized annotations in view', async ()=>{
  const {frameAxis}=await vite.ssrLoadModule('/src/renderer/src/services/scope-framing.ts')
  for(const [start,end] of [[.025,.975],[-.08,1.12],[.02,1.3],[-.15,.99]]){
    for(const size of [.6,1]){
      let previous=-Infinity
      for(const offset of [-100,-75,0,50,100]){
        const {span,position,translate}=frameAxis(start,end,offset)
        const length=size/span
        const origin=(position+translate*length)/100
        if(offset===0)assert.ok(Math.abs(origin+length/2-.5)<1e-8)
        assert.ok(origin+start*length>=-1e-8 && origin+end*length<=1+1e-8)
        assert.ok(origin>=previous-1e-8)
        previous=origin
      }
    }
  }
  assert.equal(frameAxis(.025,.99,0).translate,-50)
})

test('framing preferences validate each value, persist changes and reset together', async ()=>{
  const previous=Object.getOwnPropertyDescriptor(globalThis,'localStorage')
  let saved=JSON.stringify({ratio:1.957,size:101,x:'7',y:-28,other:2})
  Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{
    getItem:()=>saved, setItem:(_,value)=>{saved=value}
  }})
  try {
    const path='/src/renderer/src/services/scope-framing.ts'
    const {scopeFraming,resetScopeFraming}=await vite.ssrLoadModule(path+'?storage-check')
    assert.deepEqual(scopeFraming,{ratio:1.96,size:100,x:0,y:-28})
    Object.assign(scopeFraming,{ratio:3,size:60,x:-100,y:100})
    await nextTick()
    assert.deepEqual(JSON.parse(saved),{ratio:3,size:60,x:-100,y:100})
    resetScopeFraming()
    await nextTick()
    assert.deepEqual(JSON.parse(saved),{ratio:2.12,size:100,x:0,y:0})
    saved='{'
    const malformed=await vite.ssrLoadModule(path+'?malformed')
    assert.deepEqual(malformed.scopeFraming,{ratio:2.12,size:100,x:0,y:0})
  } finally {
    if(previous) Object.defineProperty(globalThis,'localStorage',previous)
    else delete globalThis.localStorage
  }
})

test('detection opens on raw thresholds and sections, without item switches', async ()=>{
  const {sectionPresets,detectorProblem}=await settingsModule('validation.ts')
  assert.deepEqual(sectionPresets.map(p=>p.values.length),[3,7,13])
  const raw=sample()
  const html=await renderToString(h(Detection,{
    settings:{raw_check:raw},defaults:{sample_rules:rules},algorithms:[],csv:true,unverified:false,canPreset:false
  }))
  assert.match(html,/aria-pressed="true"[^>]*>原始波形<.*检测项</s)
  assert.doesNotMatch(html,/算法与时序|七区阈值|波形提取/)
  assert.match(html,/检测截面 · 精简 · 3 层/)
  assert.match(html,/内部波形交叉阈值/)
  assert.doesNotMatch(html,/>观察<|>关闭<|>开启<|未启用判定项/)
  assert.match(detectorProblem({raw_check:{...raw,sections:[25,35]}}),/截面/)
  assert.match(detectorProblem({raw_check:{...raw,cross_share:0}}),/阈值/)
})

test('only three rapid clicks on detection reveal advanced tabs until navigation or close', async ()=>{
  const Monitor=(await settingsModule('MonitorSettings.vue')).default
  const profile={settings:{raw_check:sample(),algorithm_modes:{}}}
  async function render(clicks){
    return renderToString(h({...Monitor,setup(props,ctx){
      const state=Monitor.setup(props,ctx)
      for(const [key,at] of clicks) state.navigate(key,at)
      return state
    }},{source:defaults,sourceLabel:'SCAN/BEAM',profile,file:null,info:null,previewError:'',
      preset:false,token:'test',liveSession:false,message:'',busy:false},{
      detector:({advanced})=>h(Detection,{advanced,settings:profile.settings,defaults:{sample_rules:rules},
        algorithms:[],csv:true,unverified:false,canPreset:false})
    }))
  }
  const first=['detector',0], second=['detector',200], third=['detector',400]
  const extra=/算法与时序|七区阈值|波形提取/
  for(const sequence of [[first],[first,second],[first,second,['detector',1600]],
      [first,['display',100],second,third]]) {
    assert.doesNotMatch(await render(sequence),extra)
  }
  assert.match(await render([first,second,third]),/原始波形<.*检测项<.*算法与时序.*七区阈值.*波形提取/s)
  assert.match(await render([first,['detector',5000],['detector',5100],['detector',5200]]),/算法与时序/)
  assert.doesNotMatch(await render([first,second,third,['source',500],['detector',600]]),extra)
  assert.doesNotMatch(await render([first]),extra)
})

test('item switches share the detector draft and save action without a sidebar entry', async ()=>{
  const Monitor=(await settingsModule('MonitorSettings.vue')).default
  const raw=sample()
  const profile=reactive({settings:{raw_check:raw,ng_hold_s:1,recover_hold_s:1,tolerance_ratio:.05,
    role_detection:true,baseline_min_pixels:1,expansion_min_pixels:1,side_error_px:2,top_error_px:2,
    min_pixels:20,max_fill:.8,grid_size:4}})
  let state, submitted
  const html=await renderToString(h({...Monitor,setup(props,ctx){
    state=Monitor.setup(props,ctx)
    state.navigate('detector')
    return state
  }},{source:defaults,sourceLabel:'SCAN/BEAM',profile,file:null,info:null,previewError:'',
    preset:false,token:'test',liveSession:false,message:'',busy:false,onDetectorSave:()=>{submitted=structuredClone(toRaw(profile))}}))
  assert.doesNotMatch(html,/检测项/)
  assert.match(html,/保存检测参数/)
  const checks=await renderToString(h({...Detection,setup(props,ctx){
    const tabs=Detection.setup(props,ctx)
    tabs.page.value=tabs.pages.value.indexOf('检测项')
    return tabs
  }},{settings:profile.settings,defaults:{sample_rules:rules},algorithms:[],csv:true,unverified:false,canPreset:false}))
  assert.match(checks,/aria-pressed="true"[^>]*>检测项</)
  assert.match(checks,/未启用判定项/)
  assert.match(checks,/aria-pressed="true"[^>]*>观察/)
  assert.doesNotMatch(checks,/检测截面|内部波形交叉阈值|type="number"/)
  assert.equal(state.dirty.value.detector,false)
  profile.settings.raw_check.check_modes={inner_cross:'decide'}
  assert.equal(state.dirty.value.detector,true)
  profile.settings.raw_check.inner_cross=7
  state.save()
  assert.deepEqual(submitted.settings.raw_check,{...sample(),inner_cross:7,check_modes:{inner_cross:'decide'}})
})

test('restoring threshold defaults preserves item switches and the master mode', async ()=>{
  const {resetThresholds}=await settingsModule('sample-rules.ts')
  const raw={...sample(),mode:'observe',inner_cross:7,sections:[25,45,65],check_modes:{inner_cross:'off'}}
  const original=sample()
  resetThresholds(raw,original)
  assert.deepEqual(raw,{...original,mode:'observe',check_modes:{inner_cross:'off'}})
  assert.notEqual(raw.sections,original.sections)
})

test('raw vector separates left and right and excludes observations from alarm labels', async ()=>{
  const {regionFeatures,rawHitLabel}=await vite.ssrLoadModule('/src/renderer/src/utils/region-features.ts')
  const raw={mode:'decide',status:'NG',hit:true,cross_levels:[3,0],checks:{
    inner_cross:{title:'内部波形交叉',mode:'observe',level:3,hit:true},
    top_shift:{title:'顶部整体升降',mode:'off',level:5,hit:true},
    base_drop:{title:'基线下移',mode:'decide',level:1.25,hit:true}
  }}
  const features=regionFeatures({raw_check:raw},{})
  assert.deepEqual(features.map(f=>f.text),['--','--','3.00','0.00','--','--','1.25'])
  assert.equal(features[2].tone,'observed')
  assert.equal(features[3].tone,'normal')
  assert.equal(features[6].tone,'bad')
  assert.equal(rawHitLabel(raw),'基线下移')
})

test('real-time and imported sources have separate 250 ms capture windows', async () => {
  const html = await source('hantek')
  assert.match(html,/采样档位.*采集窗口 \(ms\)\s*<input[^>]*value="250"/s)
  assert.doesNotMatch(html,/形态统计窗口/)
  const file = await source('csv')
  assert.doesNotMatch(file,/单次采样点数/)
  assert.match(file,/采集窗口 \(ms\)\s*<input[^>]*value="250"/)
  assert.match(file,/形态统计窗口/)
  for (const kind of ['demo','live_demo']) {
    const other = await source(kind)
    assert.doesNotMatch(other,/采集窗口/)
    assert.match(other,/形态统计窗口/)
  }
})

test('source drafts isolate imported axes, hardware ranges and live simulation until save', async () => {
  const Monitor = (await settingsModule('MonitorSettings.vue')).default
  const profiles = {
    csv: {...defaults,raw_id:'a'.repeat(32),scan_channel:'X2',beam_channel:'X1',ttlb_channel:'Y1',beam_max:.39},
    hantek: {...defaults,kind:'hantek',scan_min:-5,ttlb_channel:'X2',device_ranges:[1,2,3,4],capture_window_ms:320},
    demo: {...defaults,kind:'live_demo',demo_case:'intermittent',demo_duration:9},
  }
  const saved=structuredClone(profiles)
  const source=reactive(structuredClone(profiles.hantek))
  let state, submitted
  const html=await renderToString(h({...Monitor,setup(props,ctx){
    state=Monitor.setup(props,ctx)
    return state
  }},{source,profiles,sourceLabel:'HT6004BX',profile:{settings:{}},file:null,info:null,previewError:'',
    preset:false,token:'test',liveSession:false,message:'',busy:false,onSourceSave:value=>{submitted=value}},
  {source:({chooseSource,initialSource})=>{
    assert.equal(typeof chooseSource,'function')
    assert.deepEqual(initialSource,profiles.hantek)
    return h(Source,{initial:initialSource,source,scenarios:[],file:null,info:null,previewError:'',manual:false,recording:false})
  }}))
  assert.match(html,/HT6004BX/)
  state.chooseSource('csv')
  assert.deepEqual(toRaw(source),profiles.csv)
  assert.equal(state.issue.value,'')
  state.chooseSource('hantek')
  assert.equal(state.dirty.value.source,false)
  source.device_ranges[1]=10
  source.device_block_size=4096
  source.scan_min=''
  state.chooseSource('demo')
  assert.deepEqual(toRaw(source),profiles.demo)
  assert.equal(state.issue.value,'')
  assert.equal(state.otherSourcesEdited.value,true)
  state.chooseSource('hantek')
  assert.equal(source.scan_min,'')
  assert.equal(source.device_ranges[1],10)
  assert.equal(source.device_block_size,4096)
  assert.match(state.issue.value,/SCAN/)
  source.scan_min=-7
  state.save()
  assert.deepEqual(submitted,{...profiles.hantek,scan_min:-7,device_ranges:[1,10,3,4],device_block_size:4096})
  assert.deepEqual(profiles,saved)
})

test('two-box monitor summaries are measured, bounded and separate from verdict codes', async () => {
  const {monitorScores}=await features()
  const {verdictLabel}=await vite.ssrLoadModule('/src/renderer/src/utils/verdict-label.ts')
  const sample={status:'NG',raw_check:{mode:'decide',phase:'measuring',checks:{
    central_cross:{level:3,mode:'decide',hit:true},base_drop:{level:0,mode:'decide',hit:false},
  }},symmetry:[.95,null,.85],entropy:[.8,.6],pixel_counts:[6,2,0,0,0,0],role_features:{profiles:[[1,2,3,4,5]]}}
  assert.deepEqual(monitorScores(sample).map(Math.round),[25,100,90,100,70,50])
  for(const [status,label] of [['NG','波形异常'],['OK','波形正常'],['WARMUP','等待检测']])
    assert.equal(verdictLabel({...sample,status}),label)
  const waiting={status:'WARMUP',raw_check:{mode:'decide',phase:'changeover'}}
  assert.equal(verdictLabel(waiting),'仅基线')
  assert.ok(monitorScores(waiting).every(x=>x===null))
  assert.equal(verdictLabel({...waiting,status:'UNKNOWN',reason:'ACQUISITION_GAP'}),'采集中断')
})

test('波形视图控件的排列、提示与键盘访问名称一致',async()=>{
  const pad=(await vite.ssrLoadModule('/src/renderer/src/components/WaveViewPad.vue')).default
  const html=await renderToString(h(pad))
  const buttons=Array.from(html.matchAll(/<button[^>]*title="([^"]+)" aria-label="\1"[^>]*>([^<]+)<\/button>/g))
  assert.deepEqual(buttons.map(m=>m.slice(1)),[
    ['向左平移','←'],['向上平移','↑'],['向下平移','↓'],['向右平移','→'],
    ['放大','＋'],['缩小','－'],['中心回零','⌖'],
  ])
})

test('同一帧完成多个采样窗时只沿用已确认的主判定，换片和无效数据清空结论', async ()=>{
  const {nextConfirmed,verdictLabel}=await vite.ssrLoadModule('/src/renderer/src/utils/verdict-label.ts')
  const ok={status:'OK',duration:0}
  const ng={status:'NG',abnormal_run_s:1.4}
  const pending={status:'WARMUP',phase:'confirming'}
  const packet={status:'WARMUP',raw_check:{mode:'decide',phase:'confirming',windows:[ng,pending]}}
  const last=nextConfirmed(ok,packet)
  assert.equal(verdictLabel(packet,last),'波形异常')
  assert.equal(last.duration,1.4)
  assert.equal(nextConfirmed(ok,{...packet,raw_check:{...packet.raw_check,mode:'observe'}}),ok)
  for(const reset of [{status:'UNKNOWN'},{status:'WARMUP',phase:'standby'}]){
    packet.raw_check.windows=[ng,reset,pending]
    assert.equal(nextConfirmed(ok,packet),undefined)
  }
})

test('本机模式重启保留，其他岗位不能覆盖开发者的设置',async t=>{
  const saved=Object.getOwnPropertyDescriptor(globalThis,'localStorage')
  const values=new Map()
  Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{
    getItem:k=>values.get(k)??null,setItem:(k,v)=>values.set(k,v),
  }})
  t.after(()=>{
    if(saved)Object.defineProperty(globalThis,'localStorage',saved)
    else delete globalThis.localStorage
  })
  const reload=id=>vite.ssrLoadModule('/src/renderer/src/services/display-mode.ts?restart='+id)
  const first=await reload(1)
  assert.equal(first.detailedMode.value,false)
  first.changeDisplayMode({role:'developer'},true)
  const next=await reload(2)
  assert.equal(next.detailedMode.value,true)
  for(const role of ['supervisor','operator'])next.changeDisplayMode({role},false)
  assert.equal((await reload(3)).detailedMode.value,true)
  next.changeDisplayMode({role:'developer'},false)
  assert.equal((await reload(4)).detailedMode.value,false)
})

test('简易记录只保留列表，详细模式可复核同一事件的原因和七区波形',async()=>{
  const {default:History}=await vite.ssrLoadModule('/src/renderer/src/components/IncidentHistory.vue')
  const {defaultLayout}=await import('../src/renderer/src/utils/waveform-layout.mjs')
  const row={id:4,at:'2026-12-29T10:00:00Z',source:'csv',outcome:'recovered',duration:2.4,evidence:'complete'}
  const detail={...row,frame:10,layout:defaultLayout(640,480),
    display:{format:'xy-f32le-link-v1',bounds:[-3,3,-.2,2.2],batches:[]},
    regions:[5,6],hits:['顶部左右倾斜'],can_view_rules:false}
  for(const detailed of [false,true]){
    const html=await renderToString(h({...History,setup(props,ctx){
      const state=History.setup(props,ctx)
      state.rows.value=[row]
      state.selected.value=detail
      return state
    }},{token:'test',liveState:'波形正常',detailed}))
    assert.match(html,/已恢复/)
    assert.equal(html.includes('顶部左右倾斜'),detailed)
    assert.equal((html.match(/<rect /g)??[]).length,detailed?7:0)
    assert.doesNotMatch(html,/判定依据/)
  }
})

test('七区高亮只跟随已确认的报警，排除观察命中',async()=>{
  const {alarmRegions}=await vite.ssrLoadModule('/src/renderer/src/utils/region-features.ts')
  const hit={mode:'decide',hit:true}
  const raw={mode:'decide',checks:{central_cross:hit,shoulder:{mode:'observe',hit:true},base_drop:hit}}
  assert.deepEqual(alarmRegions({status:'OK',raw_check:raw}),[])
  assert.deepEqual(alarmRegions({status:'NG',raw_check:raw}),[3,4,7])
  assert.deepEqual(alarmRegions({status:'NG',raw_check:{mode:'decide',multi_hit:true}}),[1,2,3,4,5,6])
})
