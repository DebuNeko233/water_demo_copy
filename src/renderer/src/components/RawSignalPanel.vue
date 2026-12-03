<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import RawSignalPlot from './RawSignalPlot.vue'
import { rawDemo, rawExport, rawImport, rawScenarios, rawView, type RawResult, type RawScenario, type RawState, type RawView } from '../services/raw-signal'

const props = defineProps<{ active: boolean }>()
const scenarios = ref<RawScenario[]>([])
const settingsDialog = ref<HTMLDialogElement | null>(null)
const settingsOpen = ref(false), filePickerVersion = ref(0)
const settingsTab = ref<'source' | 'display'>('source')
const sourceMode = ref<'demo' | 'csv'>('demo')
const scanChannel=ref('X1'), beamChannel=ref('Y1')
const channelOptions=[{key:'X1',label:'CH1 / X1'},{key:'Y1',label:'CH2 / Y1'},{key:'X2',label:'CH3 / X2'},{key:'Y2',label:'CH4 / Y2'}]
const plotMode = ref<'xy' | 'time'>('xy')
const draftWindow = ref(.5), draftPlot = ref<'xy' | 'time'>('xy')
let settingsSnapshot: { scenario: string; seed: number; duration: number; sampleRate: number; sourceMode: 'demo' | 'csv'; scanChannel: string; beamChannel: string; dataFile: File | null; referenceFile: File | null } | null = null
const scenario = ref('normal'), seed = ref(42), duration = ref(6), sampleRate = ref(20000)
const result = shallowRef<RawResult | null>(null), view = shallowRef<RawView | null>(null)
const busy = ref(false), error = ref(''), position = ref(0), windowSize = ref(.5), playing = ref(false)
const dataFile = shallowRef<File | null>(null), referenceFile = shallowRef<File | null>(null)
let timer: ReturnType<typeof setTimeout> | undefined
let version = 0
const labels: Record<RawState, string> = { REFERENCE_LIKE: '接近参考', SUSPECT: '异常候选', ALARM: '持续异常', UNASSESSABLE: '无法判定' }
const current = computed(() => result.value?.windows.find(w => position.value >= w.start_s && position.value < w.end_s))
const maxPosition = computed(() => Math.max(0, (result.value?.duration_s ?? 0) - windowSize.value))
const description = computed(() => scenarios.value.find(s => s.key === scenario.value)?.description)
const fmt = (v: number | null | undefined) => v == null ? '—' : v.toFixed(4)
function stop() { playing.value = false; if (timer) clearTimeout(timer) }
function reportError(e: unknown) { error.value = e instanceof Error ? e.message : '操作失败，请重试'; stop() }
function apply(next: RawResult) { result.value = next; view.value = next.view; position.value = 0; windowSize.value = .5 }
async function loadDemo() {
  if (busy.value) return
  stop(); version++; busy.value = true; error.value = ''; result.value = null; view.value = null
  try {
    if (!scenarios.value.length) scenarios.value = await rawScenarios()
    apply(await rawDemo({ case: scenario.value, seed: seed.value, duration: duration.value, sample_rate: sampleRate.value }))
  } catch (e) { reportError(e) } finally { busy.value = false }
}
function chooseFile(event: Event, reference: boolean) {
  const file = (event.target as HTMLInputElement).files?.[0] ?? null
  if (file && file.size > 12_000_000) { error.value = '单个 CSV 最大 12 MB'; (event.target as HTMLInputElement).value = ''; if (reference) referenceFile.value = null; else dataFile.value = null; return }
  if (reference) referenceFile.value = file; else dataFile.value = file
}
async function importCSV() {
  if (!dataFile.value || busy.value) return
  stop(); version++; busy.value = true; error.value = ''; result.value = null; view.value = null
  try { apply(await rawImport(await dataFile.value.text(), referenceFile.value ? await referenceFile.value.text() : undefined, scanChannel.value, beamChannel.value)) }
  catch (e) { reportError(e) } finally { busy.value = false }
}
async function updateView() {
  if (!result.value) return
  const requestVersion = ++version
  try {
    const next = await rawView(result.value.session_id, position.value, windowSize.value)
    if (requestVersion === version) { view.value = next; position.value = next.start_s }
  } catch (e) { if (requestVersion === version) reportError(e) }
}
async function seek(value?: number) { stop(); if (value != null) position.value = Math.min(value, maxPosition.value); await updateView() }
async function tick() {
  if (!playing.value || !props.active) return
  if (position.value >= maxPosition.value) { stop(); return }
  position.value = Math.min(position.value + .1, maxPosition.value)
  await updateView()
  if (playing.value) timer = setTimeout(tick, 100)
}
function togglePlay() {
  if (playing.value) { stop(); return }
  if (position.value >= maxPosition.value) position.value = 0
  playing.value = true; void tick()
}
function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob(['\ufeff', text], { type: 'text/csv;charset=utf-8' }))
  const a = document.createElement('a'); a.href = url; a.download = name; a.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}
