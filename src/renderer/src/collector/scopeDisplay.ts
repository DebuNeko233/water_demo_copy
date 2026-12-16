/** Bounded oscilloscope preview history. Gaps in NORMAL trigger windows stay gaps. */
export type Envelope = [number, number]
export interface TimeSlice {
  start: number
  frames: number
  rate: number
  channels: number[]
  data: Envelope[][]
  raw?: Float32Array
}
export const TIME_DIV_SECONDS = [
  0, 1e-6, 2e-6, 5e-6, 1e-5, 2e-5, 5e-5,
  1e-4, 2e-4, 5e-4, 1e-3, 2e-3, 5e-3,
  1e-2, 2e-2, 5e-2, .1, .2, .5, 1, 2
] as const
export const VOLTS_DIV = [
  0, .001, .002, .005, .01, .02, .05, .1, .2, .5, 1, 2, 5, 10
] as const

export interface ScopeDisplaySettings {
  secondsPerDiv: number // 0 = fit latest available capture window
  horizontalShiftDiv: number // 0 = latest; positive = looking backwards
  voltsPerDiv: number[] // 0 = auto, indexed by physical CH
  centerVolts: number[]
  showGrid: boolean
  held: boolean
  adjustChannel: number
}
export const defaultScopeDisplay = (): ScopeDisplaySettings => ({
  secondsPerDiv: 0,
  horizontalShiftDiv: 0,
  voltsPerDiv: [0, 0, 0, 0],
  centerVolts: [0, 0, 0, 0],
  showGrid: true,
  held: false,
  adjustChannel: 0
})

/** Copy only validated envelope packets; never construct interpolated samples. */
export class ScopeHistory {
  private slices_: TimeSlice[] = []
  readonly maxPackets: number
  constructor(maxPackets = 180) {
    this.maxPackets = maxPackets
    if (!Number.isInteger(maxPackets) || maxPackets < 1 || maxPackets > 2000)
      throw new RangeError('Invalid scope history capacity')
  }
  clear() { this.slices_.length = 0 }
  get slices(): readonly TimeSlice[] { return this.slices_ }
  get latest(): TimeSlice | undefined { return this.slices_[this.slices_.length - 1] }
  ingest(event: {
    start_index?: number, frames?: number, rate?: number, data?: Envelope[][]
  }, channels: number[]): boolean {
    const start = event.start_index, frames = event.frames, rate = event.rate
    if (!Number.isSafeInteger(start) || start! < 0 ||
        !Number.isSafeInteger(frames) || frames! <= 0 ||
        !Number.isFinite(rate) || rate! <= 0 || channels.length < 1 ||
        !Array.isArray(event.data) || event.data.length !== channels.length) return false
    const data: Envelope[][] = []
    for (const row of event.data) {
      if (!Array.isArray(row) || !row.length || row.length > 4096 || row.length > frames!) return false
      const line: Envelope[] = []
      for (const bin of row) {
        if (!Array.isArray(bin) || bin.length !== 2 ||
            !Number.isFinite(bin[0]) || !Number.isFinite(bin[1]) || bin[0] > bin[1])
          return false
        line.push([bin[0], bin[1]])
      }
      data.push(line)
    }
    return this.append({start:start!, frames:frames!, rate:rate!, channels:[...channels], data})
  }
  // 来自监控的采样块是新解码的、只读的交错电压数组，缩放时可以直接重新投影。
  ingestRaw(start:number, rate:number, channels:number[], raw:Float32Array) {
    const frames=raw.length/channels.length
    if (!Number.isSafeInteger(start)||start<0||!Number.isFinite(rate)||rate<=0||
        !Number.isInteger(frames)||frames<1||frames>4096||!raw.every(Number.isFinite))return false
    return this.append({start,rate,frames,channels:[...channels],raw,data:[]})
  }
  private append(slice:TimeSlice){
    const {start, rate, channels}=slice
    const old = this.latest
    if (old && (Boolean(old.raw)!==Boolean(slice.raw)||old.rate !== rate ||
        old.channels.join(',') !== channels.join(',') ||
        start < old.start + old.frames)) this.clear()
    this.slices_.push(slice)
    if (this.slices_.length > this.maxPackets) this.slices_.shift()
    return true
  }
  get hasGaps() {
    return this.slices_.some((s, i) => i > 0 &&
      s.start > this.slices_[i - 1].start + this.slices_[i - 1].frames)
  }
}

