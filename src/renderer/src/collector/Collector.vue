<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { recordings, type MonitorBlock, type RecorderStatus, type RecentCapture } from '../services/recordings'
import { ElMessage, ElButton, ElCheckbox, ElCheckboxGroup, ElIcon, ElInput, ElInputNumber, ElSelect,
  ElOption, ElSegmented, ElSlider, ElSwitch } from 'element-plus'
import 'element-plus/dist/index.css'
import './collector.css'
import PlaybackPanel from './PlaybackPanel.vue'
import SplineControls from '../components/SplineControls.vue'
import {
  Monitor, Back, FolderOpened, VideoPlay, VideoPause,
  Download, ArrowDown, ArrowUp, Setting, Aim, Delete
} from '@element-plus/icons-vue'
import type { AcqEvent, RecordingConfig, ExportConfig } from '../../../shared/collector'
import { supportedSampleRates, preferredSampleRate } from './sampleRates'
import { defaultHardwareRanges, hardwareBlockSizes, hardwareRangeOptions, validHardwareBlockSize } from '../../../shared/hardwareRanges'
import { InjectorCRT, injectorDefaults, type InjectorConfig } from './injectorCRT'
import type { CrtRunConfig, PointWindowConfig } from '../../../shared/injectorConfig'
import {
  ScopeHistory, defaultScopeDisplay, TIME_DIV_SECONDS, VOLTS_DIV,
  scopeWindow, projectSamples, projectEnvelope, autoVoltsPerDiv, divisionLabel, scopeY,
  stepScopeTimeDivision
} from './scopeDisplay'

type Channel = { id: number; enabled: boolean; name: string; color: string }
type LogLevel = 'info' | 'warn' | 'error'

const channels = reactive<Channel[]>([
  { id: 0, enabled: true, name: 'X1', color: '#48c6e8' },
  { id: 1, enabled: true, name: 'Y1', color: '#f1b85d' },
  { id: 2, enabled: false, name: 'X2', color: '#a58af7' },
  { id: 3, enabled: false, name: 'Y2', color: '#6add9a' }
])
const form = reactive<RecordingConfig>({
  source: 'mock', output: '', mask: 3, rate: 1_000_000, blockSize: hardwareBlockSizes[0],
  segmentSeconds: 60, segmentMb: 128, unit: 'mV', names: channels.map(c => c.name),
  rangeIndices: defaultHardwareRanges()
})
const splitter = reactive<ExportConfig>({
  input: '', output: '', mask: 3, start: 0, count: 0, pointsPerFile: 100000, unit: 'mV'
})

const props=defineProps<{
  token:string;session:string|null;playing:boolean;monitorError:string;recorder?:RecorderStatus;changing:boolean;detecting:boolean;recent:RecentCapture[]
}>()
const pre=defineModel<boolean>('pre',{required:true})
const emit=defineEmits<{back:[];stage:[target:HTMLElement|null];toggleDisplay:[];toggleRecord:[];disconnect:[];remember:[item:RecentCapture]}>()
const shared = ref(Boolean(props.session))
const page=ref<'capture'|'playback'|'settings'|'splitter'>('capture')
const scopeMode = ref<'monitor' | 'overlay' | 'stack' | 'xy' | 'injector'>(props.session?'monitor':'overlay')
const monitorView = computed(() => scopeMode.value === 'monitor')
const monitorStage = ref<HTMLElement|null>(null)
watch(monitorStage, target => emit('stage',target), {flush:'post'})
const modes = computed(() => [
  ...(shared.value ? [{ label:'检测画面', value:'monitor' }] : []),
  { label:'叠加', value:'overlay' }, { label:'分轨', value:'stack' },
  { label:'XY', value:'xy', disabled:selected.value.length<2 },
  { label:'注入机', value:'injector', disabled:shared.value && !ttlReady.value }
])
const injector = reactive<InjectorConfig>({ ...injectorDefaults, ttlMode:'active_low', ttlThresholdV:0.2 })
const xyAppearance = reactive<InjectorConfig>({
  ...injectorDefaults, ttlMode: 'unverified', debugCandidate: 'raw',
  centerXV: 0, centerYV: 0, pixelsPerVX: 160, pixelsPerVY: 160,
  brightness: 1.2, pointSizePx: 1, background: 'dark'
})
const xyWindow = reactive<PointWindowConfig>({ windowMode: 'count', pointLimit: 20000, windowSeconds: 2.5 })
const injectorWindow = reactive<PointWindowConfig>({ windowMode: 'count', pointLimit: 100000, windowSeconds: 2.5 })
const isPointMode = computed(() => scopeMode.value === 'xy' || scopeMode.value === 'injector')
const activeAppearance = computed(() => scopeMode.value === 'injector' ? injector : xyAppearance)
const activeWindow = computed(() => scopeMode.value === 'injector' ? injectorWindow : xyWindow)
const pointHeld = ref(false)
const xyGrid = ref(true)
const injectorGrid = ref(false)
const activePointGrid = computed({
  get: () => scopeMode.value === 'injector' ? injectorGrid.value : xyGrid.value,
  set: (value: boolean) => {
    if (scopeMode.value === 'injector') injectorGrid.value = value
    else xyGrid.value = value
  }
})
const cloudRequest = ref(0)
const clearToken = ref(0)
const retained = reactive({ points: 0, inView: 0, pixels: 0, seconds: 0, limited: false })
const cloudBounds = ref<[number, number, number, number] | null>(null)
const cloudHasData = ref(false)
const needsReplay = ref(false)
const lastReplayMode = ref<'xy' | 'injector'>('injector')
const crt = new InjectorCRT()
const crtCounts = reactive({ dropped: 0 })
let lastDisplayLossLog = 0
const crtFullFrame = ref(false)
const crtGeneration = ref(0)
// The single native point-cloud worker follows the selected view. A request
// ID rejects stale frames while geometry, gate or retention settings change.
function cloudConfig(): CrtRunConfig {
  const useInjector = scopeMode.value === 'injector' && ttlReady.value
  const appearance = useInjector ? injector : xyAppearance
  const retention = useInjector ? injectorWindow : xyWindow
  return {
    ...appearance, ...retention,
    xChannel: useInjector ? injector.xChannel : xyX.value,
    yChannel: useInjector ? injector.yChannel : xyY.value,
    ttlMode: useInjector ? injector.ttlMode : 'unverified',
    debugCandidate: useInjector ? injector.debugCandidate : 'raw',
    rasterWidth: 800, rasterHeight: 500,
    requestId: cloudRequest.value, clearToken: clearToken.value,
    active: scopeMode.value === 'xy' || useInjector
  }
}
const crtGeometryKey = computed(() => {
  const c = cloudConfig()
  return JSON.stringify([
    c.active, c.xChannel, c.yChannel, c.ttlChannel, c.ttlMode, c.debugCandidate,
    c.ttlThresholdV, c.ttlDelaySamples, c.centerXV, c.centerYV,
    c.pixelsPerVX, c.pixelsPerVY, c.invertX, c.invertY,
    c.windowMode, c.pointLimit, c.windowSeconds, c.clearToken
  ])
})
const crtReconfiguring = ref(false)
let crtChangeTimer: ReturnType<typeof setTimeout> | undefined
function boundedCenter(v: number) { return Math.max(-100, Math.min(100, Number(v.toFixed(4)))) }
function panCrt(dx: number, dy: number) {
  if (pointHeld.value || replaying.value) return
  const a = activeAppearance.value
  a.centerXV = boundedCenter(a.centerXV - dx / ((a.invertX ? -1 : 1) * a.pixelsPerVX))
  a.centerYV = boundedCenter(a.centerYV + dy / ((a.invertY ? -1 : 1) * a.pixelsPerVY))
}
function zoomCrt(factor: number, axis: 'both' | 'x' | 'y' = 'both') {
  if (pointHeld.value || replaying.value) return
  const a = activeAppearance.value
  if (axis !== 'y') a.pixelsPerVX = Math.min(2000, Math.max(1, Math.round(a.pixelsPerVX * factor)))
  if (axis !== 'x') a.pixelsPerVY = Math.min(2000, Math.max(1, Math.round(a.pixelsPerVY * factor)))
}
function resetCrtPosition() {
  if (pointHeld.value || replaying.value) return
  activeAppearance.value.centerXV = 0
  activeAppearance.value.centerYV = 0
}
function autoPointFit() {
  if (pointHeld.value || replaying.value) return
  const b = cloudBounds.value
  if (!b) { ElMessage.warning('暂无可适配的有效点'); return }
  const a = activeAppearance.value
  a.centerXV = boundedCenter((b[0] + b[1]) / 2)
  a.centerYV = boundedCenter((b[2] + b[3]) / 2)
  // Uniform one-shot fit; users can then adjust the two axes independently.
  const scale = Math.min(720 / Math.max(1e-6, b[1] - b[0]), 450 / Math.max(1e-6, b[3] - b[2]))
  a.pixelsPerVX = a.pixelsPerVY = Math.max(1, Math.min(2000, Math.floor(scale)))
}
function clearPointCloud() {
  pointHeld.value = false
  resetInjectorView()
  clearToken.value = (clearToken.value + 1) % 2147483647
  needsReplay.value = !live.value && Boolean(lastReplayPath.value)
}
function swapXY() {
  if (pointHeld.value || replaying.value) return
  const previous = xyX.value
  xyX.value = xyY.value
  xyY.value = previous
}
const dragPreview = reactive({ x: 0, y: 0 })
let dragPoint: { id: number, x: number, y: number, dx: number, dy: number } | null = null
function pointDragStart(e: PointerEvent) {
  if (!isPointMode.value || e.button !== 0 || pointHeld.value || replaying.value) return
  const el = e.currentTarget as HTMLCanvasElement
  el.setPointerCapture(e.pointerId)
  dragPoint = { id: e.pointerId, x: e.clientX, y: e.clientY, dx: 0, dy: 0 }
}
function pointDragMove(e: PointerEvent) {
  if (!dragPoint || e.pointerId !== dragPoint.id) return
  dragPoint.dx = e.clientX - dragPoint.x
  dragPoint.dy = e.clientY - dragPoint.y
  // Move the existing raster as a visual preview. Reproject real samples
  // just once on release, rather than spending native CPU on every mousemove.
  dragPreview.x = dragPoint.dx
  dragPreview.y = dragPoint.dy
}
function pointDragEnd(e: PointerEvent) {
  if (!dragPoint || e.pointerId !== dragPoint.id) return
  const drag = dragPoint; dragPoint = null
  dragPreview.x = dragPreview.y = 0
  const el = e.currentTarget as HTMLCanvasElement
  if (el.hasPointerCapture(e.pointerId)) el.releasePointerCapture(e.pointerId)
  const rect = el.getBoundingClientRect()
  const scale = Math.min(rect.width / 800, rect.height / 500) || 1
  if (Math.abs(drag.dx) + Math.abs(drag.dy) > 2) panCrt(drag.dx / scale, drag.dy / scale)
}
function pointDragCancel() { dragPoint = null; dragPreview.x = dragPreview.y = 0 }
function onPointWheel(e: WheelEvent) {
  if (!isPointMode.value) { onScopeWheel(e); return }
  e.preventDefault()
  const d = e.deltaY || e.deltaX
  if (!d) return
  zoomCrt(d < 0 ? 1.15 : 1 / 1.15, e.shiftKey ? 'x' : e.ctrlKey ? 'y' : 'both')
}
const ttlReady = computed(() => {
  const ids = [injector.xChannel, injector.yChannel, injector.ttlChannel]
  const mask = previewSourceMask.value ?? selectedMask.value
  return new Set(ids).size === 3 && ids.every(id => id>=0 && (mask & (1 << id)))
})
const ttlStatusText = computed(() => {
  if (!ttlReady.value) return shared.value ? '当前采集缺少 TTLB，请切换到 XY 查看' : '请在通道设置中启用 X / Y / TTL 三路输入'
  if (injector.ttlMode === 'sync_pulse') return '同步脉冲模式尚未标定，禁止电平门控'
  if (injector.ttlMode === 'unverified')
    return injector.debugCandidate === 'none' ? 'TTLB 未校验：默认不绘制可见轨迹' :
      'TTLB 未校验 · 当前为诊断候选点云'
  return '按已选择的 TTL 电平门控 · 请以现场 CRT 校验极性'
})
function resetInjectorView() {
  crt.reset()
  retained.points = retained.inView = retained.pixels = retained.seconds = 0
  retained.limited = false
  cloudBounds.value = null
  cloudHasData.value = false
  crtCounts.dropped = 0
  scheduleDraw()
}
function syncInjectorStats() {
  crtCounts.dropped = crt.stats.clippedSamples
}
const xyX = ref(0)
const xyY = ref(1)
const showLog = ref(false)
const bridgeReady = ref(false)
const nativeAvailable = ref(false)
const live = ref(false)
const starting = ref(false)
const completed = ref('')
const displayOnly = ref(false)
const stopping = ref(false)
const exporting = ref(false)
const replaying = ref(false)
const lastReplayPath = ref('')
const previewSourceMask = ref<number | null>(null)
const actualRate = ref(0)
const sharedBlockSize = ref(0)
const captured = ref(0)
const written = ref(0)
const pending = ref(0)
const displayPending = ref(0)
const freeDiskGb = ref<number | null>(null)
const elapsed = ref(0)
const sessionPath = ref('')
const errorText = ref('')
const history = ref<{ at: string; message: string; level: LogLevel }[]>([])
const exportSelections = ref<number[]>([0, 1])

