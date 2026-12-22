import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { createHash } from 'node:crypto'
import { createPackage, getRawHeader, uncache } from '@electron/asar'
import { FuseState, FuseV1Options, FuseVersion } from '@electron/fuses'
import { checkArchive, checkFuses, checkTree } from '../lib/release-audit.mjs'
import { protectEntrypoints } from '../lib/protect-electron.mjs'

function sandbox(t) {
  const folder = fs.mkdtempSync(path.join(os.tmpdir(), 'zebo-build-'))
  t.after(() => fs.rmSync(folder, { recursive: true, force: true }))
  return folder
}

function write(folder, file, text) {
  const target = path.join(folder, file)
  fs.mkdirSync(path.dirname(target), { recursive: true })
  fs.writeFileSync(target, text)
}

test('each incorrect or absent fuse blocks release', () => {
  const wire = { version: FuseVersion.V1 }
  for (const name of ['RunAsNode', 'EnableNodeOptionsEnvironmentVariable', 'EnableNodeCliInspectArguments']) {
    wire[FuseV1Options[name]] = FuseState.DISABLE
  }
  wire[FuseV1Options.EnableEmbeddedAsarIntegrityValidation] = FuseState.ENABLE
  wire[FuseV1Options.OnlyLoadAppFromAsar] = FuseState.ENABLE
  checkFuses(wire)
  for (const key of Object.keys(wire)) {
    const copy = { ...wire }
    delete copy[key]
    assert.throws(() => checkFuses(copy))
    copy[key] = wire[key] === FuseState.DISABLE ? FuseState.ENABLE : FuseState.DISABLE
    assert.throws(() => checkFuses(copy))
  }
})

async function fixture(t, extra = {}) {
  const root = sandbox(t)
  const source = path.join(root, 'input')
  const archive = path.join(root, 'app.asar')
  const files = {
    'package.json': '{"main":"./out/main/index.cjs"}',
    'node_modules/ws/index.js': 'module.exports = {}',
    'out/main/index.cjs': 'module.exports = { message: "main entry" }',
    'out/preload/index.cjs': 'module.exports = { message: "preload entry" }',
    'out/renderer/index.html': '<title>monitor</title>',
    ...extra,
  }
  for (const [name, content] of Object.entries(files)) write(source, name, content)
  const hashes = protectEntrypoints(source)
  await createPackage(source, archive)
  t.after(() => uncache(archive))
  const header = createHash('sha256').update(getRawHeader(archive).headerString).digest('hex')
  return { archive, header, hashes }
}

test('real ASAR enforces PE binding, protected entry digests and file integrity', async t => {
  const { archive, header, hashes } = await fixture(t)
  assert.equal(checkArchive(archive, header, hashes), 5)
  assert.throws(() => checkArchive(archive, '0'.repeat(64), hashes), /header/)
  assert.throws(() => checkArchive(archive, header, new Map()), /stale/)
  const data = fs.readFileSync(archive)
  data[data.length - 1] ^= 1
  fs.writeFileSync(archive, data)
  assert.throws(() => checkArchive(archive, header, hashes), /hash mismatch/)
})

test('even a matching archive cannot include source, an extra entry or embedded source map', async t => {
  for (const extra of [
    { 'out/renderer/app.js.map': '{}' }, { 'out/main/index.js': 'stale' },
    { 'out/renderer/app.js': '//# sourceMappingURL=data:test' }, { 'out/renderer/x.py': 'pass' },
  ]) {
    const { archive, header, hashes } = await fixture(t, extra)
    assert.throws(() => checkArchive(archive, header, hashes))
  }
})

test('development URL override is rejected before obfuscation', t => {
  const root = sandbox(t)
  write(root, 'out/main/index.cjs', 'console.log(process.env.ELECTRON_RENDERER_URL)')
  assert.throws(() => protectEntrypoints(root), /Development URL/)
})

test('debug symbols, environment files, credentials and unpacked application are forbidden', t => {
  const root = sandbox(t)
  write(root, 'resources/app.asar', 'app')
  checkTree(root)
  for (const entry of ['release.PDB', 'resources/.env', 'resources/.env.local', 'resources/main.py', '.zv-dev-login', 'a.pfx', 'app.asar.unpacked']) {
    write(root, entry, 'x')
    assert.throws(() => checkTree(root))
    fs.unlinkSync(path.join(root, entry))
  }
})
