/**
 * Single-flight, frame+result-synchronized Python video playback.
 *
 * No HTMLVideoElement is used on the monitor screen. Python reads every
 * original decoded frame and runs the six-region waveform detector.
 * UI requests one annotated frame at a time (backpressure) and paces display
 * to source FPS. Pausing stops requests; seeking requests a new detector state.
 */
import { onBeforeUnmount, ref } from 'vue'
import { describeVideoOpenError } from '../utils/video-open-error.mjs'
import type { WaveResult as DetectionResult } from '../services/waveform-video'
import {
  openWaveVideo, readWaveFrame, seekWaveVideo,
  setWaveDetection,
  type WaveFrame as AnnotatedFrame,
} from '../services/waveform-video'

export type StreamStatus = 'idle' | 'connecting' | 'warming' | 'running' | 'error'

export function useWaveformVideoStream() {
  const status = ref<StreamStatus>('idle')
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
  const sourceKind = ref<'file' | 'rtsp' | 'usb' | 'demo' | 'csv'>('file')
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

  function invalidate(): void {
    pause()
    version += 1
    sessionId = null
    hasSession.value = false
    isDetecting.value = false
    reachedEnd = false
    status.value = 'idle'
    result.value = null
    records.value = []
    isLive.value = false
    sourceKind.value = 'file'
    sourceFrameRate.value = 0
    currentTime.value = 0
    duration.value = 0
    videoWidth.value = 0
    videoHeight.value = 0
    renderedFrame.value = ''
    actualFrameRate.value = 0
    measuredStart = 0
    measuredFrames = 0
    lastPerformanceLog = 0
    error.value = ''
    openIssue.value = null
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
    // Display continues when algorithm is disabled. No false verdicts or CSV.
    if (isDetecting.value && packet.detecting !== false) {
      result.value = packet.result
      if (packet.samples?.length) records.value.push(...packet.samples)
      records.value.push(packet.result)
      if (isLive.value && records.value.length > 3000) records.value.splice(0, 1000)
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
    if (isPlaying.value || !sessionId || status.value === 'error' || status.value === 'connecting') return
    if (reachedEnd) {
      void seek(0, true)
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
      return openWaveVideo(Math.max(0, timeS), detectOnOpen)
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
      return seekWaveVideo(sid, Math.max(0, Math.min(duration.value || timeS, timeS)))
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
    const signalFields = ['start_index','samples','valid','outside','rail_samples','mean_scan','mean_beam',
      'triggers','host_first_ms','host_last_ms','periods','period_s','geometry_start','geometry_samples',
      'peak_hits','geometry_updated','trace_state','trace_begin_s','trace_end_s',
      'trace_count','trace_gap','trace_fraction','trace_switches'] as const
    const columns = ['frame', 'time_s', 'status', ...[1,2,3,4,5,6].map(n=>'entropy_'+n),
      'symmetry_12','symmetry_34','symmetry_56','baseline_configured','baseline_pixels','baseline_bad', 'abnormal_run_s',
      'bad_regions','bad_pairs','invalid_regions','reason','role_detection','expansion_left_pixels','expansion_right_pixels','side_left_error_px','side_right_error_px','top_left_error_px','top_right_error_px',...signalFields]
    const number = (v: number | null) => v === null ? '' : v.toFixed(6)
    const csv = [columns.join(','), ...records.value.map(x => [
      x.frame_index, x.time_s.toFixed(6), x.status, ...x.entropy.map(number),
      ...x.symmetry.map(number), x.baseline_configured, x.baseline_pixels ?? '', x.baseline_bad, x.abnormal_run_s.toFixed(6),
      x.bad_regions.join(';'),x.bad_pairs.join(';'),x.invalid_regions.join(';'),x.reason,
      x.role_detection,...(x.role_scores??[null,null,null,null,null,null]).map(number),
      ...signalFields.map(key=>x.signal?.[key]??'')
    ].join(','))].join('\r\n')
    const href = URL.createObjectURL(new Blob(['\ufeff', csv], {type:'text/csv;charset=utf-8'}))
    const a = document.createElement('a')
    a.href = href
    a.download = 'waveform-detection.csv'
    a.click()
    URL.revokeObjectURL(href)
  }

  onBeforeUnmount(invalidate)
  return {
    status, result, error, openIssue, records, renderedFrame, sourceFrameRate,
    currentTime, duration, isLive, sourceKind, videoWidth, videoHeight,
    actualFrameRate, isPlaying, hasSession, isDetecting,
    open, seek, play, pause, startDetection, stopDetection, invalidate, exportCSV,
  }
}
