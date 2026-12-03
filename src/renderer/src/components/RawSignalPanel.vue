<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import RawSignalPlot from './RawSignalPlot.vue'
import { rawDemo, rawExport, rawImport, rawScenarios, rawView, type RawResult, type RawScenario, type RawState, type RawView } from '../services/raw-signal'

const props = defineProps<{ active: boolean }>()
const scenarios = ref<RawScenario[]>([])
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
  try { apply(await rawImport(await dataFile.value.text(), referenceFile.value ? await referenceFile.value.text() : undefined)) }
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
watch(() => props.active, active => { if (!active) stop() })
onMounted(loadDemo)
onBeforeUnmount(() => { version++; stop() })
</script>

<template>
  <section class="raw-panel">
    <div class="raw-controls">
      <label>模拟场景<select v-model="scenario" :disabled="busy"><option v-if="!scenarios.length" value="normal">正常动态</option><option v-for="s in scenarios" :key="s.key" :value="s.key">{{s.label}}</option></select></label>
      <label>种子<input v-model.number="seed" :disabled="busy" type="number" min="0" max="2147483647"/></label>
      <label>时长 (s)<input v-model.number="duration" :disabled="busy" type="number" min="1" max="12" step="1"/></label>
      <label>采样率<select v-model="sampleRate" :disabled="busy"><option :value="10000">10 kSa/s</option><option :value="20000">20 kSa/s</option><option :value="40000">40 kSa/s</option></select></label>
      <button class="btn btn-primary" :disabled="busy" @click="loadDemo">{{busy?'处理中…':'生成并检测'}}</button>
      <span class="raw-hint">{{description}}</span>
    </div>
    <details class="raw-import"><summary>导入原始 CSV</summary><div class="raw-controls">
      <label>待测 CSV<input type="file" accept=".csv,text/csv" :disabled="busy" @change="chooseFile($event,false)"/></label>
      <label>正常参考 CSV（可选）<input type="file" accept=".csv,text/csv" :disabled="busy" @change="chooseFile($event,true)"/></label>
      <button class="btn btn-primary" :disabled="busy||!dataFile" @click="importCSV">导入并分析</button>
    </div><p>表头：time_s,scan,beam；两通道同步、等间隔，时间为秒。单份最多 240000 点 / 12 MB。参考需为已确认正常的数据，至少 4 s，量程和单位须与待测数据一致；未选参考时仅显示波形。导入不会套用模拟参考。</p></details>
    <p v-if="error" class="raw-error" role="alert">{{error}}</p>
    <template v-if="result&&view">
      <div class="raw-meta"><strong :class="result.source">{{result.source==='synthetic'?'模拟数据 · 非实测':'导入数据'}}</strong><span>{{result.label}} · {{result.sample_count.toLocaleString()}} 点 · {{(result.sample_rate/1000).toFixed(2)}} kSa/s · {{result.duration_s.toFixed(2)}} s</span><span>{{result.reference ? (result.reference.source==='synthetic'?'独立正常仿真参考':'本次导入正常参考') : '未提供正常参考 · 暂不判定'}}</span></div>
      <div class="raw-plots">
        <section><h3>同步时域波形</h3><RawSignalPlot :view="view" mode="time" :units="result.units"/></section>
        <section><h3>SCAN–BEAM XY 图 <small>同一时刻成对绘点</small></h3><RawSignalPlot :view="view" mode="xy" :units="result.units"/></section>
      </div>
      <div class="raw-controls raw-playback">
        <button class="btn btn-muted" :disabled="busy" @click="togglePlay">{{playing?'暂停':'回放'}}</button>
        <input v-model.number="position" aria-label="数值波形时间位置" class="raw-seek" type="range" min="0" :max="maxPosition" step=".02" :disabled="busy" @input="stop" @change="seek()"/>
        <span>{{view.start_s.toFixed(2)}}–{{view.end_s.toFixed(2)}} s</span>
        <label>显示窗<select v-model="windowSize" :disabled="busy" @change="seek()"><option :value=".02">20 ms</option><option :value=".1">100 ms</option><option :value=".5">500 ms</option><option :value="1">1 s</option></select></label>
      </div>
      <div class="raw-hint">绘图保留极值，XY 最多显示 12000 对同步点；检测使用全部原始数据。坐标范围在本次数据内固定。</div>
      <div class="raw-results-heading"><h3>逐秒检测结果</h3><span>接近参考 {{result.counts.REFERENCE_LIKE}} · 异常候选 {{result.counts.SUSPECT}} · 持续异常 {{result.counts.ALARM}} · 无法判定 {{result.counts.UNASSESSABLE}}</span><div><button class="btn btn-muted" :disabled="busy" @click="exportRaw">导出原始 CSV</button> <button class="btn btn-muted" :disabled="!result.windows.length" @click="exportResults">导出检测结果</button></div></div>
      <div class="raw-timeline"><button v-for="w in result.windows" :key="w.start_s" :class="[w.state,{selected:current===w}]" :disabled="busy" @click="seek(w.start_s)">{{w.start_s.toFixed(0)}}–{{w.end_s.toFixed(1)}} s · {{labels[w.state]}}</button></div>
      <template v-if="current">
        <p class="raw-verdict"><b :class="current.state">{{labels[current.state]}}</b> · {{current.reasons.map(k=>result!.feature_labels[k]).join('、') || (current.state==='UNASSESSABLE'?'有效扫描段或完整窗不足':'未见特征超限')}} <span v-if="current.missing_features.length">；缺失：{{current.missing_features.map(k=>result!.feature_labels[k]).join('、')}}</span></p>
        <div class="raw-table-wrap"><table><thead><tr><th>指标</th><th>当前窗口</th><th>参考中心 ± 容差</th></tr></thead><tbody><tr v-for="(label,key) in result.feature_labels" :key="key" :class="{exceeded:current.reasons.includes(key)}"><td>{{label}}{{key==='scan_frequency'?' (Hz)':''}}</td><td>{{fmt(current.values[key])}}</td><td>{{fmt(result.reference?.center[key])}} ± {{fmt(result.reference?.limits[key])}}</td></tr></tbody></table></div>
      </template>
      <p class="raw-hint">除频率外，检测特征采用固定参考归一化。连续两个完整 1 s 窗超限确认持续异常。此页是离线数值实验台；参考和数据仅在本次后端会话内保留，模拟结果不代表现场准确率。</p>
    </template>
    <div v-else class="raw-empty">{{busy?'正在生成双通道数据与计算检测特征…':'生成模拟数据，或导入同步 SCAN/BEAM CSV。'}}</div>
  </section>