export interface ScopeWindow {
  left: number, right: number, rate: number, secondsPerDiv: number
}
export function scopeWindow(latest: TimeSlice | undefined, secondsPerDiv: number,
                            horizontalShiftDiv: number): ScopeWindow | null {
  if (!latest) return null
  const div = secondsPerDiv > 0 ? secondsPerDiv : latest.frames / latest.rate / 10
  const shift = Math.max(0, horizontalShiftDiv)
  const span = secondsPerDiv > 0 ? 10 * div * latest.rate : latest.frames
  const right = latest.start + latest.frames - shift * span / 10
  return { left: right - span, right, rate: latest.rate, secondsPerDiv: div }
}
export function autoVoltsPerDiv(peakVolts: number): number {
  // 每轨上下各四格，峰值距边缘至少半格。量程只向上取档，不能四舍五入裁掉峰值。
  const peak = Math.abs(peakVolts)
  for (const step of VOLTS_DIV) {
    if (step > 0 && step * 3.5 >= peak) return step
  }
  // 直流偏移或大信号超出手动档时，仍按 1、2、5 扩展显示范围。
  const required = peak / 3.5
  const base = 10 ** Math.floor(Math.log10(required))
  return base * (required <= base ? 1 : required <= 2 * base ? 2 : required <= 5 * base ? 5 : 10)
}

export function divisionLabel(volts: number, unit: '自动' | 'mV' | 'V' | 'a.u.' = '自动'): string {
  const display = unit === '自动' ? (volts < 1 ? 'mV' : 'V') : unit
  const number = display === 'mV' ? volts * 1000 : volts
  return Number(number.toPrecision(6)) + ' ' + display + '/格'
}
export function scopeY(volts: number, centerVolts: number, voltsPerDiv: number,
                       laneCenter: number, pixelsPerDiv: number): number {
  return laneCenter - (volts - centerVolts) / voltsPerDiv * pixelsPerDiv
}

// 每个实际像素列保留首点、两个极值和末点，按采样先后输出。每个块独立起笔。
export function projectSamples(slices:readonly TimeSlice[], channel:number, view:ScopeWindow, columns:number, center=0) {
  const paths:number[][]=[]
  let peak=0, covered=0
  const scale=columns/(view.right-view.left)
  for(const slice of slices){
    const {start,frames,raw,channels}=slice
    const k=channels.indexOf(channel)
    if(!raw || slice.rate!==view.rate || k<0 || start>=view.right || start+frames<=view.left)continue
    const end=Math.min(frames, Math.ceil(view.right-start-.5))
    let j=Math.max(0,Math.ceil(view.left-start-.5))
    const at=(i:number)=>raw[i*channels.length+k]
    const x=(i:number)=>(start-view.left+i+.5)*scale
    const path:number[]=[]
    const emit=(i:number)=>{path.push(x(i),at(i))}
    while(j<end){
      const first=j, col=Math.floor(x(j))
      let min=j,max=j
      while(++j<end && Math.floor(x(j))===col){
        if(at(j)<at(min))min=j
        if(at(j)>at(max))max=j
      }
      peak=Math.max(peak,Math.abs(at(min)-center),Math.abs(at(max)-center))
      covered+=j-first
      emit(first)
      const a=Math.min(min,max),b=Math.max(min,max)
      if(a!==first)emit(a)
      if(b!==a)emit(b)
      if(j-1>b)emit(j-1)
    }
    if(path.length)paths.push(path)
  }
  return {paths,peak,covered}
}

