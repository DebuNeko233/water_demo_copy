import assert from 'node:assert/strict'
import test from 'node:test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { describeVideoOpenError } from '../src/renderer/src/utils/video-open-error.mjs'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const read = relative => fs.readFileSync(path.join(root, relative), 'utf8')

test('resolution mismatch tells operator the actual and annotated sizes', () => {
  const issue = {
    detail: {
      code: 'CALIBRATION_RESOLUTION_MISMATCH',
      video_width: 1920, video_height: 1080,
      calibration_width: 640, calibration_height: 480,
    },
  }
  const response = describeVideoOpenError(
    new Error('Python API 422: ' + JSON.stringify(issue)))
  assert.equal(response.kind, 'mismatch')
  assert.match(response.message, /1920×1080/)
  assert.match(response.message, /640×480/)
  assert.match(response.message, /重新标注/)
})

test('unrecognized failures do not expose raw backend stack traces or RTSP credentials', () => {
  const response = describeVideoOpenError(
    new Error('Python API 422: ' + JSON.stringify({
      detail: 'Invalid rtsp://admin:secret@camera.example/stream',
    })))
  assert.equal(response.kind, 'other')
  assert.doesNotMatch(response.message, /secret|camera.example|rtsp:/)
  assert.deepEqual(describeVideoOpenError(new Error('raw stacktrace private path')).kind, 'other')
})

test('waveform calibration reports incompatible coordinates', () => {
  assert.match(read('src/renderer/src/composables/useWaveformVideoStream.ts'), /describeVideoOpenError\(reason\)/)
  assert.match(read('backend/src/zhuru_wave_backend/api/waveform.py'), /CALIBRATION_RESOLUTION_MISMATCH/)
})
