/**
 * Single-flight, frame+result-synchronized Python video playback.
 *
 * No HTMLVideoElement is used on the monitor screen. Python reads every
 * original decoded frame and runs the six-region waveform detector.
 * UI requests one annotated frame at a time (backpressure) and paces display
 * to source FPS. Pausing stops requests; seeking requests a new detector state.
 */
import { onBeforeUnmount, ref, watch } from 'vue'
import { waveformCSV } from '../services/waveform-csv'
import { describeVideoOpenError } from '../utils/video-open-error.mjs'
import type { WaveResult as DetectionResult } from '../services/waveform-video'
import {
  openWaveVideo, readWaveFrame, seekWaveVideo, acquisitionStatus,
  setWaveDetection,
  type WaveFrame as AnnotatedFrame,
} from '../services/waveform-video'

export type StreamStatus = 'idle' | 'connecting' | 'warming' | 'running' | 'error'

export function useWaveformVideoStream(developerToken:()=>string|undefined=()=>undefined, signedIn=()=>true) {
  const status = ref<StreamStatus>('idle')
  const acquisition = ref<DetectionResult['acquisition']>()
  const result = ref<DetectionResult | null>(null)
  const error = ref('')
  const openIssue = ref<'mismatch' | 'oversize' | null>(null)
  const records = ref<DetectionResult[]>([])
  const renderedFrame = ref('')
  const sourceFrameRate = ref(0)
  const actualFrameRate = ref(0)
  const currentTime = ref(0)
  const duration = ref(0)
  const isLive = ref(false)
  const sourceKind = ref<import('../services/video-source').VideoSourceKind>('file')
  const videoWidth = ref(0)
  const videoHeight = ref(0)
  const isPlaying = ref(false)
  const hasSession = ref(false)
  const isDetecting = ref(false)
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
    pause()
    version += 1
    status.value = 'idle'
    result.value = null
    acquisition.value = undefined
    renderedFrame.value = ''
    error.value = ''
    openIssue.value = null
  }

  function invalidate(): void {
    suspendDisplay()
    sessionId = null
    hasSession.value = false
    isDetecting.value = false
    reachedEnd = false
    records.value = []
    isLive.value = false
    sourceKind.value = 'file'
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

  async function showFrame(packet: AnnotatedFrame, expectedVersion: number): Promise<void> {
    if (packet.ended || !packet.jpeg_base64 || !packet.result ||
        packet.time_s === undefined) return
    const uri = 'data:image/jpeg;base64,' + packet.jpeg_base64
    // Decode before advancing both the image and its related metrics.
    // Otherwise the <img> could still show the previous frame during the
    // browser's asynchronous JPEG decode, despite newer waveform data.
    const ready = new Image()
    ready.src = uri
    await ready.decode()
    if (expectedVersion !== version) return
    renderedFrame.value = uri
    currentTime.value = packet.time_s
    acquisition.value = packet.result.acquisition
    // Display continues when algorithm is disabled. No false verdicts or CSV.
    if (isDetecting.value && packet.detecting !== false) {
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
    const largeFrame = videoWidth.value * videoHeight.value >= 1280 * 720
    const targetDisplayFPS = largeFrame ? 15 : 24
    // CPU still analyzes every source frame and every result is exported.
    // A 1080p/30 video sends 15 JPEGs/second rather than 30 JPEGs/second.
    return Math.max(1, Math.min(6,
      Math.ceil(sourceFrameRate.value / targetDisplayFPS)))
  }

  function displayFrameInterval(): number {
    if (isLive.value) return 1000 / Math.max(1, Math.min(20, sourceFrameRate.value))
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
    timer = setTimeout(() => {
      timer = null
      void advance(expectedVersion)
    }, Math.max(0, delayMs))
  }

  async function advance(expectedVersion: number): Promise<void> {
    const sid = sessionId
    if (!isPlaying.value || !sid || expectedVersion !== version) return
    const started = performance.now()
    const reading = readWaveFrame(sid, displayBatchSize())
    pendingRead = reading
    try {
      const packet = await reading
      if (version !== expectedVersion || sid !== sessionId) return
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
    } catch (reason) {
      if (version !== expectedVersion) return
      pause()
      status.value = 'error'
      error.value = 'Python 视频帧读取失败：' + String(reason)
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
    // response from advancing the newly opened Python VideoCapture.
    const request = commandChain.then(async () => {
      if (pendingRead) await pendingRead.catch(() => undefined)
      return openWaveVideo(Math.max(0, timeS), detectOnOpen, developerToken())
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
      await showFrame(session.frame, epoch)
      if (epoch === version && autoplay) play()
    } catch (reason) {
      if (epoch !== version) return
      status.value = 'error'
      const failure = describeVideoOpenError(reason)
      openIssue.value =
        failure.kind === 'mismatch' || failure.kind === 'oversize' ? failure.kind : null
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
    status.value = 'idle'
    // Video playback, camera stream, and CSV records remain untouched.
  }

  async function seek(timeS: number, resume = isPlaying.value): Promise<void> {
    const sid = sessionId
    if (!sid || isLive.value) return
    pause()
    version += 1
    const epoch = version
    status.value = 'connecting'
    reachedEnd = false
    const request = commandChain.then(async () => {
      if (pendingRead) await pendingRead.catch(() => undefined)
      return seekWaveVideo(sid, Math.max(0, Math.min(duration.value || timeS, timeS)), developerToken())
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
    } catch (reason) {
      if (epoch !== version) return
      status.value = 'error'
      error.value = 'Python 跳转视频失败：' + String(reason)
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
  watch([isPlaying, hasSession, sourceKind, signedIn], (_values, _previous, cleanup) => {
    const sid = sessionId
    if (!signedIn() || !sid || isPlaying.value || !['live_demo','hantek'].includes(sourceKind.value)) return
    let cancelled = false
    let poll: ReturnType<typeof setTimeout>
    const check = async () => {
      try {
        const health = await acquisitionStatus(sid)
        if (cancelled || sessionId !== sid) return
        acquisition.value = health
        if (health.failed) {status.value='error'; return}
      } catch {
        if (!cancelled && sessionId === sid) status.value='error'
        return
      }
      poll = setTimeout(check, 1000)
    }
    poll = setTimeout(check, 1000)
    cleanup(() => { cancelled = true; clearTimeout(poll) })
  })
  onBeforeUnmount(invalidate)
  return {
    currentSession: () => sessionId, status, result, acquisition, error, openIssue, records, renderedFrame, sourceFrameRate,
    currentTime, duration, isLive, sourceKind, videoWidth, videoHeight,
    actualFrameRate, isPlaying, hasSession, isDetecting,
    open, seek, play, pause, startDetection, stopDetection, suspendDisplay, invalidate, exportCSV,
  }
}
