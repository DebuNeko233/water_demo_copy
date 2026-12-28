/** Electron is responsible for desktop permissions and process ownership. */

import { app, BrowserWindow, dialog, ipcMain, shell } from 'electron'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { collectorOwnsDevice, registerCollector, stopCollector } from './collector'
import { monitorRequestAllowed } from './monitor-api'
import { BackendManager } from './backend-manager'
import { EventStream } from './event-stream'
import { installLogging } from './logging'
import type { BackendStatus, DataFolder } from '../shared/bridge'
import { MONITOR_TITLE } from '../shared/monitor-title'

const mainDirectory = path.dirname(fileURLToPath(import.meta.url))
// One exact user-provided ICO is used for Windows exe, BrowserWindow and favicon.
const windowIconPath = app.isPackaged
  ? path.join(process.resourcesPath, 'icon.ico')
  : path.resolve(mainDirectory, '../../resources/icon.ico')
let mainWindow: BrowserWindow | null = null
let closing = false
let allowQuit = false

// 仅允许一个桌面应用实例，避免重复占用配置和托管多个 Python 进程。
if (!app.requestSingleInstanceLock()) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (!mainWindow) return
    if (mainWindow.isMinimized()) mainWindow.restore()
    mainWindow.focus()
  })
}

function publishStatus(status: BackendStatus): void {
  if (!closing && (status === 'offline' || status === 'failed')) void stopCollector()
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('backend:status', status)
  }
}

const backend = new BackendManager(publishStatus)
const stream = new EventStream(backend, (event) => {
  if (mainWindow && !mainWindow.isDestroyed()) {
    mainWindow.webContents.send('backend:event', event)
  }
})

// 合并连续点击“重新连接”触发的重试，避免并发重建 WebSocket/Python。
let retryPromise: Promise<void> | null = null

/** Manual retry also works when the developer started Python after Electron. */
function retryBackend(): Promise<void> {
  if (closing) return Promise.resolve()
  if (retryPromise) return retryPromise
  retryPromise = (async () => {
    stream.stop()
    await backend.stop()
    if (closing) return
    await backend.start()
    if (!closing) stream.connect()
  })().finally(() => { retryPromise = null })
  return retryPromise
}

// 每个 IPC 入口都必须确认消息来自当前窗口的主 frame，拒绝其他内容调用。
function checkSender(event: Electron.IpcMainInvokeEvent): void {
  if (!mainWindow || mainWindow.isDestroyed() ||
      event.sender !== mainWindow.webContents ||
      event.senderFrame !== mainWindow.webContents.mainFrame) {
    throw new Error('Unauthorized IPC sender')
  }
}

// Renderer 只能调用这些预先批准的 IPC；不能直接使用 Node.js 或传任意命令。
async function requireDeveloper(token: unknown): Promise<void> {
  if (typeof token !== 'string' || !token) throw new Error('Developer access required')
  await backend.request('POST', '/api/users/developer/check', { admin_token: token }, token)
}

function dataFolder(token: string): Promise<DataFolder> {
  return backend.request('POST', '/api/recordings/storage', {admin_token:token}, token) as Promise<DataFolder>
}