const selected = computed(() => channels.filter(ch => ch.enabled))
const selectedMask = computed(() => channels.reduce((v, ch) => v | (ch.enabled ? 1 << ch.id : 0), 0))
const rates = computed(() => supportedSampleRates(form.source, selectedMask.value))
const rateOptions = computed(() => rates.value.map(rate => ({ value: rate, label: formatRate(rate) })))
const displayRate = computed(() => formatRate(actualRate.value || form.rate))

const previewFrameCount = ref(0)
const previewStart = ref(0)
const scopeHistory = new ScopeHistory(180)
const scopeDisplay = reactive(defaultScopeDisplay())
const held = computed(() => monitorView.value ? !props.playing : isPointMode.value ? pointHeld.value : scopeDisplay.held)
function toggleDisplay(){
  if(monitorView.value)emit('toggleDisplay')
  else if(isPointMode.value)pointHeld.value=!pointHeld.value
  else scopeDisplay.held=!scopeDisplay.held
}
const scopeHasGaps = ref(false)
const timeDivOptions = TIME_DIV_SECONDS.map(value => ({
  value, label: value === 0 ? '自动' : formatDuration(value) + '/格'
}))
const displayUnit = ref<'自动' | 'V' | 'mV'>('自动')
const scaleUnit = computed(() => shared.value && form.source === 'mock' ? 'a.u.' : displayUnit.value)
const voltageDivOptions = computed(() => VOLTS_DIV.map(value => ({
  value, label: value === 0 ? '自动' : divisionLabel(value, scaleUnit.value)
})))
function autoScope() {
  if (isPointMode.value) { autoPointFit(); return }
  scopeDisplay.secondsPerDiv = 0
  scopeDisplay.horizontalShiftDiv = 0
  for (let id = 0; id < 4; id++) {
    scopeDisplay.voltsPerDiv[id] = 0
    scopeDisplay.centerVolts[id] = 0
  }
  scheduleDraw()
}
function onScopeWheel(event: WheelEvent) {
  if (scopeMode.value !== 'overlay' && scopeMode.value !== 'stack') return
  if (!scopeHistory.latest) return
  const delta = event.deltaY || event.deltaX
  if (!delta) return
  event.preventDefault()
  if (event.shiftKey) {
    scopeDisplay.horizontalShiftDiv = Math.max(0, Math.min(50,
      scopeDisplay.horizontalShiftDiv + (delta > 0 ? 1 : -1)))
  } else {
    scopeDisplay.secondsPerDiv = stepScopeTimeDivision(
      scopeDisplay.secondsPerDiv, scopeHistory.latest, delta > 0 ? 1 : -1)
  }
}
function onScopeKeydown(event: KeyboardEvent) {
  if (event.key==='Escape' && event.target===document.body) { escape(event);return }
  if (page.value !== 'capture' ||
      event.ctrlKey || event.metaKey || event.altKey || event.repeat) return
  const target = event.target
  if (target instanceof HTMLElement &&
      (target.isContentEditable || target.closest(
        'input, textarea, select, button, [role="combobox"], [role="slider"]'))) return
  if (event.code === 'Space') {
    event.preventDefault()
    toggleDisplay()
  } else if (monitorView.value) return
  else if (event.code === 'KeyA') autoScope()
  else if (event.code === 'KeyG') {
    if (isPointMode.value) activePointGrid.value = !activePointGrid.value
    else scopeDisplay.showGrid = !scopeDisplay.showGrid
  }
}
function clearScope() {
  scopeHistory.clear()
  scopeHasGaps.value = false
}
let previewChannels: number[] = []
let unsubscribe: (() => void) | undefined
let resizeObserver: ResizeObserver | undefined
let framePending = false
const scopeCanvas = ref<HTMLCanvasElement | null>(null)
const scopeViewport = ref<HTMLDivElement | null>(null)