</template>

<style scoped>
.raw-panel{flex:1;min-height:0;overflow:auto;padding:16px 20px;background:#0c1824;color:#dce7f0;font-size:13px}
.raw-controls{display:flex;align-items:flex-end;gap:12px;flex-wrap:wrap}.raw-controls label{display:flex;flex-direction:column;gap:5px}.raw-controls input:not([type=file]):not([type=range]),.raw-controls select{border:1px solid #3a536a;background:#132738;color:#eaf1f7;border-radius:5px;padding:7px;max-width:190px}.raw-controls input[type=number]{width:90px}
.raw-hint{color:#9fb2c4;font-size:12px;line-height:1.6}.raw-import{margin:12px 0;padding:10px 12px;background:#132536;border-radius:7px}.raw-import summary{cursor:pointer}.raw-import .raw-controls{margin-top:12px}.raw-import p{color:#b0c1d0;line-height:1.6}.raw-meta{display:flex;gap:18px;flex-wrap:wrap;align-items:center;margin:16px 0}.raw-meta strong{padding:5px 9px;border-radius:4px;background:#29455a}.raw-meta .synthetic{color:#ffd595;background:#4b3824}.raw-plots{display:grid;grid-template-columns:1.12fr 1fr;gap:16px}.raw-plots section{min-width:0}.raw-panel h3{margin:0 0 9px;font-size:14px;font-weight:600}.raw-panel h3 small{font-weight:400;color:#a8bccd;margin-left:8px}.raw-playback{align-items:center;margin:12px 0}.raw-playback label{flex-direction:row;align-items:center}.raw-seek{flex:1;min-width:140px;accent-color:#38afbc}.raw-results-heading{display:flex;align-items:center;gap:16px;flex-wrap:wrap;margin:20px 0 10px}.raw-results-heading h3{margin:0}.raw-results-heading>div{margin-left:auto}.raw-timeline{display:flex;flex-wrap:wrap;gap:6px}.raw-timeline button{padding:8px 10px;border:1px solid transparent;border-radius:5px;cursor:pointer}.REFERENCE_LIKE{color:#83d7b3;background:#173e34}.SUSPECT{color:#f7d07c;background:#453919}.ALARM{color:#ffb1ac;background:#522c2c}.UNASSESSABLE{color:#c7d0d8;background:#33404c}.raw-timeline button.selected{border-color:#edf4fa}.raw-verdict{line-height:1.7}.raw-verdict b{padding:4px 6px;border-radius:4px}.raw-table-wrap{max-height:240px;overflow:auto;border:1px solid #2c4153;border-radius:6px}.raw-panel table{width:100%;border-collapse:collapse;text-align:left;font-variant-numeric:tabular-nums}.raw-panel th{position:sticky;top:0;background:#203344}.raw-panel th,.raw-panel td{padding:8px 12px;border-bottom:1px solid #273b4d}.raw-panel tr.exceeded td{color:#ffb6a5;background:#38282a}.raw-error{background:#4b292b;color:#ffd0ca;padding:12px;border-radius:6px;overflow-wrap:anywhere}.raw-empty{padding:80px 20px;text-align:center;color:#a5bacb}@media(max-width:900px){.raw-plots{grid-template-columns:1fr}}
</style>