interface Band {
  left: number
  right: number
  low: number
  high: number
}

// 相邻区间重叠时，在共同电平处衔接。否则两侧各取最接近另一侧的端点。
// 仅用于包络显示，压缩后无法推断组内各采样点的精确时刻与顺序。
function edgeLevel(band: Band, neighbor?: Band): number {
  if (!neighbor) return (band.low + band.high) / 2
  if (neighbor.low > band.high) return band.high
  if (neighbor.high < band.low) return band.low
  return (Math.max(band.low, neighbor.low) + Math.min(band.high, neighbor.high)) / 2
}

/** 原生预览只有最小值和最大值。同一个触发块内的电平和边沿共用一条路径。 */
export function projectEnvelope(slices: readonly TimeSlice[], channel: number,
                                view: ScopeWindow, columns: number, center = 0) {
  const paths: number[][] = []
  const span = view.right - view.left
  let peak = 0, covered = 0
  if (!(span > 0 && columns > 0)) return { paths, peak, covered }
  const scale = columns / span
  for (const slice of slices) {
    if (slice.raw || slice.rate !== view.rate || slice.start >= view.right ||
        slice.start + slice.frames <= view.left) continue
    const bins = slice.data[slice.channels.indexOf(channel)]
    if (!bins?.length) continue
    const bands: Band[] = []
    let column = -1
    for (let i = 0; i < bins.length; i++) {
      // 与采集端整数分组边界一致。缩放时保留与视口相交的组。
      const start = slice.start + Math.floor(i * slice.frames / bins.length)
      const end = slice.start + Math.floor((i + 1) * slice.frames / bins.length)
      if (end <= view.left || start >= view.right) continue
      const left = Math.max(0, (start - view.left) * scale)
      const right = Math.min(columns, (end - view.left) * scale)
      const [low, high] = bins[i]
      peak = Math.max(peak, Math.abs(low - center), Math.abs(high - center))
      covered++
      const x = Math.floor((left + right) / 2)
      if (x === column) {
        const last = bands[bands.length - 1]
        last.right = right
        last.low = Math.min(last.low, low)
        last.high = Math.max(last.high, high)
      } else {
        bands.push({ left, right, low, high })
        column = x
      }
    }
    const path: number[] = []
    for (let i = 0; i < bands.length; i++) {
      const band = bands[i]
      const entry = edgeLevel(band, bands[i - 1])
      const exit = edgeLevel(band, bands[i + 1])
      // 两组在同一时间边界交接。跨组跳变在边界处画竖线，组内保留完整峰谷。
      path.push(band.left, entry)
      if (band.high > band.low) {
        const mid = (band.left + band.right) / 2
        const rising = entry <= exit
        path.push(mid, entry, mid, rising ? band.low : band.high,
                  mid, rising ? band.high : band.low, mid, exit)
      }
      path.push(band.right, exit)
    }
    if (path.length) paths.push(path)
  }
  return { paths, peak, covered }
}


/** Zoom to the neighbouring display time/div preset (never changes ADC rate). */
export function stepScopeTimeDivision(
  current: number, latest: Pick<TimeSlice, 'frames' | 'rate'> | undefined,
  direction: -1 | 1
): number {
  const choices = TIME_DIV_SECONDS.filter(value => value > 0)
  const automatic = latest && latest.rate > 0 ? latest.frames / latest.rate / 10 : .001
  const target = current > 0 ? current : automatic
  if (!Number.isFinite(target) || target <= 0) return .001
  let closest = 0
  for (let i = 1; i < choices.length; ++i)
    if (Math.abs(Math.log(choices[i] / target)) <
        Math.abs(Math.log(choices[closest] / target))) closest = i
  return choices[Math.max(0, Math.min(choices.length - 1, closest + direction))]
}
