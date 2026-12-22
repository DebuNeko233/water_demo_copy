/** 运行时清单只由构建目录生成。校验器和交付目录只读，不能替缺件的包补文件。 */
import fs from 'node:fs'
import path from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { containedRelative } from './runtime-copy.mjs'

export function runtimeManifest(root, python, dll, version) {
  const relative = file => containedRelative(root, file).split(path.sep).join('/')
  return JSON.stringify({
    python: relative(python),
    python_version: version,
    python_dll: relative(dll),
    backend_package: 'zhuru_wave_backend',
  }, null, 2) + '\n'
}

export async function readManifest(root) {
  const file = path.join(root, 'manifest.json')
  // 直接读取，避免 existsSync 把权限或临时占用问题一律报成文件丢失。
  for (let attempt = 0; ; attempt++) {
    try {
      return fs.readFileSync(file, 'utf8')
    } catch (error) {
      if (attempt >= 3 || !['ENOENT', 'EACCES', 'EPERM', 'EBUSY'].includes(error.code)) throw error
      await delay(100 * (attempt + 1))
    }
  }
}

export async function checkManifest(root, expected) {
  if (await readManifest(root) !== expected) {
    throw new Error('Unexpected runtime manifest: ' + path.join(root, 'manifest.json'))
  }
}

export async function stageManifest(root, expected) {
  const file = path.join(root, 'manifest.json')
  // 独占创建，不覆盖其他进程写入的不同清单。清单丢失时可在复制资源前重新生成。
  try {
    fs.writeFileSync(file, expected, { flag: 'wx', flush: true })
    console.log('[build] Runtime manifest written:', file)
  } catch (error) {
    if (error.code !== 'EEXIST') throw error
  }
  await checkManifest(root, expected)
}