function registerIpc(): void {
  let opening = 0
  registerCollector(()=>mainWindow, checkSender, requireDeveloper, async token=>{
    const info = await backend.request('POST','/api/recordings/status',{admin_token:token},token) as {hardware_connected:boolean}
    return opening > 0 || info.hardware_connected !== false
  }, dataFolder)
  ipcMain.handle('backend:status', (event) => {
    checkSender(event)
    return backend.status
  })
  ipcMain.handle('backend:diagnostics', (event) => {
    checkSender(event)
    return backend.diagnostic
  })
  ipcMain.handle('backend:retry', (event) => {
    checkSender(event)
    return retryBackend()
  })
  ipcMain.handle('backend:dev-login', async event => {
    checkSender(event)
    if (app.isPackaged) return null
    await backend.request('GET', '/api/health')
    const file = path.join(app.getAppPath(), 'backend', '.venv', '.zv-dev-login')
    const key = await fs.promises.readFile(file, 'utf8')
    if (!/^[a-f0-9]{64}$/.test(key)) throw new Error('Development login unavailable')
    return backend.request('POST', '/api/users/dev-login', { key })
  })
  ipcMain.handle('backend:request', async (event, method: unknown, apiPath: unknown, body?: unknown, account?: string) => {
    checkSender(event)
    if ((method !== 'GET' && method !== 'POST') || typeof apiPath !== 'string' || !monitorRequestAllowed(method, apiPath)) {
      throw new Error('Invalid API request')
    }
    const connecting = apiPath === '/api/waveform/open' || apiPath === '/api/video/snapshot'
    if (connecting && collectorOwnsDevice()) throw new Error('请先停止 Wave Collector 采集')
    if (connecting) opening++
    try {
      const response = await backend.request(method, apiPath, body, account)
      if (apiPath === '/api/users/logout') await stopCollector()
      return response
    } catch(error) {
      if(String(error).includes('LOGIN_REQUIRED'))await stopCollector()
      throw error
    } finally {
      if (connecting) opening--
    }
  })
  ipcMain.handle('system:select-file', async (event, token?: unknown) => {
    checkSender(event)
    await requireDeveloper(token)
    const selection = await dialog.showOpenDialog(mainWindow!, { properties: ['openFile'] })
    return selection.canceled ? null : selection.filePaths[0]
  })
  ipcMain.handle('system:choose-profile-archive', async (event, token?: unknown) => {
    checkSender(event)
    await requireDeveloper(token)
    const choice = await dialog.showOpenDialog(mainWindow!, {
      title: '导入设备配置',
      filters: [{ name: '设备配置 ZIP', extensions: ['zip'] }],
      properties: ['openFile'],
    })
    return choice.canceled ? null : choice.filePaths[0]
  })
  ipcMain.handle('system:save-profile-archive', async (event, token?: unknown) => {
    checkSender(event)
    await requireDeveloper(token)
    const date = new Date().toISOString().slice(0, 10)
    const choice = await dialog.showSaveDialog(mainWindow!, {
      title: '导出设备配置',
      defaultPath: 'ZeboVision-device-profile-' + date + '.zip',
      filters: [{ name: '设备配置 ZIP', extensions: ['zip'] }],
    })
    return choice.canceled ? null : choice.filePath
  })
  // 日志内容也来自 Renderer，必须校验级别、模块名、长度和控制字符。
  ipcMain.handle('logging:write', (event, level: unknown, source: unknown, message: unknown) => {
    checkSender(event)
    // Renderer content is untrusted: accept only short, single-line, text-only events.
    if ((level !== 'info' && level !== 'warn' && level !== 'error') ||
        typeof source !== 'string' || !/^[a-zA-Z][a-zA-Z0-9_.-]{0,39}$/.test(source) ||
        typeof message !== 'string' || message.length < 1 || message.length > 1000 ||
        /[\r\n\x00-\x1f\x7f]/.test(message)) {
      throw new Error('Invalid renderer log entry')
    }
    console[level]('[renderer:' + source + ']', message)
  })
  // 只接受操作名。自定义路径必须来自本次原生选择器，不能由 Renderer 传入。
  ipcMain.handle('system:data-folder', async (event, token: string, action: unknown) => {
    checkSender(event)
    await requireDeveloper(token)
    const current = await dataFolder(token)
    if (action === 'read') return current
    if (action === 'open') {
      if (!current.available || await shell.openPath(current.directory)) throw new Error('数据文件夹不可用')
      return current
    }
    if (action !== 'choose' && action !== 'reset') throw new Error('Invalid folder action')
    let directory: string | null = null
    if (action === 'choose') {
      const result = await dialog.showOpenDialog(mainWindow!, {
        title: '选择数据文件夹', properties: ['openDirectory','createDirectory'],
        defaultPath: current.available ? current.directory : undefined,
      })
      checkSender(event)
      if (result.canceled || !result.filePaths.length) return current
      directory = result.filePaths[0]
    }
    return backend.request('POST', '/api/recordings/storage/save', {admin_token:token,directory}, token)
  })
  ipcMain.handle('system:open-recordings', async (event, token: unknown) => {
    checkSender(event)
    await requireDeveloper(token)
    const root = await dataFolder(token as string)
    if (!root.available) throw new Error('数据文件夹不可用')
    const directory = path.join(root.directory, 'recordings')
    fs.mkdirSync(directory, { recursive: true })
    if (fs.lstatSync(directory).isSymbolicLink()) throw new Error('Invalid recording directory')
    const error = await shell.openPath(directory)
    if (error) throw new Error(error)
  })
  ipcMain.handle('system:open-logs', async (event, target: unknown = 'python', token?: unknown) => {
    checkSender(event)
    await requireDeveloper(token)
    if (target !== 'python' && target !== 'electron') {
      throw new Error('Invalid log target')
    }
    // 开发 Python 是独立进程，日志与 Electron 不在同一个目录。
    const directory = app.isPackaged || target === 'electron'
      ? path.join(app.getPath('userData'), 'data', 'logs')
      : path.join(os.homedir(), '.python-electron-vue-sample', 'logs')
    fs.mkdirSync(directory, { recursive: true })
    const error = await shell.openPath(directory)
    if (error) throw new Error(error)
  })
  ipcMain.handle('system:minimize', (event) => {
    checkSender(event)
    mainWindow?.minimize()
  })
  ipcMain.handle('system:toggle-maximize', (event) => {
    checkSender(event)
    if (!mainWindow) return
    if (mainWindow.isMaximized()) mainWindow.unmaximize()
    else mainWindow.maximize()
  })
  ipcMain.handle('system:close-window', (event) => {
    checkSender(event)
    mainWindow?.close()
  })
}

