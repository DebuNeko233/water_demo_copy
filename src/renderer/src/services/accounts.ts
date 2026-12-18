export const roles={operator:'晶圆生产员',supervisor:'设备',developer:'开发者'}
export const historyRoles={anonymous:'未登录',...roles}
export type Role=keyof typeof roles
export interface Account {id:string;username:string;role:Role;protected:boolean}
export interface Session {admin_token:string;username:string;role:Role}

export function signIn(username:string,password:string,setup=false):Promise<Session>{
  return setup?window.desktop.backend.request('POST','/api/users/setup',{password})
    :window.desktop.backend.request('POST','/api/users/login',{username,password})
}
export function listAccounts(admin_token:string):Promise<Account[]>{
  return window.desktop.backend.request('POST','/api/users/accounts',{admin_token})
}
export function createAccount(admin_token:string,username:string,password:string,role:Role):Promise<void>{
  return window.desktop.backend.request('POST','/api/users/accounts/create',{admin_token,username,password,role})
}
export function changePassword(admin_token:string,password:string):Promise<void>{
  return window.desktop.backend.request('POST','/api/users/password',{admin_token,password})
}
export function deleteAccount(admin_token:string,{id,username}:Account):Promise<void>{
  return window.desktop.backend.request('POST','/api/users/accounts/delete',{admin_token,username,id})
}
