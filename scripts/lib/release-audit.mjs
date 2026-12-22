/** Inspect the packaged artifacts themselves. YAML alone cannot prove which fuses were applied. */
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'
import { extractFile, getRawHeader, uncache } from '@electron/asar'
import { FuseV1Options, FuseVersion, FuseState, getCurrentFuseWire } from '@electron/fuses'
import { NtExecutable, NtExecutableResource } from 'resedit'

const hash = data => createHash('sha256').update(data).digest('hex')
const policy = {
  RunAsNode: false,
  EnableNodeOptionsEnvironmentVariable: false,
  EnableNodeCliInspectArguments: false,
  EnableEmbeddedAsarIntegrityValidation: true,
  OnlyLoadAppFromAsar: true,
}

export function checkFuses(wire) {
  assert.equal(wire.version, FuseVersion.V1, 'Unknown Electron fuse version')
  for (const [name, enabled] of Object.entries(policy)) {
    assert.equal(wire[FuseV1Options[name]], enabled ? FuseState.ENABLE : FuseState.DISABLE, name)
  }
}

const required = ['package.json', 'node_modules/ws/index.js', 'out/main/index.cjs',
  'out/preload/index.cjs', 'out/renderer/index.html']

export function checkArchive(archive, expectedHash, hashes) {
  // 清单键使用 /，asar 查找多级目录时按宿主系统的分隔符拆分。
  const readEntry = file => extractFile(archive, path.normalize(file))
  uncache(archive)
  const { header, headerString } = getRawHeader(archive)
  assert.equal(hash(headerString), expectedHash, 'ASAR header differs from PE integrity resource')
  const files = new Set()
  function visit(directory, prefix) {
    for (const [name, entry] of Object.entries(directory.files)) {
      assert.ok(name && name !== '.' && name !== '..' && !/[\\/:]/.test(name), 'Invalid ASAR path')
      const file = prefix + name
      assert.ok(!entry.unpacked && !entry.link, 'External ASAR entry: ' + file)
      if (entry.files) {
        visit(entry, file + '/')
        continue
      }
      assert.ok(required.includes(file) || file.startsWith('out/renderer/') ||
        file.startsWith('node_modules/ws/'), 'Unexpected ASAR file: ' + file)
      assert.doesNotMatch(file, /\.(?:map|pdb|py[ico]?|vue|tsx?)$/i)
      const data = readEntry(file)
      const info = entry.integrity
      assert.equal(info?.algorithm, 'SHA256', file)
      assert.equal(hash(data), info.hash, 'ASAR file hash mismatch: ' + file)
      assert.ok(Number.isSafeInteger(info.blockSize) && info.blockSize > 0)
      const blocks = []
      for (let offset = 0; offset < data.length; offset += info.blockSize) {
        blocks.push(hash(data.subarray(offset, offset + info.blockSize)))
      }
      if (data.length) assert.deepEqual(blocks, info.blocks, 'ASAR block hash mismatch: ' + file)
      if (/\.(?:[cm]?js|css)$/i.test(file)) {
        assert.ok(!/[#@]\s*sourceMappingURL\s*=/.test(data.toString()), 'Source map: ' + file)
      }
      files.add(file)
    }
  }
  visit(header, '')
  for (const entry of required) assert.ok(files.has(entry), 'Missing ASAR file: ' + entry)
  assert.equal(JSON.parse(readEntry('package.json')).main, './out/main/index.cjs')
  for (const file of ['out/main/index.cjs', 'out/preload/index.cjs']) {
    assert.equal(hash(readEntry(file)), hashes.get(file), 'Unprotected or stale entry: ' + file)
  }
  return files.size
}

export async function auditElectron(folder, hashes) {
  const exe = path.join(folder, 'ZeboVision.exe')
  const archive = path.join(folder, 'resources', 'app.asar')
  checkFuses(await getCurrentFuseWire(exe))
  // 只解析 PE 资源，不改写文件，也不将此检查当作 Authenticode 验签。
  const pe = NtExecutable.from(fs.readFileSync(exe), { ignoreCert: true })
  const records = NtExecutableResource.from(pe).entries.filter(e => e.type === 'INTEGRITY' && e.id === 'ELECTRONASAR')
  assert.equal(records.length, 1, 'Missing or ambiguous Electron ASAR integrity resource')
  const asars = JSON.parse(Buffer.from(records[0].bin).toString('utf8'))
  const entries = asars.filter(item => path.win32.normalize(item.file) === 'resources\\app.asar')
  assert.equal(entries.length, 1, 'Missing or ambiguous app.asar entry')
  assert.equal(entries[0].alg, 'SHA256')
  const files = checkArchive(archive, entries[0].value, hashes)
  console.log('[audit] Verified five Electron fuses, PE integrity and', files, 'ASAR files')
}

export function checkTree(root) {
  for (const file of fs.readdirSync(root, { recursive: true })) {
    const target = path.join(root, file)
    assert.ok(!fs.lstatSync(target).isSymbolicLink(), 'Unexpected link: ' + file)
    const relative = file.split(path.sep).join('/').toLowerCase()
    if (!relative.startsWith('resources/backend/runtime/')) {
      assert.doesNotMatch(relative, /\.(?:py[ico]?|[cm]?js|vue|tsx?)$/)
    }
    assert.doesNotMatch(file, /(?:\.(?:pdb|map|ilk|obj|pfx|p12)|(?:^|[/\\])(?:\.zv-dev-login|\.env(?:\..*)?|\.git|\.venv|default_app\.asar|app\.asar\.unpacked))$/i)
  }
}
