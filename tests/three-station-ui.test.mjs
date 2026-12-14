import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const read = file => fs.readFileSync(path.join(root, file), 'utf8')
const app = read('src/renderer/src/App.vue')
const service = read('src/renderer/src/services/station-profile.ts')
const stream = read('src/renderer/src/services/python-video.ts')
const consumer = read('src/renderer/src/composables/usePythonVideoStream.ts')
const backend = read('backend/src/sample_backend/services/video_stream.py')

test('one configurable P1/P2/P3 interface with independent enable switches', () => {
  assert.match(app, /v-for="stage in STAGES"/)
  assert.match(app, /selectStation\(stage\)/)
  assert.match(app, /toggleStationEnabled\(stage\)/)
  assert.match(app, /class="station-enabled-switch"/)
  assert.match(app, /:checked="stationProfile\?\.stages\[stage\]\.enabled/)
  assert.match(app, /saveStationCalibration\(/)
  assert.match(app, /setStationEnabled\(/)
  assert.match(app, /captureStationReference\(/)
  assert.match(app, /removeStationReference\(/)
  assert.match(app, /@click="saveCurrentRoi"/)
  assert.match(app, /v-if="enabledStageCount > 1"/)
  assert.match(app, /selectedStageConfig\?\.references\.length \?\? 0\) >= 12/)
  assert.ok(!app.includes('chooseStationMode('))
  assert.ok(!app.includes('单工位</button>'))
  assert.ok(!app.includes('三工位自动</button>'))
  assert.ok(!app.includes('saveSingleCalibration'))
  assert.match(service, /enabled_stages: StageKey\[\]/)
  assert.match(service, /'\/api\/stations\/enabled'/)
  assert.match(backend, /enabled_stages/)
})

test('Python resolves the detected stage before canonical detector and exports reason', () => {
  assert.match(stream, /stage_mode: stageMode/)
  assert.match(consumer, /openPythonVideo\(filePath, calibration, Math\.max\(0, timeS\),/)
  assert.match(consumer, /'stage', 'position_confidence', 'position_reason'/)
  assert.match(backend, /self\._recognizer\.classify\(frame\)/)
  assert.match(backend, /return candidate, confidence, scores, 'POSITION_UNSTABLE'/)
  assert.match(backend, /'status': 'PAUSED', 'reason': reason/)
  assert.match(backend, /data = self\._detector\.process\(frame\)/)
  assert.doesNotMatch(read('backend/src/sample_backend/services/water_detection.py'), /ReferencePositionRecognizer/)
})

test('reference frame payload uses source path and Python seek rather than renderer JPEG', () => {
  assert.match(service, /'POST', '\/api\/stations\/reference'/)
  assert.match(service, /file_path: filePath, time_s: timeS/)
  assert.match(service, /minimum_references: number/)
  assert.match(read('backend/src/sample_backend/services/station_position.py'), /cv2\.imencode\('\.png', frame\)/)
})

test('calibration modal close button has an easy-to-hit target', () => {
  const style = read('src/renderer/src/styles/zebovision.css')
  const rule = style.match(/\.modal-close\{([^}]*)\}/)?.[1]
  assert.ok(rule, 'close button must have its own style')
  assert.match(rule, /(?:^|;)width:48px(?:;|$)/)
  assert.match(rule, /(?:^|;)height:48px(?:;|$)/)
  assert.match(rule, /(?:^|;)flex:0 0 48px(?:;|$)/)
  assert.match(style, /\.modal-close:hover\{[^}]*background:/)
  assert.match(app, /class="modal-close"[^>]*@click="closeCalibration"/)
})

test('P3 has independent nozzle A/B reference selectors for a shared ROI', () => {
  assert.ok(app.includes("selectedP3Nozzle = ref"))
  assert.ok(app.includes('喷头 A'))
  assert.ok(app.includes('喷头 B'))
  assert.ok(app.includes('selectedStation.value, file, calibrationTime.value, group, adminToken.value'))
  assert.ok(service.includes('group?: ReferenceGroup'))
  assert.ok(service.includes('time_s: timeS, group'))
  const backendStation = read('backend/src/sample_backend/services/station_position.py')
  assert.ok(backendStation.includes('MIN_REFS = 3'))
  assert.ok(backendStation.includes('scores[stage] = max(group_scores)'))
})

test('device ZIP import/export uses native dialogs and administrator privileges', () => {
  const main = read('src/main/index.ts')
  const preload = read('src/preload/index.ts')
  const bridge = read('src/shared/bridge.ts')
  const archiveApi = read('backend/src/sample_backend/api/stations.py')
  assert.ok(app.includes('v-if="currentRole === \'admin\'" class="station-archive-actions"'))
  assert.ok(app.includes('window.confirm('))
  assert.ok(app.includes('exportStationArchive(path, adminToken.value)'))
  assert.ok(app.includes('importStationArchive(path, adminToken.value)'))
  assert.ok(service.includes("'/api/stations/archive/export'"))
  assert.ok(service.includes("'/api/stations/archive/import'"))
  for (const id of ['choose-profile-archive', 'save-profile-archive']) {
    assert.ok(main.includes('system:' + id))
    assert.ok(preload.includes('system:' + id))
  }
  assert.ok(bridge.includes('chooseProfileArchive(token?: string): Promise<string | null>'))
  assert.ok(bridge.includes('saveProfileArchive(token?: string): Promise<string | null>'))
  assert.ok(archiveApi.includes('except AccessDenied as exc:'))
})

test('station threshold is adjustable in the administrator settings modal', () => {
  const settings = read('src/renderer/src/utils/algorithm-settings.mjs')
  const modal = read('src/renderer/src/components/AlgorithmSettingsModal.vue')
  const backend = read('backend/src/sample_backend/services/video_stream.py')
  assert.ok(settings.includes("title: '工位识别'"))
  assert.ok(settings.includes("key: 'station_match_threshold'"))
  assert.ok(modal.includes('visibleAlgorithmGroups = ALGORITHM_GROUPS.filter('))
  assert.ok(backend.includes('recognizer.threshold = approved.station_match_threshold'))
  assert.ok(backend.includes("exclude={'station_match_threshold'}"))
})