async function exportRaw() {
  if (!result.value) return
  busy.value = true
  try { download(`scan_beam_${result.value.source}.csv`, (await rawExport(result.value.session_id)).csv) }
  catch (e) { reportError(e) } finally { busy.value = false }
}
function exportResults() {
  const r = result.value
  if (!r?.windows.length) return
  const keys = Object.keys(r.feature_labels)
  const lines = [['source', 'start_s', 'end_s', 'state', 'reasons', 'missing_features', ...keys].join(',')]
  for (const w of r.windows) lines.push([r.source, w.start_s, w.end_s, w.state, w.reasons.join(';'), w.missing_features.join(';'), ...keys.map(k => w.values[k] ?? '')].join(','))
  download(`scan_beam_${r.source}_results.csv`, lines.join('\n'))
}
function openSettings() {
  if (busy.value || settingsDialog.value?.open) return
  stop(); settingsOpen.value = true; filePickerVersion.value++; error.value = ''
  settingsTab.value = 'source'
  settingsSnapshot = { scenario: scenario.value, seed: seed.value, duration: duration.value, sampleRate: sampleRate.value, sourceMode: sourceMode.value, scanChannel: scanChannel.value, beamChannel: beamChannel.value, dataFile: dataFile.value, referenceFile: referenceFile.value }
  draftWindow.value = windowSize.value; draftPlot.value = plotMode.value
  settingsDialog.value?.showModal()
}
function closeSettings() {
  if (busy.value) return
  if (settingsSnapshot) {
    scenario.value = settingsSnapshot.scenario; seed.value = settingsSnapshot.seed
    duration.value = settingsSnapshot.duration; sampleRate.value = settingsSnapshot.sampleRate
    sourceMode.value = settingsSnapshot.sourceMode
    scanChannel.value=settingsSnapshot.scanChannel; beamChannel.value=settingsSnapshot.beamChannel
    dataFile.value = settingsSnapshot.dataFile; referenceFile.value = settingsSnapshot.referenceFile
  }
  settingsOpen.value = false
  settingsDialog.value?.close()
}
async function applySettings() {
  if (busy.value) return
  if (settingsTab.value === 'source') {
    if (sourceMode.value === 'demo') await loadDemo(); else await importCSV()
    if (error.value || !result.value) return
  }
  windowSize.value = draftWindow.value; plotMode.value = draftPlot.value
  busy.value = true
  try { if (result.value) await seek(Math.min(position.value, maxPosition.value)) }
  finally { busy.value = false }
  if (error.value) return
  settingsSnapshot = null
  settingsOpen.value = false
  settingsDialog.value?.close()
}
defineExpose({ openSettings })
watch(() => props.active, active => { if (!active) { stop(); closeSettings() } })
onMounted(loadDemo)
onBeforeUnmount(() => { version++; stop() })
</script>

