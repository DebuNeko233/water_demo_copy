import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'

const build = readFileSync(new URL('../build.mjs', import.meta.url), 'utf8')

test('build prepares Python in the final resource directory without a Windows directory rename', () => {
  assert.match(build, /const finalBackend = path\.join\(buildRoot, 'backend'\)/)
  assert.match(build, /const runtime = path\.join\(finalBackend, 'runtime'\)/)
  assert.match(build, /path\.join\(finalBackend, 'requirements\.txt'\)/)
  assert.match(build, /runtimeManifest\(finalBackend, python, dll, pythonVersion\)/)
  assert.doesNotMatch(build, /backend-staging|fs\.renameSync\(/)
})

test('clean with bounded retry and validate before Electron packaging', () => {
  const cleanup = build.indexOf('fs.rmSync(finalBackend, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 })')
  const prepare = build.indexOf('const { python, source } = preparePythonRuntime()')
  const compile = build.indexOf('compileBackend(python, site)', prepare)
  const verified = build.indexOf("ensureRuntimeDll(source, runtime, 'final backend')")
  const manifest = build.indexOf('await stageManifest(finalBackend, manifest)')
  const recheck = build.lastIndexOf('await stageManifest(finalBackend, manifest)')
  const validation = build.indexOf("run(process.execPath, ['scripts/verify-runtime.mjs', finalBackend])")
  const packageStep = build.indexOf("run(packageManager, [...prefix, 'electron-builder'")
  const lock = build.indexOf('await acquireBuildLock(root)')
  const copied = build.indexOf('await checkManifest(releaseBackend, manifest)')
  assert.ok(lock >= 0 && lock < build.indexOf('fs.rmSync(output, cleanup)') && lock < cleanup)
  assert.ok(cleanup < prepare && prepare < compile && compile < verified && verified < manifest)
  assert.ok(manifest < validation && validation < recheck && recheck < packageStep && packageStep < copied)
  assert.match(build, /path\.join\(root, 'dist', 'win-unpacked', 'resources', 'backend'\)/)
})

test('offline managed Python lookup explicitly excludes active virtual environments', () => {
  assert.match(build, /\['python', 'find', '--system', '--managed-python', '--no-project', '--no-python-downloads', pythonVersion\]/)
  assert.match(build, /env: basePythonEnvironment\(\)/)
})
