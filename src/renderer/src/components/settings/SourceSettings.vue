<script setup lang="ts">
import { computed, ref } from 'vue'
import type { VideoSourceSettings, RecordingInfo } from '../../services/video-source'
import type { RawScenario } from '../../services/raw-signal'

const props = defineProps<{
  source: VideoSourceSettings
  scenarios: RawScenario[]
  file: File | null
  info: RecordingInfo | null
  previewError: string
  part?: string
  manual: boolean
  recording: boolean
}>()
const emit = defineEmits<{
  browse: []
  select: [event: Event]
  preview: [part?: string, manual?: boolean]
  reset: []
}>()
const channels = ['X1','Y1','X2','Y2'] as const
const groups = [
  { key:'hantek', title:'实时采集', note:'HT6004BX', icon:'M2 12h5l2-8 5 16 3-8h5' },
  { key:'demo', title:'模拟信号', note:'SCAN / BEAM', icon:'M2 12C5 1 9 1 12 12S19 23 22 12' },
  { key:'csv', title:'导入数据', note:'CSV / ZWRAW', icon:'M5 3h9l5 5v13H5z M14 3v6h5 M12 11v7m-3-3 3 3 3-3' },
  { key:'file', title:'视频源', note:'本地 / 网络 / USB', icon:'M3 6h12v12H3z M15 10l6-4v12l-6-4' },
] as const
const kind = computed(()=>props.source.kind)
const group = computed(()=>['file','rtsp','usb'].includes(kind.value)?'file':kind.value==='live_demo'?'demo':kind.value)
const demo = ref<'demo'|'live_demo'>(kind.value==='live_demo'?'live_demo':'demo')
const video = ref<VideoSourceSettings['kind']>(group.value==='file'?kind.value:'file')
function choose(key:typeof groups[number]['key']) {
  if (group.value==='demo') demo.value=kind.value==='live_demo'?'live_demo':'demo'
  if (group.value==='file') video.value=kind.value
  props.source.kind = key==='demo' ? demo.value : key==='file' ? video.value : key
}
const points = computed(()=>Math.round(props.source.demo_sample_rate*props.source.demo_duration))
const axes = [['scan_channel','SCAN'],['beam_channel','BEAM'],['ttlb_channel','TTLB · 低有效']] as const
const volts = [.002,.005,.01,.02,.05,.1,.2,.5,1,2,5,10]
const rates = [50000,125000,250000,500000,1250000,2500000,5000000,12500000]
</script>