function createWindow(show = true): BrowserWindow {
  mainWindow = new BrowserWindow({
    show,
    width: 1440,
    height: 900,
    minWidth: 1000,
    minHeight: 650,
    frame: false,
    autoHideMenuBar: true,
    backgroundColor: '#07111c',
    icon: windowIconPath,
    // 只经 Preload 暴露白名单 API：Renderer 保持沙箱、上下文隔离和无 Node 权限。
    webPreferences: {
      preload: path.join(mainDirectory, '../preload/index.cjs'),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
    },
  })
  // 禁止网页内容擅自打开新窗口或导航至任意外部地址。
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }))
  mainWindow.webContents.on('will-navigate', (event, url) => {
    const developmentUrl = process.env.ELECTRON_RENDERER_URL
    const indexFile = path.join(mainDirectory, '../renderer/index.html')
    const allowedFile = pathToFileURL(indexFile).href
    if (url !== allowedFile && !(developmentUrl && url.startsWith(developmentUrl))) {
      event.preventDefault()
    }
  })
  if (process.env.ELECTRON_RENDERER_URL) {
    void mainWindow.loadURL(process.env.ELECTRON_RENDERER_URL)
  } else {
    void mainWindow.loadFile(path.join(mainDirectory, '../renderer/index.html'))
  }
  const createdWindow = mainWindow
  mainWindow.webContents.on('render-process-gone',()=>{void stopCollector()})
  mainWindow.webContents.on('did-start-loading',()=>{void stopCollector()})
  mainWindow.on('closed', () => { mainWindow = null })
  return createdWindow
}

async function startBackend(): Promise<void> {
  try {
    await backend.start()
    if (!closing) stream.connect()
  } catch (error) {
    if (closing) return
    console.error('Python startup failed. Read the backend log for details:', error)
    publishStatus('failed')
  }
}

app.on('window-all-closed', () => app.quit())
// 正式退出前必须先停 WebSocket 和本应用拥有的 Python，再允许 Electron 真正退出。
app.on('before-quit', (event) => {
  if (allowQuit) return
  event.preventDefault()
  // 重复退出也要拦截，直到采集数据写盘和托管后端停机完成。
  if (closing) return
  closing = true
  stream.stop()
  void Promise.allSettled([stopCollector(), backend.stop()]).then(results => {
    for (const result of results) {
      if (result.status === 'rejected') console.error('Shutdown cleanup failed:', result.reason)
    }
  }).finally(() => {
    allowQuit = true
    app.quit()
  })
})

/**
 * Exercise the actual packaged Electron executable without opening a window.
 * CI runs this after bundling, so it catches missing resources and startup bugs
 * that testing python.exe alone cannot catch.
 */
