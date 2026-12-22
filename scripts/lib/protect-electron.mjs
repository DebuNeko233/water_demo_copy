/** 打包前离线处理两个进程入口。保留 IPC 字段名和沙箱，不重写波形渲染热路径。 */
import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { Script } from 'node:vm'
import obfuscator from 'javascript-obfuscator'

export function protectEntrypoints(root) {
  const hashes = new Map()
  for (const name of ['out/main/index.cjs', 'out/preload/index.cjs']) {
    const file = path.join(root, name)
    const source = fs.readFileSync(file, 'utf8')
    if (source.includes('ELECTRON_RENDERER_URL')) throw new Error('Development URL override in release')
    const protectedCode = obfuscator.obfuscate(source, {
      target: 'node', compact: true, seed: 20261222,
      renameGlobals: false, renameProperties: false, sourceMap: false,
      controlFlowFlattening: false, deadCodeInjection: false, debugProtection: false,
      stringArray: true, stringArrayThreshold: 1, stringArrayEncoding: ['base64'],
    }).getObfuscatedCode()
    if (!protectedCode || protectedCode === source) throw new Error('Unchanged Electron entry: ' + name)
    new Script(protectedCode, { filename: name })
    fs.writeFileSync(file, protectedCode)
    hashes.set(name, createHash('sha256').update(protectedCode).digest('hex'))
  }
  return hashes
}