<template>
  <div class="source-options" role="group" aria-label="输入类型">
    <button v-for="item in groups" :key="item.key" :aria-pressed="group===item.key" @click="choose(item.key)">
      <svg viewBox="0 0 24 24" aria-hidden="true"><path :d="item.icon"/></svg>
      <strong>{{item.title}}</strong><small>{{item.note}}</small>
      <svg v-if="group===item.key" class="tick" viewBox="0 0 20 20" aria-hidden="true"><path d="m5 10 3 3 7-7"/></svg>
    </button>
  </div>

  <section v-if="group==='file'">
    <h3>视频连接</h3>
    <div class="form-grid two">
      <label>连接方式<select v-model="source.kind">
        <option value="file">本地视频</option><option value="rtsp">RTSP 网络视频</option><option value="usb">USB 摄像头</option>
      </select></label>
      <label v-if="kind==='rtsp'">RTSP 地址<input v-model.trim="source.rtsp_url" type="password" placeholder="rtsp://…" autocomplete="off" maxlength="2048"/></label>
      <label v-if="kind==='usb'">设备编号<input v-model.number="source.usb_index" type="number" min="0" max="15"/></label>
      <div v-if="kind==='file'" class="wide">
        <label for="video-path">视频文件</label>
        <div class="row"><input id="video-path" :value="source.file_path" readonly placeholder="尚未选择视频"/><button @click="emit('browse')">浏览文件</button></div>
      </div>
    </div>
  </section>
  <section v-else-if="group==='demo'">
    <h3>模拟参数 <small :class="{warn:points>240000}">{{points.toLocaleString()}} / 240,000 点</small></h3>
    <div class="form-grid two">
      <label>运行方式<select v-model="source.kind"><option value="demo">离线模拟</option><option value="live_demo">实时模拟 SCAN/BEAM</option></select></label>
      <label>模拟场景<select v-model="source.demo_case"><option v-for="item in scenarios" :key="item.key" :value="item.key">{{item.label}}</option></select></label>
    </div>
    <div class="form-grid">
      <label>采样率 (Sa/s)<input v-model.number="source.demo_sample_rate" type="number" min="10000" max="40000" step="1000"/></label>
      <label>数据时长 (s)<input v-model.number="source.demo_duration" type="number" min="1" max="12" step="1"/></label>
      <label>随机种子<input v-model.number="source.demo_seed" type="number" min="0" max="2147483647"/></label>
    </div>
    <p>{{kind==='live_demo'?'循环生成模拟数据，可测试实时检测和录制。':'生成固定时长的模拟数据，可重复播放。'}}模拟幅度单位为 a.u.。</p>
  </section>
  <section v-else>
    <template v-if="kind==='hantek'">
      <h3>采集与通道 <small>HT6004BX</small></h3>
      <label>采样档位 (Sa/s)<select v-model.number="source.device_rate">
        <option v-for="rate in rates" :key="rate" :value="rate">{{rate.toLocaleString()}}</option>
      </select></label>
    </template>
    <template v-else>
      <h3>录制文件与通道</h3>
      <label class="file-pick">
        <input aria-label="选择数据文件" type="file" accept=".csv,.zwraw,.json,text/csv" @change="emit('select',$event)"/>
        <strong>选择数据文件</strong><span>{{file?.name || (source.raw_id?'沿用已导入的数据':'支持 CSV、ZWRAW 或 metadata.json')}}</span>
      </label>
      <p v-if="!file">选择 metadata.json 可导入整次录制或单段。修改 SCAN、BEAM 映射需重选文件。</p>
      <label v-if="info?.parts.length">录制分段
        <select :value="part" @change="emit('preview',($event.target as HTMLSelectElement).value)">
          <option value="*">整次录制（{{info.parts.length}} 段）</option>
          <option v-for="name in info.parts" :key="name" :value="name">{{name}}</option>
        </select>
      </label>
      <div v-if="previewError" class="notice warn">{{previewError}}
        <button v-if="recording" @click="emit('preview',part,true)">手动匹配通道</button>
      </div>
      <p v-else-if="info">{{info.rate_hz.toLocaleString()}} Sa/s · {{info.duration_s.toFixed(4)}} s · {{!info.mapping?'请核对通道':manual?'已手动修改通道':'已根据元数据匹配通道'}}</p>
    </template>
    <div class="form-grid">
      <label v-for="[key,title] in axes" :key="key">{{title}}
        <select v-model="source[key]">
          <option v-if="key==='ttlb_channel'" value="">不使用</option>
          <option v-for="(ch,i) in channels" :key="ch" :value="ch"
            :disabled="kind==='csv' && !!info && (!info.channels.includes(ch) || (key==='ttlb_channel'&&info.channels.length===2))">CH{{i+1}} · {{ch}}</option>
        </select>
      </label>
    </div>
    <template v-if="kind==='hantek'">
      <h3>硬件量程 <small>V/div</small></h3>
      <div class="form-grid four">
        <label v-for="(ch,i) in channels" :key="ch">CH{{i+1}}<select v-model.number="source.device_ranges[i]">
          <option v-for="(v,j) in volts" :key="j" :value="j">{{v}}</option>
        </select></label>
      </div>
      <p class="warn">独立触发间连续性未验证，仅供复核，总状态保持 UNKNOWN。</p>
    </template>
    <p v-else>ZWRAW 消隐使用低于 0.2 V 的 TTLB 样点。三列 CSV 保留输入单位。</p>
  </section>
  <details v-if="kind==='csv' && (!file || recording)">
    <summary>ZWRAW 查看区间<small>按样点折算时间</small></summary>
    <div class="form-grid two">
      <label>起始时间 (s)<input v-model.number="source.recording_start_s" type="number" min="0" max="86400" step=".1"/></label>
      <label>查看时长 (s，0 为剩余全部)<input v-model.number="source.recording_duration_s" type="number" min="0" max="86400" step=".1"/></label>
    </div>
    <p>时间从所选录制或分段的起点算起，超出文件末尾时取剩余部分。</p>
  </details>
  <details v-if="group!=='file'">
    <summary>波形显示范围<small>SCAN {{source.scan_min}} ~ {{source.scan_max}}　BEAM {{source.beam_min}} ~ {{source.beam_max}}</small></summary>
    <div class="form-grid two">
      <label>SCAN 下限<input v-model.number="source.scan_min" type="number" step=".1"/></label>
      <label>SCAN 上限<input v-model.number="source.scan_max" type="number" step=".1"/></label>
      <label>BEAM 下限<input v-model.number="source.beam_min" type="number" step=".1"/></label>
      <label>BEAM 上限<input v-model.number="source.beam_max" type="number" step=".1"/></label>
      <label v-if="kind!=='hantek'">形态统计窗口 (s)<input v-model.number="source.raw_window_s" type="number" min=".02" max="2" step=".02"/></label>
      <button v-if="kind==='csv'" @click="emit('reset')">恢复默认量程</button>
    </div>
    <p>横轴 SCAN，纵轴 BEAM。超出范围的点不显示。修改后请核对七区并重建正常参考。</p>
  </details>
</template>
