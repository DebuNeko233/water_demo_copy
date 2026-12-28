import { app, BrowserWindow, dialog, ipcMain, shell } from 'electron'
import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process'
import { existsSync, writeFileSync } from 'node:fs'
import { lstat, mkdir } from 'node:fs/promises'
import path from 'node:path'
import type { CrtRunConfig } from '../shared/injectorConfig'
import { defaultHardwareRanges, hardwareBlockSizes, validHardwareBlockSize, validHardwareRanges } from '../shared/hardwareRanges'

import type { RecordingConfig, ExportConfig } from '../shared/collector'
import type { DataFolder } from '../shared/bridge'
import { CollectorAccess } from './collector-access'

let window: BrowserWindow | null = null
let recorder: ChildProcessWithoutNullStreams | null = null
let recording = false
let monitorOnly = false
let hardware = false
let offline: ChildProcessWithoutNullStreams | null = null
const grants = new CollectorAccess()
const defaultOutput = () => path.join(app.getPath('documents'), 'ZhuruWaveRecordings')

export function collectorOwnsDevice() { return hardware }
export async function stopCollector() {
  grants.reset()
  pendingSnapshot=null
  snapshotInFlight=0
  const child = recorder
  offline?.kill()
  if (!child) return
  await new Promise<void>(resolve => {
    const timeout = setTimeout(()=>{child.kill();resolve()}, 10000)
    child.once('close',()=>{clearTimeout(timeout);resolve()})
    if (child.stdin.writable) child.stdin.end('stop\n')
  })
}