<template>
  <section class="raw-monitor">
    <main class="workspace raw-workspace">
      <section class="panel video-panel">
        <div class="panel-heading"><span class="panel-title">检测画面</span><span class="raw-chart-label">{{plotMode==='xy'?'SCAN–BEAM XY 图':'同步时域波形'}}</span></div>
        <div class="video-stage raw-stage">
          <RawSignalPlot v-if="result&&view" :view="view" :mode="plotMode" :units="result.units"/>
          <div v-else class="raw-empty">{{busy?'正在处理数据…':'请在设置中选择数据源'}}<button v-if="!busy" class="btn btn-muted" @click="openSettings">打开设置</button></div>
          <div v-if="error&&!settingsOpen" class="raw-error" role="alert">{{error}}</div>
        </div>
        <div class="video-footer">
          <input v-model.number="position" aria-label="数值波形时间位置" class="progress-range raw-seek" :style="{'--progress':100*position/Math.max(.01,maxPosition)+'%'}" type="range" min="0" :max="maxPosition" step=".02" :disabled="busy||!result" @input="stop" @change="seek()"/>
          <div class="playback"><div class="playback-left">
            <button :disabled="busy||!result" title="后退一个显示窗" aria-label="后退一个显示窗" @click="seek(Math.max(0,position-windowSize))">↶</button>
            <button :disabled="busy||!result" :title="playing?'暂停回放':'继续回放'" :aria-label="playing?'暂停回放':'继续回放'" @click="togglePlay">{{playing?'Ⅱ':'▶︎'}}</button>
            <button :disabled="busy||!result" title="前进一个显示窗" aria-label="前进一个显示窗" @click="seek(position+windowSize)">↷</button>
            <span>{{view?.start_s.toFixed(2)??'0.00'}}–{{view?.end_s.toFixed(2)??'0.00'}} s / {{result?.duration_s.toFixed(2)??'0.00'}} s</span>
          </div><span class="raw-chart-label">{{windowSize*1000}} ms</span></div>
        </div>
      </section>
      <div class="right-column raw-right">
        <section class="panel raw-verdict">
          <div><div class="data-label">检测结果</div><strong :class="current?.state">{{current?labels[current.state]:result?.analysis_note?'待核实':result?'待标定':'等待数据'}}</strong></div>
          <p>{{result?.analysis_note || current?.reasons.map(k=>result!.feature_labels[k]).join('、') || (current?.state==='UNASSESSABLE'?'有效扫描段或完整窗不足':current?'未见特征超限':result?'未提供正常参考 · 暂不判定':'请选择模拟数据或导入 CSV')}}<span v-if="current?.missing_features.length">；缺失：{{current.missing_features.map(k=>result!.feature_labels[k]).join('、')}}</span></p>
        </section>
        <section class="panel raw-metrics">
          <div class="panel-heading"><span class="panel-title">检测指标</span><span class="raw-chart-label">当前值 / 参考 ± 容差</span></div>
          <div class="raw-metric-grid">
            <div v-for="(label,key) in result?.feature_labels??{}" :key="key" class="raw-metric" :class="{bad:current?.reasons.includes(key)}">
              <span>{{label}}{{key==='scan_frequency'?' (Hz)':''}}</span><b>{{fmt(current?.values[key])}}</b><small>{{fmt(result?.reference?.center[key])}} ± {{fmt(result?.reference?.limits[key])}}</small>
            </div>
          </div>
        </section>
        <section class="panel raw-history">
          <div class="panel-heading"><span class="panel-title">检测记录</span><span v-if="result" class="raw-chart-label">持续异常 {{result.counts.ALARM}} 窗</span></div>
          <div class="raw-timeline"><button v-for="w in result?.windows??[]" :key="w.start_s" :class="[w.state,{selected:current===w}]" :disabled="busy" @click="seek(w.start_s)"><span>{{w.start_s.toFixed(0)}}–{{w.end_s.toFixed(1)}} s</span><b>{{labels[w.state]}}</b></button></div>
        </section>
      </div>
    </main>
    <footer class="bottom-bar">
      <div class="file-info"><strong>{{result?.source==='synthetic'?'模拟数据 · 非实测':result?'导入数据':'原始数据'}}</strong><span v-if="result">{{result.label}} · {{result.sample_count.toLocaleString()}} 点 · {{(result.sample_rate/1000).toFixed(2)}} kSa/s<span v-if="result.acquisition"> · SCAN={{result.acquisition.scan_channel}} / BEAM={{result.acquisition.beam_channel}} · V</span></span></div>
      <div class="footer-actions">
        <button class="btn btn-primary" :disabled="busy||!result||playing" @click="togglePlay">开始回放</button>
        <button class="btn btn-danger" :disabled="!playing" @click="stop">暂停</button>
        <button class="btn btn-muted" :disabled="busy||!result" @click="exportRaw">导出数据</button>
        <button class="btn btn-muted" :disabled="!result?.windows.length" @click="exportResults">导出结果</button>
      </div>
    </footer>
    <dialog ref="settingsDialog" class="calibration-modal raw-settings" aria-labelledby="raw-settings-title" @cancel.prevent="closeSettings">
      <div class="modal-header"><h2 id="raw-settings-title">系统设置</h2><button class="modal-close" :disabled="busy" aria-label="关闭设置" @click="closeSettings">×</button></div>
      <div class="raw-settings-tabs"><button class="btn" :class="{'btn-primary':settingsTab==='source'}" :disabled="busy" @click="settingsTab='source'">数据源</button><button class="btn" :class="{'btn-primary':settingsTab==='display'}" :disabled="busy" @click="settingsTab='display'">显示选项</button></div>
      <div v-show="settingsTab==='source'" class="raw-settings-body">
        <label>数据来源<select aria-label="数据来源" v-model="sourceMode" :disabled="busy"><option value="demo">模拟数据</option><option value="csv">原始 CSV</option></select></label>
        <template v-if="sourceMode==='demo'">
          <label>模拟场景<select aria-label="模拟场景" v-model="scenario" :disabled="busy"><option v-if="!scenarios.length" value="normal">正常动态</option><option v-for="s in scenarios" :key="s.key" :value="s.key">{{s.label}}</option></select></label>
          <p class="raw-hint">{{description}}</p>
          <div class="raw-setting-grid"><label>种子<input v-model.number="seed" :disabled="busy" type="number" min="0" max="2147483647"/></label><label>时长 (s)<input v-model.number="duration" :disabled="busy" type="number" min="1" max="12" step="1"/></label><label>采样率<select v-model="sampleRate" :disabled="busy"><option :value="10000">10 kSa/s</option><option :value="20000">20 kSa/s</option><option :value="40000">40 kSa/s</option></select></label></div>
          <p class="raw-hint">模拟值使用任意单位 a.u.，正常参考来自独立仿真数据。</p>
        </template>
        <template v-else>
          <div class="raw-setting-grid"><label>SCAN 通道<select aria-label="SCAN 通道" v-model="scanChannel" :disabled="busy"><option v-for="c in channelOptions" :key="c.key" :value="c.key">{{c.label}}</option></select></label><label>BEAM 通道<select aria-label="BEAM 通道" v-model="beamChannel" :disabled="busy"><option v-for="c in channelOptions" :key="c.key" :value="c.key">{{c.label}}</option></select></label></div>
          <p class="raw-hint">通道映射用于 Wave Collector 导出的 X1/Y1/X2/Y2 列，请按实际接线选择；普通三列 CSV 按 scan/beam 列读取。</p>
          <label>待测 CSV<input aria-label="待测 CSV" :key="filePickerVersion" type="file" accept=".csv,text/csv" :disabled="busy" @change="chooseFile($event,false)"/><small>{{dataFile?.name??'未选择文件'}}</small></label>
          <label>正常参考 CSV（可选）<input aria-label="正常参考 CSV（可选）" :key="filePickerVersion+':'+(referenceFile?.name??'')" type="file" accept=".csv,text/csv" :disabled="busy" @change="chooseFile($event,true)"/><small>{{referenceFile?.name??'未提供参考时只显示波形'}}</small></label>
          <button v-if="referenceFile" class="btn btn-muted raw-clear" :disabled="busy" @click="referenceFile=null">清除正常参考</button>
          <p class="raw-hint">支持 time_s,scan,beam 或 Wave Collector 导出的 zhuru-wave-v1 CSV，最多 240000 点 / 12 MB。采集格式自动读取采样率，将 mV 换算为 V；跨触发窗口连续性未验证，当前仅查看波形。普通三列 CSV 的正常参考至少 4 s，单位与量程应一致。</p>
        </template>
      </div>
      <div v-show="settingsTab==='display'" class="raw-settings-body">
        <label>显示图形<select aria-label="显示图形" v-model="draftPlot"><option value="xy">SCAN–BEAM XY 图</option><option value="time">SCAN / BEAM 时域波形</option></select></label>
        <label>显示窗<select aria-label="显示窗" v-model="draftWindow"><option :value=".02">20 ms</option><option :value=".1">100 ms</option><option :value=".5">500 ms</option><option :value="1">1 s</option></select></label>
        <p class="raw-hint">两种图形使用同一份同步数据。时域图保留极值，XY 图成对绘点，检测使用全部原始数据。</p>
      </div>
      <p v-if="error" class="raw-settings-error" role="alert">{{error}}</p>
      <div class="modal-footer"><span>原始数据 · 本次会话生效</span><div><button class="btn btn-muted" :disabled="busy" @click="closeSettings">取消</button><button class="btn btn-primary" :disabled="busy||(settingsTab==='source'&&sourceMode==='csv'&&!dataFile)" @click="applySettings">{{busy?'处理中…':'应用'}}</button></div></div>
    </dialog>
  </section>
