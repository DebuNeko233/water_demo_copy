/** 仅开放正式监控入口。实验台不应借桌面桥访问设备。 */
const reads = new Set([
  '/api/users/status', '/api/video/source', '/api/waveform/profile',
  '/api/waveform/profile/defaults', '/api/waveform/algorithms', '/api/raw-signal/scenarios',
])
const writes = new Set([
  '/api/incidents/list', '/api/incidents/detail', '/api/incidents/view', '/api/incidents/replay',
  '/api/video/stop', '/api/recordings/preview',
  '/api/recordings/start', '/api/recordings/stop', '/api/recordings/status', '/api/recordings/list',
  '/api/recordings/open', '/api/recordings/view', '/api/recordings/export',
  '/api/users/setup', '/api/users/login', '/api/users/logout', '/api/users/operations',
  '/api/users/accounts', '/api/users/accounts/create', '/api/users/accounts/delete', '/api/users/password',
  '/api/video/source/config', '/api/video/source/save', '/api/video/source/recording-info',
  '/api/video/snapshot', '/api/waveform/profile/save', '/api/waveform/archive/export',
  '/api/waveform/archive/import', '/api/waveform/open', '/api/waveform/alarm', '/api/waveform/acquisition/status', '/api/video/next',
  '/api/video/seek', '/api/video/align', '/api/video/detection/start', '/api/video/detection/stop',
])

export function monitorRequestAllowed(method: string, path: string): boolean {
  return method === 'GET' ? reads.has(path) : method === 'POST' && writes.has(path)
}
