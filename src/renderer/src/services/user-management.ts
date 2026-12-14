/** Device-local operator/admin switch. Admin tokens exist only in memory. */
import type { AlgorithmSettings } from '../utils/algorithm-settings.mjs'

export type UserRole = 'operator' | 'admin'
export interface UserStatus {
  role: 'operator'
  admin_configured: boolean
  supervisor_configured: boolean
  settings: AlgorithmSettings
}
export interface AdminSession {
  role: 'admin'
  admin_token: string
  settings: AlgorithmSettings
}
export function loadUserStatus(): Promise<UserStatus> {
  return window.desktop.backend.request<UserStatus>('GET', '/api/users/status')
}
export function setupAdministrator(password: string): Promise<AdminSession> {
  return window.desktop.backend.request<AdminSession>('POST', '/api/users/setup', { password })
}
export function loginAdministrator(password: string): Promise<AdminSession> {
  return window.desktop.backend.request<AdminSession>('POST', '/api/users/login', { password })
}
export function logoutAdministrator(adminToken: string): Promise<{ role: 'operator' }> {
  return window.desktop.backend.request('POST', '/api/users/logout', {
    admin_token: adminToken,
  })
}
export function saveApprovedSettings(adminToken: string, settings: AlgorithmSettings): Promise<{ settings: AlgorithmSettings }> {
  return window.desktop.backend.request('POST', '/api/users/settings', {
    admin_token: adminToken,
    settings,
  })
}

export interface Operation {
  id: number
  at: string
  action: string
  status: number
  role: 'developer' | 'operator' | 'supervisor'
}
export function loginSupervisor(password: string): Promise<{access_token: string}> {
  return window.desktop.backend.request('POST', '/api/users/supervisor/login', { password })
}
export function saveSupervisorPassword(admin_token: string, password: string): Promise<void> {
  return window.desktop.backend.request('POST', '/api/users/supervisor/password', { admin_token, password })
}
export function loadOperations(admin_token: string, before?: number): Promise<{ rows: Operation[]; more: boolean }> {
  return window.desktop.backend.request('POST', '/api/users/operations', { admin_token, before, limit: 50 })
}