async function runPackagedSmokeTest(): Promise<void> {
  let exitCode = 1
  let pythonPid: number | null = null
  let stage = 'application'
  let failure: string | undefined
  try {
    if (!app.isPackaged) throw new Error('Packaged smoke test requires a release build')
    // 冒烟测试用临时 userData，单独核对决定默认数据目录的应用名。
    if (app.getName() !== 'zhuru-wave') throw new Error('Unexpected packaged application name: ' + app.getName())
    // Reproduce normal startup: the user can interact with the monitor
    // while the packaged Python process is still initializing. An early API
    // request must wait for readiness instead of failing immediately.
    stage = 'backend'
    const starting = backend.start()
    const earlyHealth = backend.request('GET', '/api/health')
    const [, health] = await Promise.all([starting, earlyHealth]) as [void, { status: string }]
    pythonPid = backend.ownedPid
    if (backend.status !== 'ready') throw new Error('Python did not report READY')
    if (health.status !== 'ready') throw new Error('Early Python request was not queued until ready')
    const echo = await backend.request('POST', '/api/echo', { message: 'Electron smoke test' }) as {
      message: string
    }
    if (echo.message !== 'Electron smoke test') throw new Error('Python HTTP echo mismatch')
    // Also exercise the real ZeboVision entry screen, not just the Python transport.
    stage = 'signed-out monitor'
    registerIpc()
    const browser = createWindow(false)
    const result: unknown = await browser.webContents.executeJavaScript(
      `(() => {
        const title = document.querySelector('.app-title')?.textContent?.trim()
        const monitor = document.querySelector('.video-panel .panel-title')?.textContent?.trim()
        const controls = [...document.querySelectorAll('.heading-actions button')]
        const openVideo = controls.find(btn =>
          ['打开数据','连接采集源'].includes(btn.getAttribute('aria-label') ?? '') &&
          btn.querySelector('svg[aria-hidden="true"]') &&
          !btn.textContent?.trim())
        const gear = document.querySelector('button.algorithm-gear[aria-label="系统设置"]')
        const role = document.querySelector('button.role-switch')?.textContent?.trim()
        const fileInput = document.querySelector('input[type="file"]')
        const detection = [...document.querySelectorAll('.footer-actions button')]
        if (title !== ${JSON.stringify(MONITOR_TITLE)}) throw new Error('Packaged monitor title mismatch')
        if (monitor !== '检测画面' || role !== '登录' ||
            detection.length !== 2 || detection.some(button => !button.disabled) ||
            openVideo || gear || fileInput || document.querySelector('dialog[open], .video-footer')) {
          throw new Error('Packaged monitor must start signed out with detection disabled')
        }
        return 'ZeboVision signed-out monitor OK'
      })()`,
      true,
    )
    // Exercise Renderer → Preload → Main → electron.log, not just console output.
    stage = 'renderer logging'
    await browser.webContents.executeJavaScript(
      "window.desktop.logging.write('info', 'SmokeTest', 'Renderer log IPC roundtrip')",
      true,
    )
    const electronLog = path.join(app.getPath('userData'), 'data', 'logs', 'electron.log')
    if (!fs.readFileSync(electronLog, 'utf8').includes('[renderer:SmokeTest] Renderer log IPC roundtrip')) {
      throw new Error('Renderer log was not persisted into electron.log')
    }
    console.info('Packaged Electron and Python communication succeeded:', result)
    exitCode = 0
  } catch (error) {
    // 打包测试不转发子进程控制台，随报告返回失败阶段和简短原因。
    failure = error instanceof Error ? error.message : String(error)
    console.error('Packaged Electron smoke test failed:', error)
  } finally {
    await backend.stop()
    const report = process.env.APP_SMOKE_REPORT
    if (report) {
      try {
        fs.writeFileSync(report, JSON.stringify({ exitCode, pythonPid, stage, failure }), 'utf8')
      } catch (error) {
        console.error('Could not write smoke test report:', error)
        exitCode = 1
      }
    }
    app.exit(exitCode)
  }
}

/**
 * The companion integration test kills this Electron process with taskkill /F,
 * WITHOUT terminating its children. The Python parent watchdog must detect
 * that exit and shut down independently.
 */
async function runParentExitSmokeTest(): Promise<void> {
  try {
    if (!app.isPackaged) throw new Error('Requires a packaged Electron executable')
    const report = process.env.APP_SMOKE_REPORT
    if (!report) throw new Error('Missing APP_SMOKE_REPORT')
    await backend.start()
    if (backend.status !== 'ready' || !backend.ownedPid) {
      throw new Error('Python backend failed to start')
    }
    fs.writeFileSync(report, JSON.stringify({ pythonPid: backend.ownedPid }), 'utf8')
    // Keep the main process alive until the test kills it using taskkill /F.
    setInterval(() => {}, 5_000)
  } catch (error) {
    console.error('Parent-exit test setup failed:', error)
    await backend.stop()
    app.exit(1)
  }
}

// 冒烟测试只在 CI 打包程序中运行；正常启动才创建可见窗口和后端连接。
app.whenReady().then(() => {
  if (!app.hasSingleInstanceLock()) return
  installLogging()
  if (process.argv.includes('--smoke-parent-exit')) {
    void runParentExitSmokeTest()
    return
  }
  if (process.argv.includes('--smoke-test')) {
    void runPackagedSmokeTest()
    return
  }
  registerIpc()
  createWindow()
  void startBackend()
})
