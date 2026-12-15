import { contextBridge, ipcRenderer, webUtils } from 'electron'
import type { BackendEvent, BackendStatus, DesktopBridge } from '../shared/bridge'

// 只把经过明确设计的白名单方法提供给 Vue，不暴露原始 ipcRenderer。
let account: string | undefined
let expired: (()=>void) | undefined
const desktop: DesktopBridge = {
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
    selectVideoFile: (token) => ipcRenderer.invoke('system:select-video-file', token),
    chooseProfileArchive: (token) => ipcRenderer.invoke('system:choose-profile-archive', token),
    saveProfileArchive: (token) => ipcRenderer.invoke('system:save-profile-archive', token),
    getPathForFile: (file) => webUtils.getPathForFile(file),
    openRecordings: (token) => ipcRenderer.invoke('system:open-recordings', token),
    openLogs: (target, token) => ipcRenderer.invoke('system:open-logs', target, token),
    minimize: () => ipcRenderer.invoke('system:minimize'),
    toggleMaximize: () => ipcRenderer.invoke('system:toggle-maximize'),
    closeWindow: () => ipcRenderer.invoke('system:close-window'),
  },
}

// contextIsolation 下 Renderer 只能通过 window.desktop 调用受控桌面功能。
contextBridge.exposeInMainWorld('desktop', desktop)