function formatRate(rate: number): string {
  if (rate >= 1e9) return `${Number((rate / 1e9).toFixed(3))} GSa/s`
  if (rate >= 1e6) return `${Number((rate / 1e6).toFixed(3))} MSa/s`
  if (rate >= 1e3) return `${Number((rate / 1e3).toFixed(3))} kSa/s`
  return `${Number(rate.toFixed(2))} Sa/s`
}
function formatCount(n: number): string { return Math.max(0, n).toLocaleString('zh-CN') }
function formatSeconds(n: number): string {
  const s = Math.max(0, Math.floor(n))
  return `${String(Math.floor(s / 3600)).padStart(2, '0')}:${String(Math.floor(s % 3600 / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
}
function formatDuration(s: number): string {
  if (s >= 1) return `${Number(s.toFixed(2))} s`
  if (s >= 0.001) return `${Number((s * 1000).toFixed(2))} ms`
  return `${Number((s * 1e6).toFixed(2))} μs`
}
function log(message: string, level: LogLevel = 'info') {
  history.value.unshift({ at: new Date().toLocaleTimeString('zh-CN', { hour12: false }), message, level })
  history.value = history.value.slice(0, 100)
  if (level === 'error') errorText.value = message
}
function scheduleDraw() {
  if (framePending) return
  framePending = true
  requestAnimationFrame(drawScope)
}
function drawScope() {
  framePending = false
  const canvas = scopeCanvas.value
  if (!canvas) return
  const bounds = canvas.getBoundingClientRect()
  const width = Math.max(160, bounds.width)
  const height = Math.max(160, bounds.height)
  const dpr = Math.max(1, Math.min(2, window.devicePixelRatio || 1))
  // Do not recreate the potentially multi-megabyte backing buffer on every preview.
  const pixelWidth = Math.round(width * dpr)
  const pixelHeight = Math.round(height * dpr)
  if (canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
    canvas.width = pixelWidth
    canvas.height = pixelHeight
  }
  const ctx = canvas.getContext('2d')
  if (!ctx) return
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
  if (isPointMode.value) {
    const a = activeAppearance.value
    ctx.fillStyle = a.background === 'white' ? '#ffffff' : '#070d0f'
    ctx.fillRect(0, 0, width, height)
    crt.paint(ctx, width, height, a)
    if (activePointGrid.value) {
      const scale = Math.min(width / 800, height / 500)
      const rw = 800 * scale, rh = 500 * scale
      const ox = (width - rw) / 2, oy = (height - rh) / 2
      ctx.save()
      ctx.lineWidth = 1
      for (let i = 0; i <= 10; i++) {
        ctx.strokeStyle = a.background === 'white'
          ? (i === 5 ? 'rgba(40,70,60,.22)' : 'rgba(40,70,60,.10)')
          : (i === 5 ? 'rgba(140,180,166,.23)' : 'rgba(140,180,166,.09)')
        ctx.beginPath()
        ctx.moveTo(ox + rw * i / 10, oy)
        ctx.lineTo(ox + rw * i / 10, oy + rh)
        ctx.stroke()
      }
      for (let i = 0; i <= 8; i++) {
        ctx.strokeStyle = a.background === 'white'
          ? (i === 4 ? 'rgba(40,70,60,.22)' : 'rgba(40,70,60,.10)')
          : (i === 4 ? 'rgba(140,180,166,.23)' : 'rgba(140,180,166,.09)')
        ctx.beginPath()
        ctx.moveTo(ox, oy + rh * i / 8)
        ctx.lineTo(ox + rw, oy + rh * i / 8)
        ctx.stroke()
      }
      ctx.restore()
    }
    ctx.textAlign = 'left'
    ctx.font = '12px "Microsoft YaHei UI", system-ui, sans-serif'
    ctx.fillStyle = a.background === 'dark' ? '#ffbe87' : '#985013'
    if (scopeMode.value === 'injector' &&
        (injector.ttlMode === 'unverified' || injector.ttlMode === 'sync_pulse' || !ttlReady.value))
      ctx.fillText(ttlStatusText.value, 16, 23)
    else if (!cloudHasData.value && (shared.value||live.value||replaying.value||lastReplayPath.value)) {
      ctx.textAlign = 'center'
      ctx.fillStyle = a.background === 'dark' ? '#91a9bb' : '#506070'
      ctx.fillText('等待有效同步点', width / 2, height / 2)
      ctx.textAlign = 'left'
    }
    return
  }
  ctx.fillStyle = '#0a101a'
  ctx.fillRect(0, 0, width, height)
  const left = 22, right = width - 23, top = 22, bottom = height - 29
  const gridWidth = right - left, gridHeight = bottom - top
  const stack = scopeMode.value === 'stack'
  const drawGrid = (lanes: number) => {
    if (!scopeDisplay.showGrid) return
    ctx.lineWidth = 1
    for (let x = 0; x <= 10; x++) {
      const px = left + x * gridWidth / 10
      ctx.strokeStyle = x === 5 ? 'rgba(108,139,170,.23)' : 'rgba(91,123,149,.115)'
      ctx.beginPath(); ctx.moveTo(px + .5, top); ctx.lineTo(px + .5, bottom); ctx.stroke()
    }
    // 分轨时每轨独立八格，网格间距与电压换算使用同一分母。
    for (let y = 0; y <= 8 * lanes; y++) {
      const py = top + y * gridHeight / (8 * lanes)
      ctx.strokeStyle = y % 8 === 4 ? 'rgba(108,139,170,.23)' : 'rgba(91,123,149,.115)'
      ctx.beginPath(); ctx.moveTo(left, py + .5); ctx.lineTo(right, py + .5); ctx.stroke()
    }
  }
  ctx.fillStyle = '#60748b'
  ctx.font = '11px Consolas, Menlo, monospace'
  const newest = scopeHistory.latest
  const windowRange = scopeWindow(newest, scopeDisplay.secondsPerDiv,
    scopeDisplay.horizontalShiftDiv)
  if (!windowRange) {
    drawGrid(stack ? Math.max(1, selected.value.length) : 1)
    ctx.fillStyle = '#5d7289'
    ctx.textAlign = 'center'
    ctx.font = '13px "Microsoft YaHei UI", system-ui, sans-serif'
    if(shared.value || live.value || starting.value)ctx.fillText('等待采样数据', width / 2, height / 2)
    ctx.textAlign = 'left'
    return
  }
  ctx.fillStyle = '#60748b'
  const shift = Math.max(0, scopeDisplay.horizontalShiftDiv)
  ctx.fillText('-' + formatDuration((shift + 10) * windowRange.secondsPerDiv),
    left, height - 10)
  ctx.textAlign = 'right'
  ctx.fillText(shift > 0 ? '-' + formatDuration(shift * windowRange.secondsPerDiv)
    : '0', right, height - 10)
  ctx.textAlign = 'left'
  // Pixel-column envelopes preserve observed extrema and omit unobserved time
  // ranges. Never join independently triggered SDK windows.
  const plotColumns = Math.max(1, Math.min(4096,Math.floor(gridWidth*dpr)))
  const plots = previewChannels.map(id => ({
    id, p: newest?.raw ? projectSamples(scopeHistory.slices, id, windowRange, plotColumns, scopeDisplay.centerVolts[id])
      : projectEnvelope(scopeHistory.slices, id, windowRange, plotColumns, scopeDisplay.centerVolts[id])
  })).filter(item => item.p.covered > 0)
  drawGrid(stack ? Math.max(1, plots.length) : 1)
  if (!plots.length) {
    ctx.fillStyle = '#5d7289'
    ctx.textAlign = 'center'
    ctx.fillText('当前时间范围没有预览数据', width / 2, height / 2)
    ctx.textAlign = 'left'
    return
  }
  const globalPeak = Math.max(...plots.map(({p}) => p.peak))
  const laneCount = stack ? plots.length : 1
  plots.forEach(({ id, p }, lane) => {
    const laneHeight = gridHeight / laneCount
    const laneTop = top + (stack ? lane * laneHeight : 0)
    const center = laneTop + laneHeight / 2
    const manual = scopeDisplay.voltsPerDiv[id]
    const voltsDiv = manual > 0 ? manual : autoVoltsPerDiv(stack ? p.peak : globalPeak)
    const pixelsDiv = laneHeight / 8
    const color = channels[id].color
    ctx.save()
    ctx.beginPath()
    ctx.rect(left, laneTop, gridWidth, laneHeight)
    ctx.clip()
    ctx.strokeStyle = color
    ctx.globalAlpha = .92
    ctx.lineWidth = newest?.raw ? 1 : 1.2
    ctx.lineJoin = ctx.lineCap = 'round'
    ctx.beginPath()
    for (const points of p.paths) {
      for (let i = 0; i < points.length; i += 2) {
        const px = left + points[i] * gridWidth / plotColumns
        const py = scopeY(points[i+1], scopeDisplay.centerVolts[id], voltsDiv, center, pixelsDiv)
        if (i === 0) ctx.moveTo(px, py)
        if (i > 0 || points.length === 2) ctx.lineTo(px, py)
      }
    }
    ctx.stroke()
    ctx.restore()
    const scaleLabel = divisionLabel(voltsDiv, scaleUnit.value)
    if (!stack) {
      // 各通道允许独立手动调档，图上方按通道颜色显示实际档位。
      ctx.fillStyle = color
      ctx.font = '11px Consolas, Menlo, monospace'
      ctx.fillText('CH' + (id + 1) + '  ' + scaleLabel, left + lane * gridWidth / plots.length, 15)
    } else {
      ctx.fillStyle = color
      ctx.font = '11px Consolas, Menlo, monospace'
      ctx.fillText(channels[id].name, left + 10, laneTop + 17)
      ctx.fillStyle = '#8297ad'
      ctx.textAlign = 'right'
      ctx.fillText(scaleLabel, right - 8, laneTop + 17)
      ctx.textAlign = 'left'
      if (lane > 0) {
        ctx.strokeStyle = '#25364a'
        ctx.beginPath()
        ctx.moveTo(left, laneTop)
        ctx.lineTo(right, laneTop)
        ctx.stroke()
      }
    }
  })
}
function handleEvent(event: AcqEvent & { start_index?: number }) {
  switch (event.type) {
    case 'connecting': log('连接采集设备'); break
    case 'replay_started':
      replaying.value = true
      crtFullFrame.value = Boolean(event.crt_density_active)
      crtGeneration.value = 0
      lastDisplayLossLog = 0
      crtReconfiguring.value = false
      previewSourceMask.value = event.channel_mask ?? null
      previewChannels = channels.filter(ch => (previewSourceMask.value ?? 0) & (1 << ch.id)).map(ch => ch.id)
      actualRate.value = event.rate || 0
      captured.value = event.total_frames || 0
      previewFrameCount.value = 0
      clearScope()
      resetInjectorView()
      if (scopeMode.value === 'injector' && !event.ttl_present) log('回放文件缺少所选 TTL 通道：不绘制可信轨迹', 'warn')
      log('正在回放已保存的波形')
      break
    case 'replay_done':
      replaying.value = false
      log(`回放结束 · 渲染采样窗口 ${event.packets ?? 0} 组，显示抽样 ${formatCount(event.displayed_frames || 0)} 帧`)
      break
    case 'started':
      live.value = true; stopping.value = false; errorText.value = ''
      displayOnly.value = event.display_only === true
      crtFullFrame.value = Boolean(event.crt_density_active)
      crtGeneration.value = 0
      lastDisplayLossLog = 0
      crtReconfiguring.value = false
      sessionPath.value = event.folder || ''
      clearScope()
      resetInjectorView()
      actualRate.value = event.rate || 0
      log(displayOnly.value ? '仅显示已启动 · 不保存文件' : '采集开始')
      break
    case 'stats':
      captured.value = event.captured || 0
      written.value = event.written || 0
      pending.value = event.pending_blocks || 0
      displayPending.value = event.display_pending_blocks || 0
      if (typeof event.disk_free_bytes === 'number' && event.disk_free_bytes < 1e15)
        freeDiskGb.value = event.disk_free_bytes / 1e9
      elapsed.value = event.elapsed_s || 0
      break
    case 'crt_reconfigured':
      if ((event.request_id ?? 0) !== cloudRequest.value) break
      crtGeneration.value = event.generation ?? (crtGeneration.value + 1)
      crtReconfiguring.value = false
      resetInjectorView()
      break
    case 'crt_density':
      if (!isPointMode.value || pointHeld.value || crtReconfiguring.value ||
          (event.request_id ?? 0) !== cloudRequest.value ||
          (event.generation ?? 0) !== crtGeneration.value) break
      if (typeof event.data_base64 === 'string' && event.window_mode &&
          crt.ingestDensity({ ...event, data: event.data_base64 }, activeAppearance.value)) {
        syncInjectorStats()
        retained.points = event.retained_points ?? 0
        retained.inView = event.in_view_points ?? 0
        retained.pixels = event.occupied_pixels ?? 0
        retained.seconds = event.coverage_s ?? 0
        retained.limited = event.count_limited === true
        cloudBounds.value = event.bounds ?? null
        cloudHasData.value = true
        needsReplay.value = false
        scheduleDraw()
        if (crtCounts.dropped - lastDisplayLossLog >= 8192) {
          lastDisplayLossLog = crtCounts.dropped
          log(`显示侧遗漏 ${formatCount(crtCounts.dropped)} 帧，原始录制不受影响`, 'warn')
        }
      }
      break
    case 'preview':
      if (!scopeDisplay.held) {
        previewStart.value = event.start_index || 0
        previewFrameCount.value = event.frames || 0
        if (scopeHistory.ingest({
          start_index: event.start_index, frames: event.frames,
          rate: event.rate, data: event.data
        }, previewChannels)) {
          scopeHasGaps.value = scopeHistory.hasGaps
        }
      }
      scheduleDraw()
      break
    case 'stopped':
      captured.value = event.captured || 0; written.value = event.written || 0
      live.value = false; stopping.value = false
      log(displayOnly.value ? '仅显示已停止' : `写入完成 · ${formatCount(written.value)} 帧`)
      if (!displayOnly.value && form.source === 'hantek' && typeof event.recorded_time_pct === 'number')
        log(`记录时长占比约 ${event.recorded_time_pct.toFixed(2)}% · 跨触发连续性未验证`)
      if (!displayOnly.value && event.folder && written.value > 0) {
        completed.value = event.folder + '/metadata.json'
        emit('remember',{path:completed.value,created:Date.now(),rate:actualRate.value,frames:written.value,source:form.source})
        splitter.input=event.folder
        splitter.start=splitter.count=0
        exportSelections.value=previewChannels.slice()
        lastReplayPath.value = event.folder
        lastReplayMode.value = scopeMode.value === 'xy' ? 'xy' : 'injector'
      }
      displayOnly.value = false
      break
    case 'process_exit':
      live.value = false; stopping.value = false; displayOnly.value = false
      crtReconfiguring.value = false
      if (crtChangeTimer) clearTimeout(crtChangeTimer)
      if (event.code !== 0) log(`采集进程异常结束，代码 ${event.code}`, 'error')
      break
    case 'error':
      log(event.message || '采集错误', 'error')
      ElMessage.error(event.message || '采集错误')
      break
    case 'export_done': log(`导出 ${event.files ?? 0} 份 CSV · ${formatCount(event.frames || 0)} 帧`); break
    case 'log': log(event.message || '系统消息', 'warn'); break
  }
}
watch([rates, selectedMask], () => {
  if (!live.value && rates.value.length && !rates.value.includes(form.rate)) form.rate = preferredSampleRate(rates.value)
}, { immediate: true })
watch(displayUnit, unit => {
  // 原生录制的元数据仍只接收 V / mV，显示自动换算不改采集值。
  if (unit !== '自动') form.unit = unit
})
watch([scopeMode, scaleUnit, selectedMask], scheduleDraw)
watch(scopeDisplay, () => {
  scheduleDraw()
  try {
    const persist = { ...scopeDisplay, held: false }
    localStorage.setItem('wave-collector-scope-settings', JSON.stringify(persist))
  } catch { /* Ignore unavailable browser storage */ }
}, { deep: true })
// Geometry/TTL changes invalidate old pixel locations. Presentation-only
// brightness, persistence, size and background never clear existing points.
watch(crtGeometryKey, () => {
  if (live.value && crtFullFrame.value) {
    cloudRequest.value = (cloudRequest.value + 1) % 2147483647
    crtReconfiguring.value = true
    if (crtChangeTimer) clearTimeout(crtChangeTimer)
    crtChangeTimer = setTimeout(() => {
      if (!live.value) return
      const settings = cloudConfig()
      void window.desktop.collector.updateCrt(settings).catch(error => {
        crtReconfiguring.value = false
        log('显示标定更新失败：' + String(error), 'error')
      })
    }, 120)
  } else if (!replaying.value && isPointMode.value) {
    if (lastReplayPath.value && cloudHasData.value) {
      needsReplay.value = true
      // Reject a final old snapshot that was waiting for its IPC ACK.
      cloudRequest.value = (cloudRequest.value + 1) % 2147483647
      resetInjectorView()
    } else if (!lastReplayPath.value && cloudHasData.value) {
      resetInjectorView()
    }
  }
})
watch(scopeMode, () => {
  pointDragCancel()
  pointHeld.value = false
  resetInjectorView()
  if (isPointMode.value && !live.value && lastReplayPath.value) needsReplay.value = true
})
watch([xyAppearance, xyWindow, injectorWindow, xyGrid, injectorGrid], () => {
  try {
    localStorage.setItem('wave-collector-point-settings', JSON.stringify({
      xyAppearance, xyWindow, injectorWindow, xyGrid: xyGrid.value, injectorGrid: injectorGrid.value
    }))
  } catch { /* local settings storage unavailable */ }
  scheduleDraw()
}, { deep: true })
watch(injector, () => {
  // 保存门控和余辉设置时，不能把监控会话的物理接线写入独立采集配置。
  const saved = shared.value ? { ...injector, ...ownMapping } : injector
  try { localStorage.setItem('wave-collector-injector-settings', JSON.stringify(saved)) }
  catch { /* Settings storage may be unavailable */ }
  scheduleDraw()
}, { deep: true })
watch([xyX, xyY], () => { if (isPointMode.value) scheduleDraw() })
watch(selectedMask, () => {
  const ids = selected.value.map(ch => ch.id)
  if (!ids.includes(xyX.value)) xyX.value = ids[0] ?? 0
  if (!ids.includes(xyY.value) || xyY.value === xyX.value)
    xyY.value = ids.find(id => id !== xyX.value) ?? xyX.value
  clearScope()
  if (!ids.includes(scopeDisplay.adjustChannel))
    scopeDisplay.adjustChannel = ids[0] ?? 0
  scheduleDraw()
})
watch([page,monitorView], async () => {
  await nextTick()
  resizeObserver?.disconnect()
  if (scopeViewport.value) resizeObserver?.observe(scopeViewport.value)
  scheduleDraw()
})

const savingMonitor = computed(()=>props.recorder?.state==='recording')
const finishing = computed(()=>props.recorder?.state==='stopping')
const inputSource=computed(()=>shared.value?'monitor':form.source)
const hardwareBlocked=computed(()=>!shared.value&&form.source==='hantek'&&props.recorder?.hardware_connected)
const monitorLabel=computed(()=>props.recorder?.hardware_connected?'HT6004BX':'实时模拟')
const playback=ref<InstanceType<typeof PlaybackPanel>>()
const dialog=ref<HTMLElement>()
const pages=[
  {key:'capture',label:'实时采集',icon:Monitor},
  {key:'playback',label:'录制回放',icon:VideoPlay},
  {key:'splitter',label:'CSV 导出',icon:Download},
  {key:'settings',label:'显示设置',icon:Setting}
] as const
const recordIssue=computed(()=>{
  const state=props.recorder
  if(!state)return ''
  if(state.disconnected)return '采集离线，等待重连'
  if(!['partial','error'].includes(state.state))return ''
  const reasons:Record<string,string>={
    acquisition_gap:'采集中断',disk_full:'磁盘空间不足',queue_full:'写盘积压',rate_changed:'采样率变化',
    archive_limit:'达到录制上限',source_closed:'采集源已关闭',empty:'无有效样点',write_failed:'请检查存储设备'
  }
  const reason=reasons[state.reason]
  return [state.state==='partial'?'部分录制':'写入失败',reason,state.gaps?state.gaps+' 处断点':''].filter(Boolean).join(' · ')
})
const reviewReady=computed(()=>shared.value
  ? !!props.recorder?.id && ['complete','partial'].includes(props.recorder.state)
  : !!completed.value)
function reviewLatest(){
  if(!reviewReady.value||playback.value?.saving)return
  page.value='playback'
  if(shared.value)playback.value?.review({id:props.recorder!.id})
  else playback.value?.review({selected:completed.value,physical:true})
}
let cancelled=false, serial=0, epoch=-1, pollGeneration=0
let pollTimer:ReturnType<typeof setTimeout>|undefined
const sharedWarning=ref('')
// 跟随检测时只读已启用的物理通道，切回独立采集恢复原先的选择。
function independentMapping(){
  return {xChannel:injector.xChannel, yChannel:injector.yChannel, ttlChannel:injector.ttlChannel}
}
let ownMapping=independentMapping()
let ownXY=[xyX.value, xyY.value]
let ownRate=form.rate
let ownChannels:Channel[]=[]
function snapshotInput(){
  ownMapping=independentMapping()
  ownXY=[xyX.value,xyY.value]
  ownRate=form.rate
  ownChannels=channels.map(ch=>({...ch}))
}
function changeSource(value:'monitor'|'hantek'|'mock'){
  if(busy.value || props.changing || savingMonitor.value || finishing.value || inputSource.value===value)return
  if(value==='monitor'&&!props.session)return
  if(value==='monitor')snapshotInput()
  else if(shared.value){
    ownChannels.forEach((ch,i)=>Object.assign(channels[i],ch))
    Object.assign(injector,ownMapping)
    xyX.value=ownXY[0]
    xyY.value=ownXY[1]
    form.rate=ownRate
  }
  shared.value=value==='monitor'
  if(shared.value)scopeMode.value='monitor'
  else if(monitorView.value)scopeMode.value='overlay'
  if(value!=='monitor')form.source=value
  serial=0;epoch=-1
  errorText.value=sharedWarning.value=lastReplayPath.value=''
  actualRate.value=captured.value=written.value=pending.value=elapsed.value=previewFrameCount.value=0
  sharedBlockSize.value=0
  sessionPath.value=''
  freeDiskGb.value=null
  previewSourceMask.value=null
  scopeDisplay.held=pointHeld.value=needsReplay.value=false
  previewChannels=[]
  clearScope()
  resetInjectorView()
}
function resumePreview(){
  clearTimeout(pollTimer)
  const generation=++pollGeneration
  if(!shared.value || page.value!=='capture' || !props.session)return
  if(monitorView.value && serial && !sharedWarning.value && !props.recorder?.disconnected)return
  void pollMonitor(generation)
}
watch([page,shared,monitorView,()=>props.session,()=>props.recorder?.disconnected],resumePreview)
watch(()=>props.session,session=>{
  if(!session && shared.value)sharedWarning.value='监控会话已断开，请重新连接或选择其他采集源'
})
function showBlock(block:MonitorBlock) {
  if (!serial || epoch!==block.epoch || actualRate.value!==block.rate) {
    clearScope()
    resetInjectorView()
    const roles=block.mapping.map(name=>['X1','Y1','X2','Y2'].indexOf(name))
    for(const ch of channels) {
      ch.enabled=Boolean(block.mask & (1<<ch.id))
      ch.name=['SCAN','BEAM','TTLB'][roles.indexOf(ch.id)] ?? 'CH'+(ch.id+1)
    }
    previewChannels=selected.value.map(ch=>ch.id)
    previewSourceMask.value=block.mask
    xyX.value=injector.xChannel=roles[0]
    xyY.value=injector.yChannel=roles[1]
    injector.ttlChannel=roles[2]===-1 ? (channels.find(c=>!c.enabled)?.id ?? -1) : roles[2]
    actualRate.value=block.rate
    form.source=block.hardware?'hantek':'mock'
    epoch=block.epoch
  }
  serial=block.serial
  sharedBlockSize.value=block.hardware ? block.frames : 0
  // 检测画面复用主界面的 WaveScope，只需要一次来源信息，不再解码第二份预览。
  if(monitorView.value)return
  const bytes=atob(block.values)
  const buffer=new Uint8Array(bytes.length)
  for(let i=0;i<bytes.length;i++)buffer[i]=bytes.charCodeAt(i)
  const values=new Float32Array(buffer.buffer)
  const frames=values.length/previewChannels.length
  captured.value+=frames
  if(!scopeDisplay.held && !isPointMode.value) {
    if(scopeHistory.ingestRaw(block.start,block.rate,previewChannels,values)){
      previewFrameCount.value=frames
      previewStart.value=block.start
      scopeHasGaps.value=scopeHistory.hasGaps
      scheduleDraw()
    }
  } else if(isPointMode.value && !pointHeld.value) {
    const cfg=cloudConfig()
    if(!cfg.active)return
    const info=crt.ingestShared(values,previewChannels,cfg,activeWindow.value)
    if(info) {
      const {bounds,...stats}=info
      Object.assign(retained,stats)
      if(bounds)cloudBounds.value=bounds
      cloudHasData.value=true
      scheduleDraw()
    }
  }
}
async function pollMonitor(generation:number){
  if(cancelled || !props.session)return
  if(page.value==='capture' && !document.hidden) {
    try{
      const frame=await recordings(props.token,'preview',{session_id:props.session,after:serial})
      if(cancelled||generation!==pollGeneration)return
      if(frame && 'offline' in frame){
        sharedWarning.value='设备离线，等待重新连接'
        if(serial){clearScope();resetInjectorView();serial=0}
      }else if(frame){
        sharedWarning.value=''
        showBlock(frame)
      }
    }catch{if(generation===pollGeneration)sharedWarning.value='无法读取监控采样，请返回检测页检查会话'}
  }
  if(cancelled||generation!==pollGeneration|| (monitorView.value&&serial&&!sharedWarning.value))return
  pollTimer=setTimeout(()=>pollMonitor(generation),sharedWarning.value?500:34)
}

let crtTimer: ReturnType<typeof setInterval> | undefined
onMounted(async () => {
  try {
    const raw = localStorage.getItem('wave-collector-point-settings')
    if (raw) {
      const stored = JSON.parse(raw)
      const readWindow = (target: PointWindowConfig, input: Partial<PointWindowConfig> | undefined) => {
        if (!input) return
        if (input.windowMode && ['count','time','phosphor'].includes(input.windowMode))
          target.windowMode = input.windowMode
        if (Number.isInteger(input.pointLimit) && input.pointLimit! >= 1000 && input.pointLimit! <= 1000000)
          target.pointLimit = input.pointLimit!
        if (Number.isFinite(input.windowSeconds) && input.windowSeconds! >= .001 && input.windowSeconds! <= 60)
          target.windowSeconds = input.windowSeconds!
      }
      readWindow(xyWindow, stored.xyWindow)
      readWindow(injectorWindow, stored.injectorWindow)
      if (typeof stored.xyGrid === 'boolean') xyGrid.value = stored.xyGrid
      if (typeof stored.injectorGrid === 'boolean') injectorGrid.value = stored.injectorGrid
      if (stored.xyAppearance) {
        for (const key of ['centerXV','centerYV','pixelsPerVX','pixelsPerVY',
          'brightness','pointSizePx','persistenceSeconds'] as const) {
          const v = stored.xyAppearance[key]
          if (Number.isFinite(v)) Object.assign(xyAppearance, { [key]: v })
        }
        if (['dark','white'].includes(stored.xyAppearance.background))
          xyAppearance.background = stored.xyAppearance.background
        xyAppearance.invertX = stored.xyAppearance.invertX === true
        xyAppearance.invertY = stored.xyAppearance.invertY === true
      }
    }
  } catch { /* Invalid saved point cloud settings */ }
  try {
    const raw = localStorage.getItem('wave-collector-scope-settings')
    if (raw) {
      const saved = JSON.parse(raw) as Partial<typeof scopeDisplay>
      if (TIME_DIV_SECONDS.includes(saved.secondsPerDiv as typeof TIME_DIV_SECONDS[number]))
        scopeDisplay.secondsPerDiv = saved.secondsPerDiv!
      if (Number.isInteger(saved.horizontalShiftDiv) && saved.horizontalShiftDiv! >= 0 &&
          saved.horizontalShiftDiv! <= 50)
        scopeDisplay.horizontalShiftDiv = saved.horizontalShiftDiv!
      if (Array.isArray(saved.voltsPerDiv) && saved.voltsPerDiv.length === 4 &&
          saved.voltsPerDiv.every(x => VOLTS_DIV.includes(x as typeof VOLTS_DIV[number])))
        scopeDisplay.voltsPerDiv = [...saved.voltsPerDiv]
      if (Array.isArray(saved.centerVolts) && saved.centerVolts.length === 4 &&
          saved.centerVolts.every(x => Number.isFinite(x) && Math.abs(x) <= 100))
        scopeDisplay.centerVolts = [...saved.centerVolts]
      if (typeof saved.showGrid === 'boolean') scopeDisplay.showGrid = saved.showGrid
      if (Number.isInteger(saved.adjustChannel) && saved.adjustChannel! >= 0 &&
          saved.adjustChannel! <= 3) scopeDisplay.adjustChannel = saved.adjustChannel!
    }
  } catch { /* Invalid saved scope settings */ }
  try {
    const raw = localStorage.getItem('wave-collector-injector-settings')
    if (raw) {
      const settings = JSON.parse(raw) as Partial<InjectorConfig>
      for (const name of Object.keys(injectorDefaults) as (keyof InjectorConfig)[]) {
        const v = settings[name]
        if (typeof v === typeof injectorDefaults[name] && (typeof v !== 'number' || Number.isFinite(v)))
          Object.assign(injector, { [name]: v })
      }
    }
  } catch { /* ignore invalid saved CRT settings */ }
  crtTimer = setInterval(() => {
    if (page.value === 'capture' && isPointMode.value && !pointHeld.value && crtReconfiguring.value) scheduleDraw()
  }, 80) // bounded 12.5 fps phosphor decay
  const saved = localStorage.getItem('wave-collector-ui')
  if (saved) {
    try {
      const values = JSON.parse(saved)
      if (Array.isArray(values.names) && values.names.length === 4) channels.forEach((c, i) => c.name = String(values.names[i]).slice(0, 60))
      if (validHardwareBlockSize(values.blockSize)) form.blockSize = values.blockSize
    } catch { /* ignore invalid saved settings */ }
  }
  window.addEventListener('resize', scheduleDraw)
  window.addEventListener('keydown', onScopeKeydown)
  if (scopeViewport.value) {
    resizeObserver = new ResizeObserver(scheduleDraw)
    resizeObserver.observe(scopeViewport.value)
  }
  scheduleDraw()
  snapshotInput()
  dialog.value?.focus()
  resumePreview()
  const api = window.desktop.collector
  if (!api || typeof api.status !== 'function' || typeof api.onEvent !== 'function') {
    log('Electron 预加载桥接不可用；请启动桌面程序而非直接打开网页', 'error')
    return
  }
  bridgeReady.value = true
  unsubscribe = api.onEvent(handleEvent)
  try {
    const status = await api.status()
    nativeAvailable.value = status.available
    if (!form.output) form.output = status.defaultOutput
    if (!splitter.output) splitter.output = status.defaultExport
  } catch (e) { log(String(e), 'error') }
})
onBeforeUnmount(() => {
  cancelled=true
  emit('stage',null)
  clearTimeout(pollTimer)
  unsubscribe?.()
  resizeObserver?.disconnect()
  window.removeEventListener('resize', scheduleDraw)
  window.removeEventListener('keydown', onScopeKeydown)
  if (crtTimer) clearInterval(crtTimer)
  if (crtChangeTimer) clearTimeout(crtChangeTimer)
})

const openingFolder = ref(false)
const localRecordings = computed(() => shared.value || page.value === 'playback')
async function openRecordingFolder() {
  if (openingFolder.value) return
  openingFolder.value = true
  try {
    if (localRecordings.value) await window.desktop.system.openRecordings(props.token)
    else await window.desktop.collector.openOutput(form.output)
  } catch {
    ElMessage.error('无法打开录制文件夹，请检查保存目录')
  } finally {
    openingFolder.value = false
  }
}

async function pickFolder(target: 'record' | 'export') {
  if (!bridgeReady.value) return ElMessage.error('桌面桥接不可用')
  const path = await window.desktop.collector.chooseDirectory()
  if (path) {
    if (target === 'record') form.output = path
    else splitter.output = path
  }
}
async function pickInput(directory=false) {
  if (!bridgeReady.value) return ElMessage.error('桌面桥接不可用')
  const path = await window.desktop.collector.chooseInput(directory)
  if (path) {
    splitter.input=path
    splitter.start=splitter.count=0
  }
}
async function beginRecord(save = true) {
  if(shared.value||hardwareBlocked.value||busy.value)return
  if (!bridgeReady.value || !nativeAvailable.value) return ElMessage.error('原生采集程序不可用')
  if (replaying.value) return ElMessage.warning('请先完成离线回放')
  if (!selectedMask.value) return ElMessage.warning('请开启至少一个通道')
  if (save && !form.output) return ElMessage.warning('请选择记录目录')
  if (!rates.value.includes(form.rate)) return ElMessage.warning('请选择有效采样率')
  if (channels.some(c => !c.name.trim() || c.name.includes('|'))) return ElMessage.warning('通道名不能为空且不能包含 |')
  previewSourceMask.value = null
  if (scopeMode.value === 'injector' && !ttlReady.value)
    return ElMessage.warning('注入机显示需要启用三个不同的 X/Y/TTL 通道')
  if (scopeMode.value === 'xy' && (selected.value.length < 2 || xyX.value === xyY.value))
    return ElMessage.warning('请选择两个不同的 XY 通道')
  crtFullFrame.value = false
  crtReconfiguring.value = false
  if (crtChangeTimer) clearTimeout(crtChangeTimer)
  lastReplayPath.value = ''
  if (starting.value || live.value) return
  completed.value=''
  starting.value = true
  displayOnly.value = !save
  sessionPath.value = ''
  freeDiskGb.value = null
  form.mask = selectedMask.value
  form.names = channels.map(c => c.name.trim())
  previewChannels = selected.value.map(c => c.id)
  previewFrameCount.value = 0
  clearScope()
  pointHeld.value = false
  needsReplay.value = false
  cloudRequest.value = 0
  clearToken.value = 0
  scopeDisplay.held = false
  resetInjectorView()
  captured.value = 0; written.value = 0; pending.value = 0; elapsed.value = 0
  actualRate.value = 0; errorText.value = ''
  await nextTick()
  scheduleDraw()
  try {
    localStorage.setItem('wave-collector-ui', JSON.stringify({ names: form.names, blockSize: form.blockSize }))
    const cfg = {
      ...form, names: [...form.names], rangeIndices: [...form.rangeIndices],
      injector: { ...injector, ...injectorWindow, rasterWidth: 800, rasterHeight: 500 },
      cloud: selected.value.length >= 2 ? cloudConfig() : undefined
    }
    if (save) await window.desktop.collector.record(cfg)
    else await window.desktop.collector.display(cfg)
    live.value = true
  } catch (e) { displayOnly.value = false; log(String(e), 'error'); ElMessage.error(String(e)) }
  finally { starting.value = false }
}
async function replayExisting() {
  if (!bridgeReady.value || !nativeAvailable.value || live.value || replaying.value)
    return ElMessage.warning('当前无法导入波形')
  const input = await window.desktop.collector.chooseReplay()
  if (!input) return
  lastReplayPath.value = input
  lastReplayMode.value = scopeMode.value === 'xy' ? 'xy' : 'injector'
  await rebuildReplay(input)
}
async function rebuildReplay(input = lastReplayPath.value) {
  if (!input || live.value || replaying.value) return
  if (isPointMode.value) lastReplayMode.value = scopeMode.value === 'xy' ? 'xy' : 'injector'
  scopeMode.value = lastReplayMode.value
  page.value = 'capture'
  replaying.value = true
  pointHeld.value = false
  cloudRequest.value = 0
  clearToken.value = 0
  needsReplay.value = false
  crtFullFrame.value = false
  crtGeneration.value = 0
  crtReconfiguring.value = false
  resetInjectorView()
  const cfg: CrtRunConfig = lastReplayMode.value === 'injector'
    ? { ...injector, ...injectorWindow, rasterWidth: 800, rasterHeight: 500 }
    : { ...xyAppearance, ...xyWindow, xChannel: xyX.value, yChannel: xyY.value,
        ttlMode: 'unverified', debugCandidate: 'raw', rasterWidth: 800, rasterHeight: 500 }
  try {
    await window.desktop.collector.replay({
      input, ttlChannel: injector.ttlChannel, ttlDelaySamples: injector.ttlDelaySamples,
      injector: cfg
    })
  } catch (e) { log(String(e), 'error'); ElMessage.error(String(e)) }
  finally { replaying.value = false }
}
async function stopRecord() {
  if (!bridgeReady.value || !live.value || stopping.value) return
  stopping.value = true
  try { await window.desktop.collector.stop(); log(displayOnly.value ? '正在停止显示' : '等待剩余数据写盘') }
  catch (e) { stopping.value = false; log(String(e), 'error'); ElMessage.error(String(e)) }
}
async function exportCsv() {
  if (busy.value) return
  if (!bridgeReady.value) return ElMessage.error('桌面桥接不可用')
  if (!splitter.input || !splitter.output) return ElMessage.warning('请设置输入记录和导出目录')
  const mask = exportSelections.value.reduce((m, id) => m | (1 << id), 0)
  if (!mask) return ElMessage.warning('请选择导出通道')
  exporting.value = true
  try {
    const result = await window.desktop.collector.exportCsv({ ...splitter, mask })
    ElMessage.success(`导出完成 · ${result.files || 0} 份 CSV`)
  } catch (e) { log(String(e), 'error'); ElMessage.error(String(e)) }
  finally { exporting.value = false }
}
const busy=computed(()=>live.value||starting.value||exporting.value||replaying.value||stopping.value||!!playback.value?.saving)
const canStart=computed(()=>bridgeReady.value&&nativeAvailable.value&&!!rates.value.length&&!!selected.value.length&&!hardwareBlocked.value&&!busy.value)
function returnToMonitor(){
  if(props.changing)return
  if(live.value||starting.value||stopping.value){
    page.value='capture'
    ElMessage.warning(displayOnly.value?'请先停止独立预览':'请先停止独立录制并等待保存完成')
  }else if(busy.value) ElMessage.warning('请等待当前操作完成')
  else emit('back')
}
function escape(event:KeyboardEvent){
  if(event.defaultPrevented || document.querySelector('.collector-frame [aria-expanded="true"][role="combobox"]'))return
  event.stopPropagation()
  returnToMonitor()
}
defineExpose({busy})
</script>

<template>
  <div ref="dialog" tabindex="-1" class="application" role="dialog" aria-modal="true" aria-label="Wave Collector" @keydown.esc="escape">
    <div class="app-content">
      <header class="app-topbar">
        <h1 class="wc-brand">
          <svg viewBox="0 0 36 32" width="34" height="32" fill="none" aria-hidden="true">
            <path d="M2 17h6l4-11 6 21 5-17 4 7h7" stroke="currentColor" stroke-width="2.7" stroke-linecap="round" stroke-linejoin="round"/>
          </svg>Wave Collector
        </h1>
        <nav aria-label="波形工具">
          <button v-for="tab in pages" :key="tab.key" :aria-current="page===tab.key?'page':undefined"
            @click="page=tab.key"><el-icon><component :is="tab.icon"/></el-icon>{{tab.label}}</button>
        </nav>
        <div class="topbar-actions">
          <button v-if="live||savingMonitor||finishing||stopping" class="task-badge" @click="page='capture'">
            <i></i>{{finishing||stopping?'正在保存':displayOnly?'预览中':'录制中'}}
          </button>
          <button class="wc-btn" :disabled="openingFolder || (!localRecordings && !form.output)"
            :title="localRecordings ? '本机录制目录' : form.output" @click="openRecordingFolder">
            <el-icon><FolderOpened/></el-icon>打开录制文件夹
          </button>
          <button class="wc-btn back" :disabled="changing" @click="returnToMonitor">
            <el-icon><Back/></el-icon>返回检测
          </button>
        </div>
      </header>
      <slot/>
      <div v-if="shared&&recordIssue" class="warning-bar" role="alert">{{recordIssue}}</div>
      <PlaybackPanel v-show="page==='playback'" ref="playback" :token="token" :recent="recent" :visible="page==='playback'"
        :revision="(recorder?.id??'')+recorder?.state" @remember="emit('remember',$event)"/>
      <div v-if="page === 'capture'" class="capture-layout">
        <div class="capture-main">
          <div v-if="errorText" class="inline-alert">{{ errorText }} <button aria-label="关闭错误" @click="errorText = ''">×</button></div>
          <div v-if="sharedWarning || (monitorView && monitorError)" class="inline-alert" role="alert">{{sharedWarning || monitorError}}</div>
          <div v-if="!shared && (!bridgeReady || !nativeAvailable)" class="inline-alert subtle">
            {{ !bridgeReady ? 'Electron 桥接未加载；请使用桌面程序启动' : '未找到 zw_acq，请检查 Windows x64 采集组件' }}
          </div>
          <section class="scope-surface">
            <div class="scope-toolbar" :class="{following:monitorView}">
              <div class="scope-toolbar-end">
                <div v-if="scopeMode === 'xy'" class="xy-pickers">
                  <label class="xy-picker">X
                    <el-select v-model="xyX" size="small" :disabled="pointHeld || replaying" aria-label="李萨如 X 轴通道">
                      <el-option v-for="ch in selected" :key="ch.id" :label="`CH${ch.id+1} · ${ch.name}`" :value="ch.id" :disabled="ch.id === xyY" />
                    </el-select>
                  </label>
                  <label class="xy-picker">Y
                    <el-select v-model="xyY" size="small" :disabled="pointHeld || replaying" aria-label="李萨如 Y 轴通道">
                      <el-option v-for="ch in selected" :key="ch.id" :label="`CH${ch.id+1} · ${ch.name}`" :value="ch.id" :disabled="ch.id === xyX" />
                    </el-select>
                  </label>
                  <button class="xy-swap" type="button" title="互换 X/Y" aria-label="互换 X/Y" :disabled="pointHeld || replaying" @click="swapXY">⇄</button>
                </div>
                <div v-else-if="scopeMode === 'injector'" class="implant-mode-note">
                  <span class="implant-channel-map">X CH{{ injector.xChannel + 1 }} · Y CH{{ injector.yChannel + 1 }} · TTL CH{{ injector.ttlChannel + 1 }}</span>
                  <el-button link size="small" @click="page = 'settings'">TTL 设置</el-button>
                </div>
                <div v-else-if="!monitorView" class="trace-legend" role="group" aria-label="调节通道">
                  <button v-for="ch in selected" :key="ch.id" type="button" class="trace-key"
                    :class="{ focused: scopeDisplay.adjustChannel === ch.id }"
                    :aria-pressed="scopeDisplay.adjustChannel === ch.id"
                    :title="'选择 CH' + (ch.id + 1) + ' 调节垂直档位'"
                    @click="scopeDisplay.adjustChannel = ch.id">
                    <i :style="{ background: ch.color }"></i>{{ ch.name }}
                  </button>
                </div>
                <div class="scope-toolbar-tools" role="group" aria-label="显示快捷操作">
                  <el-button v-if="isPointMode && !shared" size="small" :icon="FolderOpened" title="导入回放"
                    aria-label="导入回放" :disabled="!bridgeReady || live || replaying" @click="replayExisting" />
                  <el-button v-if="isPointMode && lastReplayPath && needsReplay" size="small"
                    :disabled="live || replaying" @click="rebuildReplay()">重绘</el-button>
                  <el-button v-if="!monitorView" :icon="Aim" size="small" title="自动适配（A）"
                    aria-label="自动适配" :disabled="isPointMode && (pointHeld || replaying)" @click="autoScope" />
                  <el-button :icon="held ? VideoPlay : VideoPause" size="small"
                    :title="held ? '继续画面（空格）' : '暂停画面（空格）'"
                    :aria-label="held ? '继续画面' : '暂停画面'"
                    @click="toggleDisplay" />
                  <el-button v-if="isPointMode" :icon="Delete" size="small" title="清屏"
                    aria-label="清屏" :disabled="replaying" @click="clearPointCloud" />
                </div>
                <el-segmented v-model="scopeMode" aria-label="波形视图" class="scope-mode" :class="{wide:shared}" :options="modes" size="small" />
              </div>
            </div>
            <div v-if="monitorView" ref="monitorStage" class="monitor-stage" />
            <div v-else ref="scopeViewport" class="scope-viewport" :class="{ 'point-viewport': isPointMode }">
              <div v-if="!shared&&!live&&!starting&&!replaying&&!previewFrameCount&&!cloudHasData&&!lastReplayPath" class="idle-preview">
                <svg viewBox="0 0 80 34" width="78" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M1 17h12l6-8 8 16 10-23 10 30 8-20 7 5h17"/>
                </svg>
                <strong>{{hardwareBlocked?'设备正由检测使用':'等待采集'}}</strong>
                <button class="wc-btn" @click="page='playback'"><el-icon><FolderOpened/></el-icon>打开录制回放</button>
              </div>
              <canvas ref="scopeCanvas" class="scope-canvas"
                :style="isPointMode ? { transform: 'translate(' + dragPreview.x + 'px,' + dragPreview.y + 'px)' } : undefined"
                :class="{ 'point-canvas': isPointMode }"
                :title="isPointMode ? '拖动平移 · 滚轮缩放 · Shift/ Ctrl 单轴缩放' : '滚轮缩放时基 · Shift+滚轮平移'"
                @wheel="onPointWheel" @pointerdown="pointDragStart" @pointermove="pointDragMove"
                @pointerup="pointDragEnd" @pointercancel="pointDragCancel"></canvas>
              <div v-if="isPointMode" class="crt-control-pad">
                <button title="向左平移" @click="panCrt(-48,0)">←</button>
                <button title="向上平移" @click="panCrt(0,-48)">↑</button>
                <button title="向下平移" @click="panCrt(0,48)">↓</button>
                <button title="向右平移" @click="panCrt(48,0)">→</button>
                <button title="放大" @click="zoomCrt(1.25)">＋</button>
                <button title="缩小" @click="zoomCrt(0.8)">－</button>
                <button title="中心回零" @click="resetCrtPosition">⌖</button>
              </div>
              <span v-if="isPointMode && (crtReconfiguring || pointHeld || needsReplay)" class="crt-updating">
                {{ pointHeld ? '画面暂停' : needsReplay ? '待按新设置重绘' : '正在更新显示' }}
              </span>
            </div>
            <div v-if="!monitorView" class="scope-foot">
              <span :title="isPointMode ? '当前保留的同步采样对 / 点数上限' : undefined">{{ isPointMode ? formatCount(retained.points) + ' / ' + formatCount(activeWindow.pointLimit) + ' 点' : previewFrameCount ? formatCount(previewFrameCount) + ' 点 / 窗口' : '未开始采集' }}</span>
              <span v-if="(scopeMode === 'overlay' || scopeMode === 'stack') && previewFrameCount > 0"
                class="scope-frame-index" :title="'起始帧 #' + formatCount(previewStart)">#{{ formatCount(previewStart) }}</span>
              <span v-if="isPointMode">
                {{ retained.seconds ? formatDuration(retained.seconds) : '0 s' }}{{ retained.points > retained.inView ? ' · 超范围 ' + formatCount(retained.points - retained.inView) + ' 点' : '' }}{{ retained.limited ? ' · 点数受限' : '' }}{{ crtCounts.dropped ? ' · 显示遗漏' : '' }}
              </span>
              <span v-else>{{ scopeDisplay.held ? '已暂停' : scopeHasGaps ? '预览有间隔' : '' }}</span>
            </div>
          </section>

          <div v-if="shared && (savingMonitor||finishing||reviewReady)" class="record-metrics">
            <div class="metric"><small>预录</small><strong>{{recorder?.pre_blocks??0}}</strong><span>块</span></div>
            <div class="metric"><small>录制写入</small><strong>{{formatCount(recorder?.frames??0)}}</strong><span>帧</span></div>
            <div class="metric"><small>写盘队列</small><strong>{{recorder?.queued??0}}</strong><span>/ {{recorder?.capacity}}</span></div>
            <div v-if="savingMonitor||finishing" class="metric"><small>录制时长</small><strong>{{actualRate?formatSeconds((recorder?.frames??0)/actualRate):'--'}}</strong></div>
            <div v-else class="metric"><small>录制断点</small><strong>{{recorder?.gaps??0}}</strong><span>处</span></div>
          </div>
          <div v-else-if="!shared && (live||starting||written||captured)" class="record-metrics">
            <div class="metric"><small>已采集</small><strong>{{ formatCount(captured) }}</strong><span>帧</span></div>
            <div class="metric"><small>{{ displayOnly ? '显示模式' : '已写入' }}</small><strong>{{ displayOnly ? 'LIVE' : formatCount(written) }}</strong><span>{{ displayOnly ? '无存盘' : '帧' }}</span></div>
            <div class="metric"><small>缓冲队列</small><strong>{{ pending }}</strong><span>/ 128<span v-if="crtFullFrame"> · 显示 {{ displayPending }}/32</span></span></div>
            <div class="metric"><small>记录时长</small><strong>{{ formatSeconds(elapsed) }}</strong></div>
          </div>

          <section v-if="history.length" class="event-area" :class="{ expanded: showLog }">
            <button class="events-toggle" @click="showLog = !showLog">
              <span>事件记录 <em>{{ history.length }}</em></span>
              <el-icon :size="14" class="events-chevron"><component :is="showLog ? ArrowUp : ArrowDown" /></el-icon>
            </button>
            <div v-if="showLog" class="event-list">
              <div v-for="(item, index) in history.slice(0, 12)" :key="index" class="event-item" :class="item.level">
                <time>{{ item.at }}</time><span>{{ item.message }}</span>
              </div>
            </div>
          </section>
        </div>

        <aside class="control-aside">
          <div class="control-scroll">
            <section class="settings-group">
              <div class="group-heading"><h2>采集源</h2>
                <small v-if="shared" class="follow">{{recorder?.disconnected?'离线':detecting?'检测中':'已连接'}}</small>
              </div>
              <div class="field">
                <el-select :model-value="inputSource" aria-label="采集源" @change="changeSource"
                  :disabled="busy||savingMonitor||finishing||changing">
                  <el-option v-if="session||shared" :label="'跟随检测 · '+monitorLabel" value="monitor" :disabled="!session"/>
                  <el-option label="HT6004BX · 独立采集" value="hantek"/>
                  <el-option label="模拟设备" value="mock"/>
                </el-select>
              </div>
              <div v-if="hardwareBlocked" class="device-note">
                <span v-if="detecting">设备正在检测中。请跟随检测录制，或先返回检测页停止检测。</span>
                <template v-else>监控已连接此设备。<button class="wc-btn" :disabled="!session||changing" @click="emit('disconnect')">断开监控设备</button></template>
              </div>
              <div v-if="shared ? recorder?.hardware_connected : form.source==='hantek'" class="field">
                <label>单次采样点数</label>
                <div v-if="shared" class="source-value">{{sharedBlockSize || '等待读取'}}</div>
                <el-segmented v-else v-model="form.blockSize" aria-label="单次采样点数" :options="[...hardwareBlockSizes]"
                  :disabled="live || starting" block/>
              </div>
              <div class="numeric-fields">
                <div class="field"><label>采样率</label>
                  <div v-if="shared" class="source-value">{{actualRate?displayRate:'等待读取'}}</div>
                  <el-select v-else v-model="form.rate" :disabled="live || starting || !rates.length" filterable>
                    <el-option v-for="item in rateOptions" :key="item.value" :label="item.label" :value="item.value" />
                  </el-select>
                </div>
                <div class="field"><label>显示单位</label>
                  <div v-if="monitorView||shared&&!recorder?.hardware_connected" class="source-value">{{recorder?.hardware_connected?'V':'a.u.'}}</div>
                  <el-segmented v-else v-model="displayUnit" :options="['自动', 'V', 'mV']" block/>
                </div>
              </div>
            </section>

            <section class="settings-group">
              <div class="group-heading"><h2>通道</h2></div>
              <div v-if="shared" class="shared-channels">
                <div v-for="ch in selected" :key="ch.id" :style="{'--ch':ch.color}"><i></i>CH{{ch.id+1}} <b>{{ch.name}}</b></div>
              </div>
              <template v-else>
                <div v-for="ch in channels" :key="ch.id" class="channel-control" :class="{off:!ch.enabled}">
                  <span class="channel-swatch" :style="{background:ch.color}"></span>
                  <span class="channel-index">CH{{ch.id+1}}</span>
                  <el-input v-model="ch.name" size="small" :disabled="live||starting" maxlength="60" :aria-label="`CH${ch.id+1} 名称`"/>
                  <el-switch v-model="ch.enabled" size="small" :disabled="live||starting" :aria-label="`CH${ch.id+1} 开关`"/>
                </div>
              </template>
            </section>

            <section v-if="!shared && form.source === 'hantek'" class="settings-group">
              <div class="group-heading"><h2>硬件量程</h2><small>采集 V/div</small></div>
              <div class="numeric-fields">
                <div v-for="ch in selected" :key="ch.id" class="field">
                  <label>CH{{ ch.id + 1 }} · {{ ch.name }}</label>
                  <el-select v-model="form.rangeIndices[ch.id]" :disabled="live || replaying"
                    :aria-label="`CH${ch.id+1} 硬件采集量程`">
                    <el-option v-for="entry in hardwareRangeOptions" :key="entry.value"
                      :value="entry.value" :label="entry.label" />
                  </el-select>
                </div>
              </div>
            </section>

            <section v-if="monitorView" class="settings-group">
              <div class="group-heading"><h2>波形显示</h2></div>
              <SplineControls />
            </section>

            <section v-if="!isPointMode && !monitorView" class="settings-group scope-display-settings">
              <div class="group-heading"><h2>示波显示</h2>
              </div>
              <div v-if="scopeMode !== 'xy'" class="numeric-fields">
                <div class="field"><label>时基</label>
                  <el-select v-model="scopeDisplay.secondsPerDiv" aria-label="显示时基">
                    <el-option v-for="entry in timeDivOptions" :key="entry.value" :value="entry.value" :label="entry.label" />
                  </el-select>
                </div>
                <div class="field"><label>时间偏移 (格)</label>
                  <el-input-number v-model="scopeDisplay.horizontalShiftDiv" :min="0" :max="50" :step="1" controls-position="right" />
                </div>
              </div>
              <div class="numeric-fields">
                <div class="field"><label>通道</label>
                  <el-select v-model="scopeDisplay.adjustChannel" aria-label="调节通道">
                    <el-option v-for="ch in selected" :key="ch.id" :value="ch.id" :label="'CH' + (ch.id + 1)" />
                  </el-select>
                </div>
                <div class="field"><label>每格幅值</label>
                  <el-select v-model="scopeDisplay.voltsPerDiv[scopeDisplay.adjustChannel]" aria-label="显示电压每格">
                    <el-option v-for="entry in voltageDivOptions" :key="entry.value" :value="entry.value" :label="entry.label" />
                  </el-select>
                </div>
              </div>
              <div class="field"><label>垂直位置 (V)</label>
                <el-input-number v-model="scopeDisplay.centerVolts[scopeDisplay.adjustChannel]"
                  :min="-100" :max="100" :precision="3" :step="0.05" controls-position="right" />
              </div>
              <div class="scope-switches">
                <label><span>网格</span><el-switch v-model="scopeDisplay.showGrid" size="small" /></label>
              </div>
            </section>


            <section v-else-if="isPointMode" class="settings-group point-settings">
              <div class="group-heading">
                <h2>轨迹</h2>
              </div>
              <div class="field"><label>保留方式</label>
                <el-segmented v-model="activeWindow.windowMode" block :disabled="pointHeld || replaying"
                  :options="[{ label: '点数', value: 'count' }, { label: '时间', value: 'time' }, { label: '余辉', value: 'phosphor' }]" />
              </div>
              <div class="field"><label>点数上限</label>
                <el-input-number v-model="activeWindow.pointLimit" :min="1000" :max="1000000"
                  :step="10000" :precision="0" :disabled="pointHeld || replaying" controls-position="right" />
                <el-slider v-model="activeWindow.pointLimit" :min="1000" :max="1000000" :step="1000"
                  :show-tooltip="false" :disabled="pointHeld || replaying" />
              </div>
              <div v-if="activeWindow.windowMode !== 'count'" class="field"><label>保留时间 (s)</label>
                <el-input-number v-model="activeWindow.windowSeconds" :min="0.001" :max="60"
                  :precision="3" :step="0.1" controls-position="right" :disabled="pointHeld || replaying" />
              </div>
              <div class="numeric-fields">
                <div class="field"><label>X 中心 (V)</label>
                  <el-input-number v-model="activeAppearance.centerXV" :min="-100" :max="100" :step=".05" :precision="4" :disabled="pointHeld || replaying" controls-position="right" />
                </div>
                <div class="field"><label>Y 中心 (V)</label>
                  <el-input-number v-model="activeAppearance.centerYV" :min="-100" :max="100" :step=".05" :precision="4" :disabled="pointHeld || replaying" controls-position="right" />
                </div>
                <div class="field"><label>X 比例 (px/V)</label>
                  <el-input-number v-model="activeAppearance.pixelsPerVX" :min="1" :max="2000" :step="10" :precision="0" :disabled="pointHeld || replaying" controls-position="right" />
                </div>
                <div class="field"><label>Y 比例 (px/V)</label>
                  <el-input-number v-model="activeAppearance.pixelsPerVY" :min="1" :max="2000" :step="10" :precision="0" :disabled="pointHeld || replaying" controls-position="right" />
                </div>
              </div>
              <div class="scope-switches">
                <label><span>X 反向</span><el-switch v-model="activeAppearance.invertX" size="small" :disabled="pointHeld || replaying" /></label>
                <label><span>Y 反向</span><el-switch v-model="activeAppearance.invertY" size="small" :disabled="pointHeld || replaying" /></label>
              </div>
              <div class="numeric-fields point-appearance">
                <div class="field"><label>点大小 (px)</label><el-input-number v-model="activeAppearance.pointSizePx" :min="1" :max="5" :precision="0" controls-position="right" /></div>
                <div class="field"><label>亮度</label><el-input-number v-model="activeAppearance.brightness" :min=".2" :max="3" :step=".1" :precision="1" controls-position="right" /></div>
                <div v-if="activeWindow.windowMode === 'phosphor'" class="field"><label>余辉衰减 (s)</label><el-input-number v-model="activeAppearance.persistenceSeconds" :min=".1" :max="15" :step=".1" :precision="1" controls-position="right" /></div>
                <div class="field"><label>背景</label><el-segmented v-model="activeAppearance.background" block :options="[{ label: '深色', value: 'dark' }, { label: '白色', value: 'white' }]" /></div>
              </div>
              <div class="scope-switches">
                <label><span>网格</span><el-switch v-model="activePointGrid" size="small" /></label>
              </div>
            </section>

            <section v-if="!shared" class="settings-group">
              <h2>记录</h2>
              <div class="field"><label>保存目录</label>
                <div class="path-input"><el-input readonly v-model="form.output" :disabled="live" placeholder="选择记录文件夹" :title="form.output" /><el-button :icon="FolderOpened" :disabled="live" aria-label="选择保存目录" @click="pickFolder('record')" /></div>
              </div>
              <div class="numeric-fields">
                <div class="field"><label>分段时长 <span>s</span></label><el-input-number v-model="form.segmentSeconds" :disabled="live" :min="1" :max="3600" controls-position="right" /></div>
                <div class="field"><label>分段大小 <span>MB</span></label><el-input-number v-model="form.segmentMb" :disabled="live" :min="1" :max="4096" controls-position="right" /></div>
              </div>
            </section>
          </div>
          <div class="capture-actions">
            <div v-if="reviewReady&&!starting&&!live" class="saved-row">
              <span>{{shared&&recorder?.state==='partial'?'部分保存':'录制已保存'}}</span>
              <button class="wc-btn" :disabled="playback?.saving" @click="reviewLatest"><el-icon><VideoPlay/></el-icon>回看本次录制</button>
            </div>
            <template v-if="shared">
              <div class="pre-row">
                <el-checkbox v-model="pre" :disabled="savingMonitor||finishing||changing" title="最近 1 秒内，最多 64 块">预录 1 秒</el-checkbox>
              </div>
              <el-button :type="savingMonitor?'danger':'primary'" size="large"
                :disabled="changing||!recorder||finishing||(!savingMonitor&&(!session||!!sharedWarning||!actualRate))"
                @click="emit('toggleRecord')"><i class="record-dot" :class="{stop:savingMonitor}"></i>
                {{savingMonitor?'停止录制':finishing?'正在写入':'开始录制'}}
              </el-button>
            </template>
            <div v-else-if="!live" class="capture-start-row">
              <el-button type="primary" size="large" :loading="starting&&!displayOnly" :disabled="!canStart" @click="beginRecord(true)"><i class="record-dot"></i>开始录制</el-button>
              <el-button size="large" class="display-only-button" :loading="starting&&displayOnly" :disabled="!canStart" @click="beginRecord(false)">仅预览</el-button>
            </div>
            <el-button v-else type="danger" size="large" :loading="stopping" @click="stopRecord"><i class="record-dot stop"></i>{{displayOnly?'停止预览':'停止并保存'}}</el-button>
            <span v-if="!shared&&sessionPath&&!displayOnly" :title="sessionPath" class="record-location">{{sessionPath}}</span>
          </div>
        </aside>
      </div>

      <main v-else-if="page === 'settings'" class="splitter-page injector-settings-page">
        <div class="injector-settings-heading">
          <h2>注入机显示设置</h2>
          <p>仅接 CRT 输出，禁止连接高压偏转极板。请现场核实 TTL 极性和电平。</p>
        </div>
        <div class="splitter-layout">
          <section class="split-panel">
            <div class="split-head"><h3>通道映射与 TTL 门控</h3><span v-if="shared">通道跟随检测</span></div>
            <div class="numeric-fields">
              <div class="field"><label>水平 X Disp</label><el-select v-model="injector.xChannel" :disabled="shared || live || starting">
                <el-option v-for="ch in channels" :key="ch.id" :label="`CH${ch.id+1}`" :value="ch.id" />
              </el-select></div>
              <div class="field"><label>纵向 Y Disp</label><el-select v-model="injector.yChannel" :disabled="shared || live || starting">
                <el-option v-for="ch in channels" :key="ch.id" :label="`CH${ch.id+1}`" :value="ch.id" />
              </el-select></div>
              <div class="field"><label>TTLB 模拟输入</label><el-select v-model="injector.ttlChannel" :disabled="shared || live || starting">
                <el-option v-for="ch in channels" :key="ch.id" :label="`CH${ch.id+1}`" :value="ch.id" />
              </el-select></div>
              <div class="field"><label>TTL 模拟阈值 (V)</label><el-input-number v-model="injector.ttlThresholdV" :step="0.1" :precision="3" :min="-20" :max="20" /></div>
            </div>
            <div class="field"><label>TTLB 门控</label>
              <el-select v-model="injector.ttlMode">
                <el-option label="未校验 · 不显示可信轨迹" value="unverified" />
                <el-option label="显示有效 = 高电平（实测确认后）" value="active_high" />
                <el-option label="显示有效 = 低电平（实测确认后）" value="active_low" />
                <el-option label="同步脉冲 · 尚未实现门控" value="sync_pulse" />
              </el-select>
            </div>
            <div v-if="injector.ttlMode === 'unverified'" class="field">
              <label>未校验候选点绘（仅调试）</label>
              <el-segmented v-model="injector.debugCandidate" :options="[
                { label: '隐藏', value: 'none' }, { label: '高候选', value: 'high' },
                { label: '低候选', value: 'low' }, { label: '原始点', value: 'raw' } ]" block />
            </div>
            <div class="field"><label>TTL 延时（采样点，正值读取较晚 TTL）</label>
              <el-input-number v-model="injector.ttlDelaySamples" :disabled="live" :min="-2048" :max="2048" :step="1" controls-position="right" />
            </div>
            <p class="injector-note">仅支持同设备同步模拟通道。设置只影响波形显示。</p>
          </section>
          <section class="split-panel">
            <div class="split-head"><h3>固定 XY 标定与余辉</h3></div>
            <div class="numeric-fields">
              <div class="field"><label>X 中心电压 (V)</label><el-input-number v-model="injector.centerXV" :step="0.1" :precision="3" :min="-100" :max="100" /></div>
              <div class="field"><label>Y 中心电压 (V)</label><el-input-number v-model="injector.centerYV" :step="0.1" :precision="3" :min="-100" :max="100" /></div>
              <div class="field"><label>水平比例 (px/V)</label><el-input-number v-model="injector.pixelsPerVX" :min="1" :max="2000" /></div>
              <div class="field"><label>纵向比例 (px/V)</label><el-input-number v-model="injector.pixelsPerVY" :min="1" :max="2000" /></div>
              <div class="field"><label>余辉时间 (s)</label><el-input-number v-model="injector.persistenceSeconds" :min="0.1" :max="15" :precision="1" :step="0.5" /></div>
              <div class="field"><label>点大小 (px)</label><el-input-number v-model="injector.pointSizePx" :min="1" :max="5" /></div>
              <div class="field"><label>亮度</label><el-input-number v-model="injector.brightness" :min="0.2" :max="3" :precision="1" :step="0.2" /></div>
              <div class="field"><label>显示背景</label>
                <el-segmented v-model="injector.background" :options="[{ label: '深色', value: 'dark' }, { label: '白色', value: 'white' }]" block />
              </div>
            </div>
            <div class="injector-switches">
              <el-checkbox v-model="injector.invertX">水平反向</el-checkbox>
              <el-checkbox v-model="injector.invertY">垂直反向</el-checkbox>
            </div>
          </section>
        </div>
        <div class="injector-settings-footer">
          <span>TTL 诊断候选不代表工艺合格</span>
          <div class="injector-footer-actions">
            <el-button @click="scopeMode = 'injector'; clearPointCloud()">清屏</el-button>
            <el-button type="primary" @click="scopeMode = 'injector'; page = 'capture'">查看注入机波形</el-button>
          </div>
        </div>
      </main>
      <main v-else-if="page==='splitter'" class="splitter-page">
        <div v-if="errorText" class="inline-alert">{{ errorText }}</div>
        <div class="splitter-layout">
          <section class="split-panel">
            <div class="split-head"><h3>输入 / 输出</h3></div>
            <div class="field"><label>录制文件或目录</label><div class="path-input input-pickers"><el-input readonly v-model="splitter.input" placeholder=".zwraw 文件或记录目录" :title="splitter.input" /><el-button aria-label="选择输入文件" @click="pickInput()" >文件</el-button><el-button aria-label="选择输入目录" @click="pickInput(true)">目录</el-button></div></div>
            <div class="field"><label>导出位置</label><div class="path-input"><el-input readonly v-model="splitter.output" placeholder="CSV 保存目录" :title="splitter.output" /><el-button :icon="FolderOpened" aria-label="选择输出目录" @click="pickFolder('export')" /></div></div>
          </section>
          <section class="split-panel">
            <div class="split-head"><h3>导出选项</h3></div>
            <div class="field"><label>通道</label>
              <el-checkbox-group v-model="exportSelections" class="export-channel-list">
                <el-checkbox v-for="ch in channels" :key="ch.id" :value="ch.id"><span class="checkbox-label"><i :style="{ background: ch.color }"></i>CH{{ ch.id + 1 }}</span></el-checkbox>
              </el-checkbox-group>
            </div>
            <div class="numeric-fields"><div class="field"><label>起始帧</label><el-input-number v-model="splitter.start" :min="0" :max="Number.MAX_SAFE_INTEGER" controls-position="right" /></div>
              <div class="field"><label>导出帧数 <span>0 = 全部</span></label><el-input-number v-model="splitter.count" :min="0" :max="Number.MAX_SAFE_INTEGER" controls-position="right" /></div></div>
            <div class="numeric-fields"><div class="field"><label>每份 CSV 帧数</label><el-input-number v-model="splitter.pointsPerFile" :min="256" :max="200000" controls-position="right" /></div>
              <div class="field"><label>单位</label><el-segmented v-model="splitter.unit" :options="['V', 'mV']" block /></div></div>
          </section>
        </div>
        <div class="splitter-footer"><span>{{live?'请先停止独立采集':''}}</span><el-button type="primary" size="large" :icon="Download" :loading="exporting" :disabled="!bridgeReady||!nativeAvailable||busy||!splitter.input||!splitter.output||!exportSelections.length" @click="exportCsv">导出 CSV</el-button></div>
      </main>

      <footer v-if="live && !displayOnly && freeDiskGb!==null" class="app-statusbar">
        <span>可用空间 {{freeDiskGb.toFixed(1)}} GB</span>
      </footer>
    </div>
  </div>
</template>
