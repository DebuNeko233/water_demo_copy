import path from 'node:path'

type Role = 'input'|'output'

// 仅本次开发者会话经选择器批准的路径可交给采集程序。
export class CollectorAccess {
  private paths = {input:new Set<string>(), output:new Set<string>()}
  generation = 0
  token = ''
  get active(){return this.token !== ''}
  reset(){
    this.token = ''
    this.generation++
    this.paths.input.clear()
    this.paths.output.clear()
  }
  authorize(token:string, defaultFolder:string){
    if(this.token !== token)this.reset()
    this.token = token
    this.paths.output.add(path.resolve(defaultFolder))
  }
  allow(file:string,role:Role,generation:number){
    if(!this.active || generation!==this.generation)throw new Error('登录状态已变化')
    const resolved = path.resolve(file)
    this.paths[role].add(resolved)
    return resolved
  }
  check(file:string,role:Role){
    const resolved = path.resolve(file)
    if(!this.active || !this.paths[role].has(resolved))throw new Error('请通过文件选择器重新选择文件或目录')
    return resolved
  }
}
