import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import test from 'node:test'
import { acquireBuildLock } from '../lib/build-lock.mjs'
import { checkManifest, readManifest, runtimeManifest, stageManifest } from '../lib/runtime-manifest.mjs'

function fixture(t) {
  const project = fs.mkdtempSync(path.join(os.tmpdir(), 'wave copy-'))
  t.after(() => fs.rmSync(project, { recursive: true, force: true, maxRetries: 3 }))
  const root = path.join(project, 'build', 'backend')
  const python = path.join(root, 'runtime', 'python.exe')
  const dll = path.join(root, 'runtime', 'DLLs', 'python312.dll')
  fs.mkdirSync(path.dirname(dll), { recursive: true })
  fs.writeFileSync(python, 'python')
  fs.writeFileSync(dll, 'dll')
  const manifest = runtimeManifest(root, python, dll, '3.12')
  return { project, root, manifest, file: path.join(root, 'manifest.json') }
}

test('manifest uses the final interpreter and actual DLL paths, independent of cwd', async t => {
  const { project, root, manifest, file } = fixture(t)
  await stageManifest(root, manifest)
  assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')), {
    python: 'runtime/python.exe', python_version: '3.12',
    python_dll: 'runtime/DLLs/python312.dll', backend_package: 'zhuru_wave_backend',
  })
  assert.throws(() => runtimeManifest(root, path.join(project, 'python.exe'), file, '3.12'), /outside/)
  assert.throws(() => runtimeManifest(root, file, path.join(project, 'python312.dll'), '3.12'), /outside/)
})

test('lost staging manifest can be restored, but delivered files must already match', async t => {
  const { project, root, manifest, file } = fixture(t)
  await stageManifest(root, manifest)
  fs.unlinkSync(file)
  await stageManifest(root, manifest)
  const copy = path.join(project, 'dist', 'resources', 'backend')
  fs.cpSync(root, copy, { recursive: true })
  await checkManifest(copy, manifest)
  const packaged = path.join(copy, 'manifest.json')
  fs.unlinkSync(packaged)
  await assert.rejects(checkManifest(copy, manifest), { code: 'ENOENT', path: packaged })
  assert.equal(fs.existsSync(packaged), false)
})

test('a stale or corrupt manifest is never silently overwritten', async t => {
  const { root, manifest, file } = fixture(t)
  for (const content of ['{', manifest.replace('python.exe', 'other.exe')]) {
    fs.writeFileSync(file, content)
    await assert.rejects(stageManifest(root, manifest), /Unexpected runtime manifest/)
    await assert.rejects(checkManifest(root, manifest), /Unexpected runtime manifest/)
    assert.equal(fs.readFileSync(file, 'utf8'), content)
  }
})

test('a transiently unavailable manifest is read with bounded retries', async t => {
  const { root, manifest, file } = fixture(t)
  const pending = readManifest(root)
  setTimeout(() => fs.writeFileSync(file, manifest), 25)
  assert.equal(await pending, manifest)
})

test('Windows clean cannot erase an active build, then succeeds after release',
  { skip: process.platform !== 'win32' }, async t => {
    const { project, root, manifest, file } = fixture(t)
    await stageManifest(root, manifest)
    fs.mkdirSync(path.join(project, 'scripts/lib'), { recursive: true })
    for (const name of ['clean.mjs', 'lib/build-lock.mjs']) {
      fs.copyFileSync(new URL('../' + name, import.meta.url), path.join(project, 'scripts', name))
    }
    const clean = () => spawnSync(process.execPath, ['scripts/clean.mjs'], {
      cwd: project, encoding: 'utf8', timeout: 10000,
    })
    const release = await acquireBuildLock(project)
    try {
      const result = clean()
      assert.equal(result.status, 1, result.stderr)
      assert.match(result.stderr, /build:plain/)
      assert.equal(fs.readFileSync(file, 'utf8'), manifest)
    } finally {
      release()
    }
    const result = clean()
    assert.equal(result.status, 0, result.stderr)
    assert.equal(fs.existsSync(file), false)
  })