function crtFlags(cfg: CrtRunConfig): string[] {
  const gate = cfg.ttlMode === 'active_high' ? 'high' :
    cfg.ttlMode === 'active_low' ? 'low' :
    cfg.ttlMode === 'sync_pulse' ? 'pulse' :
    cfg.debugCandidate === 'high' ? 'high' :
    cfg.debugCandidate === 'low' ? 'low' :
    cfg.debugCandidate === 'raw' ? 'raw' : 'unverified'
  const finite = (v: number, lo: number, hi: number, key: string): string => {
    if (typeof v !== 'number' || !Number.isFinite(v) || v < lo || v > hi)
      throw new Error(key + ' 参数不合法')
    return String(v)
  }
  const mode = cfg.windowMode ?? 'legacy'
  if (!['legacy','count','time','phosphor'].includes(mode))
    throw new Error('无效的点云保留方式')
  return ['--crt-enabled', '1',
    '--crt-x', String(numeric(cfg.xChannel, 0, 3, 'CRT X')),
    '--crt-y', String(numeric(cfg.yChannel, 0, 3, 'CRT Y')),
    '--crt-ttl', String(numeric(cfg.ttlChannel, 0, 3, 'CRT TTL')),
    '--crt-delay', String(numeric(cfg.ttlDelaySamples, -2048, 2048, 'TTL 延迟')),
    '--crt-width', String(numeric(cfg.rasterWidth ?? 800, 160, 960, '显示宽度')),
    '--crt-height', String(numeric(cfg.rasterHeight ?? 500, 160, 640, '显示高度')),
    '--crt-threshold', finite(cfg.ttlThresholdV, -100, 100, 'TTL 阈值'),
    '--crt-center-x', finite(cfg.centerXV, -100, 100, 'X 中心'),
    '--crt-center-y', finite(cfg.centerYV, -100, 100, 'Y 中心'),
    '--crt-px-x', finite(cfg.pixelsPerVX, 1, 2000, 'X 比例'),
    '--crt-px-y', finite(cfg.pixelsPerVY, 1, 2000, 'Y 比例'),
    '--crt-invert-x', cfg.invertX ? '1' : '0',
    '--crt-invert-y', cfg.invertY ? '1' : '0',
    '--crt-gate', gate,
    '--crt-window', mode,
    '--crt-points', String(numeric(cfg.pointLimit ?? 100000, 1000, 1000000, '点数上限')),
    '--crt-seconds', finite(cfg.windowSeconds ?? 2.5, .001, 60, '保留时间'),
    '--crt-clear', String(numeric(cfg.clearToken ?? 0, 0, 2147483647, '清屏序号')),
    '--crt-request', String(numeric(cfg.requestId ?? 0, 0, 2147483647, '显示请求序号')),
    '--crt-active', cfg.active === false ? '0' : '1']
}
const nativePath = (): string => {
  const filename = process.platform === 'win32' ? 'zw_acq.exe' : 'zw_acq'
  return app.isPackaged
    ? path.join(process.resourcesPath, 'backend/runtime/Lib/site-packages/zhuru_wave_backend/services/hantek', filename)
    : path.join(app.getAppPath(), 'backend/src/zhuru_wave_backend/services/hantek', filename)
}
const numeric = (n: unknown, min: number, max: number, name: string): number => {
  if (typeof n !== 'number' || !Number.isInteger(n) || n < min || n > max) throw new Error(`${name} 必须在 ${min}～${max} 范围内`)
  return n
}
const requirePath = (s: unknown, key: string): string => {
  if (typeof s !== 'string' || !s.trim()) throw new Error(`${key} 不能为空`)
  return grants.check(s, key === '输入文件' || key === '回放路径' ? 'input' : 'output')
}
// Full density snapshots are replaceable. Keep at most one in-flight frame
// and one newest waiting frame, even when the renderer is slow or frozen.
let snapshotSerial = 0
let snapshotInFlight = 0
let pendingSnapshot: object | null = null
function flushSnapshot() {
  if (snapshotInFlight || !pendingSnapshot || !window || window.isDestroyed()) return
  const next = pendingSnapshot
  pendingSnapshot = null
  snapshotInFlight = ++snapshotSerial
  window.webContents.send('collector:event', { ...next, transport_id: snapshotInFlight })
}
const event = (payload: object): void => {
  if (!window || window.isDestroyed() || !grants.active) return
  const info = payload as { type?: string, window_mode?: string }
  if (info.type === 'connecting' || info.type === 'started' || info.type === 'replay_started') {
    pendingSnapshot = null
    snapshotInFlight = 0
  }
  if (info.type === 'crt_density' && info.window_mode) {
    pendingSnapshot = payload
    flushSnapshot()
  } else {
    if (info.type === 'crt_reconfigured') pendingSnapshot = null
    window.webContents.send('collector:event', payload)
  }
}
function parseLines(child: ChildProcessWithoutNullStreams, cb: (x: any) => void): void {
  let stdout = ''
  child.stdout.setEncoding('utf8')
  child.stdout.on('data', (text: string) => {
    stdout += text
    // A 960x640 uint32+age snapshot can exceed 4 MB after Base64.
    // Limit each complete line, not the sum of several messages in one chunk.
    const maxLine = 5_000_000
    let pos: number
    while ((pos = stdout.indexOf('\n')) !== -1) {
      const line = stdout.slice(0, pos).trim()
      stdout = stdout.slice(pos + 1)
      if (!line) continue
      if (line.length > maxLine) {
        cb({ type: 'error', message: '采集进程输出过大' })
        continue
      }
      try { cb(JSON.parse(line)) } catch { cb({ type: 'error', message: `采集进程返回非法数据: ${line.slice(0, 160)}` }) }
    }
    if (stdout.length > maxLine) {
      cb({ type: 'error', message: '采集进程输出过大' })
      stdout = ''
    }
  })
  child.stderr.setEncoding('utf8')
  child.stderr.on('data', (text: string) => cb({ type: 'log', message: text.slice(0, 4000) }))
}
function runNative(args: string[], listener: (x: any) => void): Promise<number> {
  const exe = nativePath()
  if (!existsSync(exe)) return Promise.reject(new Error(`找不到原生采集程序 ${exe}，请检查采集组件`))
  if (offline) return Promise.reject(new Error('离线任务尚未结束'))
  return new Promise((resolve, reject) => {
    const cp = spawn(exe, args, { cwd: path.dirname(exe), windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] })
    offline = cp
    let resolved = false
    const epoch=grants.generation
    parseLines(cp, payload=>{if(epoch===grants.generation)listener(payload)})
    cp.on('error', error => { if (!resolved) { resolved = true; reject(error) } })
    cp.on('close', code => {
      if (offline === cp) offline = null
      if (!resolved) { resolved = true; resolve(code ?? 1) }
    })
  })
}
// 所有操作先检查主窗口、主 frame 与当前开发者会话。原生参数由主进程生成。
export function registerCollector(
  current:()=> BrowserWindow | null,
  checkSender:(e:Electron.IpcMainInvokeEvent)=>void,
  requireDeveloper:(token:unknown)=>Promise<void>,
  monitorUsesDevice:(token:string)=>Promise<boolean>,
  dataFolder:(token:string)=>Promise<DataFolder>,
) {
  function handle<Args extends unknown[]>(name:string, fn:(event:Electron.IpcMainInvokeEvent,...args:Args)=>unknown) {
    ipcMain.handle('collector:'+name,async (e, token:unknown, ...args:Args)=>{
      checkSender(e)
      if(typeof token !== 'string'||!token)throw new Error('Developer access required')
      const epoch = grants.generation
      await requireDeveloper(token)
      checkSender(e)
      if(grants.generation !== epoch)throw new Error('登录状态已变化')
      window = current()
      grants.authorize(token,defaultOutput())
      return fn(e,...args)
    })
  }
  ipcMain.on('collector:ack', (e, id: number) => {
    if (!grants.active || e.sender !== window?.webContents || e.senderFrame !== e.sender.mainFrame || id !== snapshotInFlight) return
    snapshotInFlight = 0
    flushSnapshot()
  })
  handle('directory', async () => {
    const epoch = grants.generation
    const r = await dialog.showOpenDialog(window!, { properties: ['openDirectory', 'createDirectory'], title: '选择目录' })
    return r.canceled ? null : grants.allow(r.filePaths[0], 'output', epoch)
  })
  handle('open-output', async (_, output: string) => {
    const epoch = grants.generation
    const directory = requirePath(output, '保存目录')
    if (directory === path.resolve(defaultOutput())) await mkdir(directory, { recursive: true })
    // 只打开已授权的目录，避免被替换为文件或目录联接后交给系统打开。
    const info = await lstat(directory)
    if (!info.isDirectory() || info.isSymbolicLink() || epoch !== grants.generation)
      throw new Error('录制文件夹不可用')
    const error = await shell.openPath(directory)
    if (error) throw new Error(error)
  })
  handle('input', async (_,directory?:boolean) => {
    const epoch = grants.generation
    const r = await dialog.showOpenDialog(window!, { properties: [directory===true?'openDirectory':'openFile'], filters: [{ name: '采集数据', extensions: ['zwraw'] }], title: '选择记录文件或整个采集目录' })
    return r.canceled ? null : grants.allow(r.filePaths[0], 'input', epoch)
  })
  handle('replay-file', async () => {
    const epoch = grants.generation
    const r = await dialog.showOpenDialog(window!, {
      properties: ['openFile'],
      filters: [{ name: 'CRT 波形记录', extensions: ['zwraw', 'csv'] }],
      title: '选择已保存的同步 X/Y/TTL 波形'
    })
    return r.canceled ? null : grants.allow(r.filePaths[0], 'input', epoch)
  })
  handle('status', async () => {
    const epoch = grants.generation
    const root = await dataFolder(grants.token)
    if (epoch !== grants.generation) throw new Error('登录状态已变化')
    let output = defaultOutput(), exports = output
    if (root.custom) {
      output = exports = ''
      if (root.available) {
        const folder = path.join(root.directory, 'recordings')
        output = grants.allow(folder, 'output', epoch)
        exports = grants.allow(path.join(folder, 'exports'), 'output', epoch)
      }
    }
    return { recording, available: existsSync(nativePath()), platform: process.platform,
      defaultOutput: output, defaultExport: exports }
  })
  handle('capabilities', async (_, source: 'mock' | 'hantek', mask: number) => {
    if (!['mock','hantek'].includes(source)) throw new Error('未知设备源')
    const args = ['--mode', 'capabilities', '--source', source, '--mask', String(numeric(mask, 1, 15, '通道掩码'))]
    const logs: any[] = []
    const code = await runNative(args, x => logs.push(x))
    if (code !== 0) throw new Error(logs.find(x => x.type === 'error')?.message || '读取设备采样档位失败')
    const cap = logs.find(x => x.type === 'capabilities')
    if (!cap || !Array.isArray(cap.rates_hz) || !cap.rates_hz.length) throw new Error('设备未报告有效采样率档位')
    return { rates: cap.rates_hz as number[], recommended: cap.recommended_hz as number,
      note: cap.note as string }
  })
  const beginAcquisition = async (cfg: RecordingConfig, displayOnly: boolean) => {
    if (recorder || recording || offline) throw new Error('已有采集进程运行中')
    const exe = nativePath()
    if (!existsSync(exe)) throw new Error('原生程序未编译，请检查采集组件')
    if (!['mock', 'hantek'].includes(cfg.source)) throw new Error('无效的数据源')
    if (!['V', 'mV'].includes(cfg.unit)) throw new Error('无效的电压单位')
    const names = cfg.names
    if (!Array.isArray(names) || names.length !== 4 || names.some(s => typeof s !== 'string' || !s.trim() || s.length > 60 || s.includes('|')))
      throw new Error('请设置四个有效的通道名称，不能使用 |')
    const rangeIndices = cfg.rangeIndices === undefined ? defaultHardwareRanges() : cfg.rangeIndices
    if (!validHardwareRanges(rangeIndices)) throw new Error('无效的硬件量程配置')
    const args = ['--mode', displayOnly ? 'view' : 'record', '--source', cfg.source,
      '--mask', String(numeric(cfg.mask, 1, 15, '通道')),
      '--rate', String(numeric(cfg.rate, 100, 1000000000, '采样率')),
      '--unit', cfg.unit, '--names', names.join('|'),
      '--range-indices', rangeIndices.join(',')]
    if (cfg.source === 'hantek') {
      const size = cfg.blockSize === undefined ? hardwareBlockSizes[0] : cfg.blockSize
      if (!validHardwareBlockSize(size)) throw new Error('单次采样点数应为 8192 或 4096')
      args.push('--block-size', String(size))
    }
    if (!displayOnly) args.push(
      '--output', requirePath(cfg.output, '保存目录'),
      '--segment-seconds', String(numeric(cfg.segmentSeconds, 1, 3600, '分段秒数')),
      '--segment-mb', String(numeric(cfg.segmentMb, 1, 4096, '分段大小')))
    if (cfg.injector) {
      args.push('--display-ttl-channel', String(numeric(cfg.injector.ttlChannel, 0, 3, 'TTL 模拟通道')))
      args.push('--display-ttl-delay', String(numeric(cfg.injector.ttlDelaySamples, -2048, 2048, 'TTL 样本偏移')))
    }
    const cloud = cfg.cloud ?? cfg.injector
    if (cloud) {
      const raw = cloud.ttlMode === 'unverified' && cloud.debugCandidate === 'raw'
      const ids = raw ? [cloud.xChannel, cloud.yChannel] :
        [cloud.xChannel, cloud.yChannel, cloud.ttlChannel]
      if (new Set(ids).size === ids.length && ids.every(id => (cfg.mask & (1 << id)) !== 0))
        args.push(...crtFlags(cloud))
    }
    const child = spawn(exe, args, { cwd: path.dirname(exe), windowsHide: true, stdio: ['pipe', 'pipe', 'pipe'] })
    child.stdin.on('error', () => { /* 设备退出时可能已关闭标准输入。 */ })
    recorder = child
    recording = true
    monitorOnly = displayOnly
    event({ type: 'connecting' })
    const epoch=grants.generation
    parseLines(child, payload => {
      if(epoch!==grants.generation)return
      if (payload.type === 'stopped' && payload.folder && !displayOnly && grants.active) {
        grants.allow(payload.folder, 'input', grants.generation)
      }
      if (!displayOnly && payload.type === 'started' && cfg.injector && typeof payload.folder === 'string') {
        try {
          // Sidecar is a snapshot of display-only settings; do not modify .zwraw.
          writeFileSync(path.join(payload.folder, 'crt_display_settings.json'),
            JSON.stringify({
              format: 'nv6200a-crt-display-v1',
              channel_clock: 'same HT6004BX ADC device; physical continuity unverified',
              ttl_polarity_hardware_verified: false,
              ttl_polarity_user_selected: ['active_high', 'active_low'].includes(
                String((cfg.injector as { ttlMode?: string }).ttlMode)),
              ...(cfg.injector as object)
            }, null, 2), { encoding: 'utf8', flag: 'wx' })
        } catch (error) {
          event({ type: 'log', message: 'CRT 显示配置存档失败：' + String(error) })
        }
      }
      event(payload)
    })
    child.on('error', e => event({ type:'error', message: e.message }))
    child.on('close', code => {
      recording = false
      recorder = null
      monitorOnly = false
      if(epoch===grants.generation)event({ type: 'process_exit', code })
      hardware = false
    })
    return { started: true }
  }
  async function begin(cfg:RecordingConfig, displayOnly:boolean) {
    if(hardware || recorder || offline) throw new Error('请等待当前任务结束')
    const epoch = grants.generation
    hardware = cfg.source === 'hantek'
    try {
      if(hardware && await monitorUsesDevice(grants.token)) {
        throw new Error('监控正在使用 HT6004BX。可直接使用监控录制，或停止检测及录制后断开设备。')
      }
      if(epoch !== grants.generation) throw new Error('登录状态已变化')
      return await beginAcquisition(cfg,displayOnly)
    } catch(error) {
      if(!recorder)hardware = false
      throw error
    }
  }
  handle('record', (_, cfg: RecordingConfig) => begin(cfg, false))
  handle('display', (_, cfg: RecordingConfig) => begin(cfg, true))
  handle('crt-update', async (_, cfg: CrtRunConfig) => {
    if (!recording || !recorder || !recorder.stdin.writable)
      throw new Error('没有正在运行的采集进程')
    const flags = crtFlags(cfg)
    // Framed ASCII-only, validated numeric arguments, never modify raw ADC/USB settings.
    recorder.stdin.write('crt ' + flags.join(' ') + '\n')
    return { updated: true }
  })
  handle('stop', async () => {
    if (!recorder) return { stopped: true }
    if(recorder.stdin.writable)recorder.stdin.write('stop\n')
    return { stopped: false, message: monitorOnly ? '已请求停止实时显示' : '已请求停止，等待数据写盘完成' }
  })
  handle('replay', async (_, cfg: {
    input: string, ttlChannel: number, ttlDelaySamples: number, injector?: CrtRunConfig
  }) => {
    if (recording || hardware) throw new Error('录制期间不能执行离线 CRT 回放')
    const args = ['--mode', 'replay-injector', '--input', requirePath(cfg.input, '回放路径'),
      '--display-ttl-channel', String(numeric(cfg.ttlChannel, 0, 3, 'TTL 通道')),
      '--display-ttl-delay', String(numeric(cfg.ttlDelaySamples, -2048, 2048, 'TTL 样本延时')),
      '--max-packets', '120']
    if (cfg.injector) args.push(...crtFlags(cfg.injector))
    let errorMessage = ''
    const status = await runNative(args, message => {
      if (message.type === 'error') errorMessage = String(message.message || '回放解析失败')
      event(message)
    })
    if (status !== 0) throw new Error(errorMessage || '原始波形回放失败')
    return { complete: true }
  })
  handle('export', async (_, cfg: ExportConfig) => {
    if (!['V','mV'].includes(cfg.unit)) throw new Error('无效输出单位')
    const args = ['--mode','export','--input',requirePath(cfg.input,'输入文件'), '--output',requirePath(cfg.output,'输出目录'),
      '--mask',String(numeric(cfg.mask,1,15,'导出通道')),
      '--start',String(numeric(cfg.start,0,Number.MAX_SAFE_INTEGER,'起始点')),
      '--count',String(numeric(cfg.count,0,Number.MAX_SAFE_INTEGER,'导出数量')),
      '--points-per-file',String(numeric(cfg.pointsPerFile,256,200000,'每份点数')),
      '--unit',cfg.unit]
    const logs: any[] = []
    const code = await runNative(args, x => {
      if (x.type === 'export_done' || x.type === 'error') logs.push(x)
      event(x)
    })
    if (code !== 0) throw new Error(logs.find(x => x.type === 'error')?.message || `分割器返回错误码 ${code}`)
    return logs.find(x => x.type === 'export_done') || { type: 'export_done' }
  })
}
