/** Only delete generated files. Never touch .venv or application data. */
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { acquireBuildLock } from './lib/build-lock.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const release = await acquireBuildLock(root)
try {
  for (const directory of ['out', 'build', 'dist']) {
    fs.rmSync(path.join(root, directory), { recursive: true, force: true })
    console.log('Removed', directory)
  }
} finally {
  release()
}
