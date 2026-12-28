import { useWaveAlarm } from './useWaveAlarm'
import { shallowRef } from 'vue'
import type { ActiveGeometry } from '../utils/waveform-layout.mjs'
import type { XYDisplay, ScopeView } from '../services/scope-data'
import { fitLevel } from '../services/scope-fit'
import { onBeforeUnmount, ref, watch } from 'vue'
import { waveformCSV } from '../services/waveform-csv'
import { describeVideoOpenError } from '../utils/video-open-error.mjs'
import type { WaveResult as DetectionResult } from '../services/waveform-video'
import {
  openWaveVideo, readWaveFrame, seekWaveVideo, acquisitionStatus,
  setWaveDetection,
  type WaveFrame as AnnotatedFrame,
} from '../services/waveform-video'

export type StreamStatus = 'idle' | 'connecting' | 'warming' | 'running' | 'retrying' | 'error'

export function useWaveformVideoStream(developerToken:()=>string|undefined=()=>undefined, signedIn=()=>true,
                                       scopeView:()=>ScopeView|undefined=()=>undefined) {
  const alarms = useWaveAlarm()
  const status = ref<StreamStatus>('idle')
  const acquisition = ref<DetectionResult['acquisition']>()
  const result = ref<DetectionResult | null>(null)
  const error = ref('')
  const openIssue = ref<'mismatch' | null>(null)
  const records = ref<DetectionResult[]>([])
  const frameGeometry = shallowRef<ActiveGeometry>()
  const renderedFrame = shallowRef<XYDisplay>()
  const sourceFrameRate = ref(0)
  const actualFrameRate = ref(0)
  const currentTime = ref(0)
  const duration = ref(0)
  const isLive = ref(false)
  const sourceKind = ref<import('../services/video-source').VideoSourceKind>('csv')
  const videoWidth = ref(0)
  const videoHeight = ref(0)
  const isPlaying = ref(false)
  const hasSession = ref(false)
  const isDetecting = ref(false)
  const retryDetection = ref(false)
  let readFailures = 0
  let sessionId: string | null = null
  let reachedEnd = false
  let version = 0
  let timer: ReturnType<typeof setTimeout> | null = null
  let pendingRead: Promise<AnnotatedFrame> | null = null
  let commandChain: Promise<void> = Promise.resolve()
  let measuredStart = 0
  let measuredFrames = 0
  let lastPerformanceLog = 0

  function pause(): void {
    isPlaying.value = false
    if (timer !== null) clearTimeout(timer)
    timer = null
  }

  // 换班只清空显示，保留后台检测会话。丢弃退出前已发出的读帧和解码结果。
  function suspendDisplay(): void {
    alarms.clear(true)
    pause()
    version += 1
    status.value = 'idle'
    result.value = null
    acquisition.value = undefined
    frameGeometry.value = undefined
    renderedFrame.value = undefined
    error.value = ''
    openIssue.value = null
    readFailures = 0
    retryDetection.value = false
  }

  function invalidate(): void {
    suspendDisplay()
    sessionId = null
    hasSession.value = false
    isDetecting.value = false
    reachedEnd = false
    records.value = []
    isLive.value = false
    sourceKind.value = 'csv'
    sourceFrameRate.value = 0
    currentTime.value = 0
    duration.value = 0
    videoWidth.value = 0
    videoHeight.value = 0
    actualFrameRate.value = 0
    measuredStart = 0
    measuredFrames = 0
    lastPerformanceLog = 0
  }

  async function showFrame(packet: AnnotatedFrame, expectedVersion: number, initialPreview = false): Promise<void> {
    if (packet.ended || !packet.display || !packet.result ||
        packet.time_s === undefined) return
    if (expectedVersion !== version) return
    const {active_layout,active_rows,active_center_x} = packet.result
    frameGeometry.value = {active_layout,active_rows,active_center_x}
    const display = packet.display
    renderedFrame.value = initialPreview && display.viewport
      ? {...display, viewport: {...display.viewport, initialPreview: true}} : display
    currentTime.value = packet.time_s
    acquisition.value = packet.result.acquisition
    // Display continues when algorithm is disabled. No false verdicts or CSV.
    if (isDetecting.value && packet.detecting !== false) {
      if (sessionId && signedIn()) alarms.notify(sessionId, packet.alarm_id)
      result.value = packet.result
      if (packet.samples?.length) records.value.push(...packet.samples)
      records.value.push(packet.result)
      if ((isLive.value || !developerToken()) && records.value.length > 3000) {
        records.value.splice(0, records.value.length - 2000)
      }
      status.value = packet.result.history_ready ? 'running' : 'warming'
    } else {
      result.value = null
      status.value = 'idle'
    }
    error.value = ''
  }

  function displayBatchSize(): number {
    if (isLive.value) return 1
    return Math.max(1, Math.min(6, Math.ceil(sourceFrameRate.value / 30)))
  }

  function displayFrameInterval(): number {
    if (isLive.value) return 1000 / Math.max(1, Math.min(30, sourceFrameRate.value))
    return 1000 * displayBatchSize() / Math.max(1, sourceFrameRate.value)
  }

  function measureThroughput(packet: AnnotatedFrame, elapsedMs: number): void {
    const now = performance.now()
    if (!measuredStart) measuredStart = now
    measuredFrames += isLive.value ? 1 : (packet.performance?.frames ?? 1)
    if (now - measuredStart >= 1800) {
      actualFrameRate.value = Math.round(
        10 * measuredFrames * 1000 / (now - measuredStart)) / 10
      measuredStart = now
      measuredFrames = 0
    }
    if (now - lastPerformanceLog >= 5000 && packet.performance) {
      lastPerformanceLog = now
      const perf = packet.performance
      // One log per five seconds, not per frame. Helps pinpoint CPU vs IPC.
      void window.desktop.logging.write('info', 'VideoPerformance',
        `source=${sourceKind.value} size=${videoWidth.value}x${videoHeight.value} ` +
        `source_fps=${sourceFrameRate.value} effective_fps=${actualFrameRate.value} ` +
        `decode_ms=${perf.decode_ms} analysis_ms=${perf.analysis_ms} ` +
        `preview_ms=${perf.preview_ms} total_request_ms=${elapsedMs.toFixed(1)}`
      ).catch(() => undefined)
    }
  }

  function play(): void {
    if (!signedIn() || isPlaying.value || !sessionId || status.value === 'error' || status.value === 'connecting') return
    if (reachedEnd) {
      if (developerToken()) void seek(0, true)
      else void open(0, true, isDetecting.value)
      return
    }
    isPlaying.value = true
    schedule(version, displayFrameInterval())
  }

  function schedule(expectedVersion: number, delayMs: number): void {
    if (!isPlaying.value || expectedVersion !== version) return
    if (timer !== null) clearTimeout(timer)
    timer = setTimeout(() => {
      timer = null
      void advance(expectedVersion)
    }, Math.max(0, delayMs))
  }

  function failStream(message: string): void {
    pause()
    status.value = 'error'
    result.value = null
    error.value = message
  }

  async function advance(expectedVersion: number): Promise<void> {
    const sid = sessionId
    if (!isPlaying.value || !sid || expectedVersion !== version) return
    // 暂停后立刻恢复或换班时，旧请求可能仍在返回，避免并行推进同一会话。
    if (pendingRead) {
      schedule(expectedVersion, displayFrameInterval())
      return
    }
    const started = performance.now()
    const reading = readWaveFrame(sid, displayBatchSize(), scopeView()??{level:fitLevel.value})
    pendingRead = reading
    try {
      const packet = await reading
      if (version !== expectedVersion || sid !== sessionId) return
      readFailures = 0
      if (packet.ended) {
        reachedEnd = true
        currentTime.value = duration.value
        pause()
        return
      }
      await showFrame(packet, expectedVersion)
      if (expectedVersion !== version || !isPlaying.value) return
      measureThroughput(packet, performance.now() - started)
      schedule(expectedVersion, displayFrameInterval() - (performance.now() - started))
    } catch {
      if (version !== expectedVersion || sid !== sessionId) return
      if (!isLive.value) {
        failStream('波形读取失败，请检查数据文件')
        return
      }
      // USB 重连由采集端负责。显示端只重试当前会话，不能擅自重开设备、截断录制。
      result.value = null
      status.value = 'retrying'
      const health = await acquisitionStatus(sid).catch(() => null)
      if (version !== expectedVersion || sid !== sessionId) return
      if (health) acquisition.value = health
      if (health?.failed || ++readFailures > 3) {
        failStream('实时画面读取失败，请重新连接采集源')
      } else if (isPlaying.value) {
        schedule(expectedVersion, 250 * 2 ** (readFailures - 1))
      }
    } finally {
      if (pendingRead === reading) pendingRead = null
    }
  }

  async function open(
    timeS: number, autoplay = false, detectOnOpen = false,
  ): Promise<void> {
    invalidate()
    const epoch = version
    status.value = 'connecting'
    // Serializing open with the preceding read and seek prevents a previous
    // response from advancing the new waveform session.
    const request = commandChain.then(async () => {
      if (pendingRead) await pendingRead.catch(() => undefined)
      return openWaveVideo(Math.max(0, timeS), detectOnOpen, developerToken(), {level:fitLevel.value})
    })
    commandChain = request.then(() => undefined, () => undefined)
    try {
      const session = await request
      if (epoch !== version) return
      sessionId = session.session_id
      hasSession.value = true
      isDetecting.value = session.detecting
      sourceFrameRate.value = session.fps
      duration.value = session.duration_s
      isLive.value = session.is_live
      sourceKind.value = session.source_kind
      videoWidth.value = session.width
      videoHeight.value = session.height
      // 暂停在首帧时没有第二个显示窗，允许本次预览对稳定越界的边缘先扩展一次。
      const initialPreview = session.source_kind === 'csv' && !autoplay && !session.detecting && timeS === 0
      await showFrame(session.frame, epoch, initialPreview)
      if (epoch === version && autoplay) play()
    } catch (reason) {
      if (epoch !== version) return
      status.value = 'error'
      retryDetection.value = detectOnOpen
      const failure = describeVideoOpenError(reason)
      openIssue.value =
        failure.kind === 'mismatch' ? failure.kind : null
      error.value = failure.message
    }
  }

  async function startDetection(): Promise<void> {
    const sid = sessionId
    if (!sid || isDetecting.value) return
    const epoch = version
    const request = commandChain.then(() => setWaveDetection(sid, true))
    commandChain = request.then(() => undefined, () => undefined)
    const state = await request
    if (sessionId !== sid || epoch !== version) return
    isDetecting.value = state.detecting
    result.value = null
    records.value = []
    status.value = 'warming'
  }

  async function stopDetection(): Promise<void> {
    const sid = sessionId
    if (!sid || !isDetecting.value) return
    const epoch = version
    const request = commandChain.then(() => setWaveDetection(sid, false))
    commandChain = request.then(() => undefined, () => undefined)
    const state = await request
    if (sessionId !== sid || epoch !== version) return
    isDetecting.value = state.detecting
    result.value = null
    alarms.clear()
    if (!error.value) status.value = 'idle'
    // Waveform playback, live acquisition, and CSV records remain untouched.
  }

  async function seek(timeS: number, resume = isPlaying.value): Promise<void> {
    const sid = sessionId
    if (!sid || isLive.value) return
    alarms.clear()
    pause()
    version += 1
    const epoch = version
    status.value = 'connecting'
    reachedEnd = false
    const request = commandChain.then(async () => {
      if (pendingRead) await pendingRead.catch(() => undefined)
      return seekWaveVideo(sid, Math.max(0, Math.min(duration.value || timeS, timeS)), developerToken(), scopeView()??{level:fitLevel.value})
    })
    commandChain = request.then(() => undefined, () => undefined)
    try {
      const packet = await request
      if (epoch !== version) return
      result.value = null
      records.value = []
      actualFrameRate.value = 0
      measuredStart = 0
      measuredFrames = 0
      await showFrame(packet, epoch)
      if (epoch === version && resume) play()
    } catch {
      if (epoch !== version) return
      failStream('跳转波形失败，请重新打开数据')
    }
  }

  function exportCSV(): void {
    if (!records.value.length) return
    const csv = waveformCSV(records.value)
    const href = URL.createObjectURL(new Blob(['\ufeff', csv], {type:'text/csv;charset=utf-8'}))
    const a = document.createElement('a')
    a.href = href
    a.download = 'waveform-detection.csv'
    a.click()
    URL.revokeObjectURL(href)
  }

  // 画面暂停时只读健康状态，不推进帧序列。旧会话返回值不得覆盖新会话。
  watch([isPlaying, hasSession, sourceKind, signedIn, isDetecting], (_values, _previous, cleanup) => {
    const sid = sessionId
    if (!signedIn() || !sid || isPlaying.value || error.value || !['live_demo','hantek'].includes(sourceKind.value)) return
    let cancelled = false
    let failures = 0
    let poll: ReturnType<typeof setTimeout>
    const check = async () => {
      try {
        const health = await acquisitionStatus(sid)
        if (cancelled || sessionId !== sid || error.value) return
        if (signedIn() && isDetecting.value && health.detecting) alarms.notify(sid, health.alarm_id)
        acquisition.value = health
        failures = 0
        if (health.failed) {failStream('实时采集失败，请重新连接采集源'); return}
      } catch {
        if (cancelled || sessionId !== sid || error.value) return
        if (++failures >= 3) {failStream('无法读取采集状态，请重新连接采集源'); return}
      }
      poll = setTimeout(check, 1000)
    }
    poll = setTimeout(check, 1000)
    cleanup(() => { cancelled = true; clearTimeout(poll) })
  })
  onBeforeUnmount(invalidate)
  return {
    alarm: alarms.alarm, pendingAlarms: alarms.pending, selectAlarm: alarms.select, acknowledgeAlarm: alarms.acknowledge,
    currentSession: () => sessionId, status, result, acquisition, error, openIssue, records, frameGeometry, renderedFrame, sourceFrameRate,
    currentTime, duration, isLive, sourceKind, videoWidth, videoHeight,
    actualFrameRate, isPlaying, hasSession, isDetecting, retryDetection,
    open, seek, play, pause, startDetection, stopDetection, suspendDisplay, invalidate, exportCSV,
  }
}
