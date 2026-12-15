/** Device-local operator/admin switch. Admin tokens exist only in memory. */
export interface UserStatus {
  admin_configured: boolean
}
export function loadUserStatus(): Promise<UserStatus> {
  return window.desktop.backend.request<UserStatus>('GET', '/api/users/status')
}
export function logoutAdministrator(adminToken: string): Promise<{ role: 'anonymous' }> {
  return window.desktop.backend.request('POST', '/api/users/logout', {
    admin_token: adminToken,
  })
}
export interface Operation {
  id: number
  at: string
  action: string
  status: number
  role: 'developer' | 'operator' | 'supervisor' | 'anonymous'
  username: string|null
  account_id:string|null
}
export function loadOperations(admin_token: string, before?: number): Promise<{ rows: Operation[]; more: boolean }> {
  return window.desktop.backend.request('POST', '/api/users/operations', { admin_token, before, limit: 50 })
}