</template>

<style scoped>
.raw-monitor{flex:1;min-height:0;display:flex;flex-direction:column;overflow:hidden}
.raw-workspace{grid-template-columns:minmax(0,1.8fr) minmax(300px,1fr)}
.raw-stage{padding:12px;position:relative}.raw-stage :deep(canvas){height:100%;min-height:220px;border-radius:5px}
.raw-chart-label{color:#8faabd;font-size:12px}.raw-right{overflow:auto;gap:14px}.raw-verdict{padding:14px 16px;flex-shrink:0}.raw-verdict strong{display:block;font-size:28px;margin-top:6px}.raw-verdict p{font-size:12px;color:#a7bed0;line-height:1.6;margin:8px 0 0}.raw-metrics{flex-shrink:0}.raw-metric-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;padding:10px 12px}.raw-metric{display:flex;flex-direction:column;gap:5px;padding:7px 8px;border:1px solid #294357;border-radius:5px;background:#12263b;font-variant-numeric:tabular-nums}.raw-metric span{font-size:11px;color:#a7bed0}.raw-metric b{font-size:18px}.raw-metric small{font-size:10px;color:#829aaf;white-space:nowrap}.raw-metric.bad{border-color:#c24b58;color:#ff9198;background:#442631}.raw-history{min-height:140px;flex:1;display:flex;flex-direction:column}.raw-timeline{overflow:auto;display:flex;flex-direction:column;padding:6px 12px 12px;gap:5px}.raw-timeline button{display:flex;justify-content:space-between;gap:10px;padding:8px 10px;border:1px solid transparent;border-radius:4px;background:#12263b;font-size:12px}.raw-timeline button.selected{border-color:#79bad9}.raw-timeline b{font-weight:500}.REFERENCE_LIKE{color:#70d4a6}.SUSPECT{color:#f7cf78}.ALARM{color:#ff8e90}.UNASSESSABLE{color:#bdc8d2}.raw-empty{display:flex;flex-direction:column;align-items:center;gap:16px;color:#9ab5c9;font-size:14px}.raw-error{position:absolute;bottom:12px;left:12px;right:12px;background:#4b292b;color:#ffd0ca;padding:12px;border-radius:6px;font-size:13px;overflow-wrap:anywhere}.raw-seek{accent-color:#38afbc}.raw-settings{width:min(720px,94vw);padding:0;color:#eaf2fa;max-height:90vh}.raw-settings:not([open]){display:none}.raw-settings::backdrop{background:#0009}.raw-settings-tabs{display:flex;gap:12px;padding:10px 16px}.raw-settings-body{padding:14px 20px;overflow:auto;display:flex;flex-direction:column;gap:12px}.raw-settings-body label{display:flex;flex-direction:column;gap:6px;color:#c3d8e8;font-size:12px}.raw-settings-body input,.raw-settings-body select{width:100%;min-width:0;border:1px solid #36546b;border-radius:4px;padding:7px 8px;color:#edf5fa;background:#091623;font:inherit}.raw-setting-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}.raw-hint{color:#9fb2c4;font-size:12px;line-height:1.6;margin:0}.raw-settings-error{padding:8px 20px;color:#ffc67c;font-size:12px;overflow-wrap:anywhere}.raw-clear{align-self:flex-start}@media(max-width:1100px){.raw-metric-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-height:700px){.raw-metric-grid{gap:5px}.raw-metric{padding:5px 7px;gap:3px}.raw-verdict{padding:10px 14px}}
</style>
