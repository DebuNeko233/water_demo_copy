import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { BackendEvent, BackendStatus, DesktopBridge } from '../shared/bridge'

// 只把经过明确设计的白名单方法提供给 Vue，不暴露原始 ipcRenderer。
let account: string | undefined
let expired: (()=>void) | undefined
// 采集命令只允许经已登录的开发者会话发送，渲染器不能指定子程序路径。
const collectorCall = (action: string,...args:unknown[]) =>
  ipcRenderer.invoke('collector:'+action,account,...args)
const desktop: DesktopBridge = {
  collector: {
    chooseDirectory:()=>collectorCall('directory'),
    openOutput:directory=>collectorCall('open-output',directory),
    chooseInput:directory=>collectorCall('input',directory),
    chooseReplay:()=>collectorCall('replay-file'),
    status:()=>collectorCall('status'),
    capabilities:(source,mask)=>collectorCall('capabilities',source,mask),
    record:cfg=>collectorCall('record',cfg),
    display:cfg=>collectorCall('display',cfg),
    stop:()=>collectorCall('stop'),
    updateCrt:cfg=>collectorCall('crt-update',cfg),
    exportCsv:cfg=>collectorCall('export',cfg),
    replay:cfg=>collectorCall('replay',cfg),
    onEvent(callback){
      const handler=(_:Electron.IpcRendererEvent,data:import('../shared/collector').AcqEvent)=>{
        try { if(account)callback(data) }
        finally { if (data.transport_id)ipcRenderer.send('collector:ack',data.transport_id) }
      }
      ipcRenderer.on('collector:event',handler)
      return ()=>ipcRenderer.removeListener('collector:event',handler)
    }
  },
  backend: {
    onSessionEnded(listener) {
      expired=listener
      return ()=>{if(expired===listener)expired=undefined}
    },
    async developmentLogin() {
      const data = await ipcRenderer.invoke('backend:dev-login')
      if (data) account = data.admin_token
      return data
    },
    async request(method, path, body) {
      const sent = account
      try {
        const data = await ipcRenderer.invoke('backend:request', method, path, body, sent)
        if (path === '/api/users/login' || path === '/api/users/setup') account = data.admin_token
        if (path === '/api/users/logout' && sent === account) account = undefined
        return data
      } catch (error) {
        if (sent && sent === account && String(error).includes('LOGIN_REQUIRED')) {
          account = undefined
          expired?.()
        }
        throw error
      }
    },
    onEvent(listener) {
      // 返回取消订阅函数，Vue 组件销毁后可以移除 IPC 监听，避免重复回调。
      const handler = (_event: Electron.IpcRendererEvent, message: BackendEvent) => listener(message)
      ipcRenderer.on('backend:event', handler)
      return () => ipcRenderer.removeListener('backend:event', handler)
    },
    onStatus(listener) {
      const handler = (_event: Electron.IpcRendererEvent, status: BackendStatus) => listener(status)
      ipcRenderer.on('backend:status', handler)
      return () => ipcRenderer.removeListener('backend:status', handler)
    },
    status: () => ipcRenderer.invoke('backend:status'),
    diagnostics: () => ipcRenderer.invoke('backend:diagnostics'),
    retry: () => ipcRenderer.invoke('backend:retry'),
  },
  logging: {
    write: (level, source, message) => ipcRenderer.invoke('logging:write', level, source, message),
  },
  system: {
    selectFile: (token) => ipcRenderer.invoke('system:select-file', token),
    chooseProfileArchive: (token) => ipcRenderer.invoke('system:choose-profile-archive', token),
    saveProfileArchive: (token) => ipcRenderer.invoke('system:save-profile-archive', token),
    getPathForFile: (file) => webUtils.getPathForFile(file),
    dataFolder: (token, action) => ipcRenderer.invoke('system:data-folder', token, action),
    openRecordings: (token) => ipcRenderer.invoke('system:open-recordings', token),
    openLogs: (target, token) => ipcRenderer.invoke('system:open-logs', target, token),
    minimize: () => ipcRenderer.invoke('system:minimize'),
    toggleMaximize: () => ipcRenderer.invoke('system:toggle-maximize'),
    closeWindow: () => ipcRenderer.invoke('system:close-window'),
  },
}

// contextIsolation 下 Renderer 只能通过 window.desktop 调用受控桌面功能。
contextBridge.exposeInMainWorld('desktop', desktop)
