import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { REGION_COLORS, REGION_FILL_OPACITY } from '../src/renderer/src/utils/waveform-colors.mjs'
import { displayRectangles, projectedRectangles, dragBox, activeLayout, reprojectCalibration, defaultLayout, rectangles, validateLayout, dragLayout, withBaseline } from '../src/renderer/src/utils/waveform-layout.mjs'

test('six linked rectangles share edges and mirror',()=>{
  const l=defaultLayout(1920,1080)
  const r=rectangles(l)
  assert.equal(r[0].x+r[0].width,r[2].x)
  assert.equal(r[3].x+r[3].width,r[1].x)
  assert.equal(r[2].y,l.split_y)
  assert.equal(r[3].y,l.split_y)
  assert.equal(r[4].y,l.top_y)
  assert.equal(r[5].y,l.top_y)
  assert.equal(r[4].y+r[4].height,l.split_y)
  assert.equal(r[5].y+r[5].height,l.split_y)
  for(const [a,b] of [[0,1],[2,3],[4,5]]){
    assert.equal(r[a].x+r[b].x+r[b].width,2*l.center_x)
    assert.equal(r[a].width,r[b].width)
    assert.equal(r[a].height,r[b].height)
  }
})
test('drag handles clamp and mirror without overlap',()=>{
  const start=defaultLayout(640,480)
  for(const h of ['move','center','outer-left','outer-right','inner-left','inner-right','top-left','top-right','top','split','bottom']){
    for(const delta of [-10000,-30,0,30,10000]){
      const n=dragLayout(start,h,delta,delta)
      assert.ok(validateLayout(n))
      assert.equal(rectangles(n).length,6)
    }
  }
  const n=dragLayout(start,'inner-left',-20,0)
  assert.equal(n.inner_half_width,start.inner_half_width+20)
  assert.equal(rectangles(n)[0].width,rectangles(start)[0].width-20)
  assert.equal(rectangles(n)[2].width,rectangles(start)[2].width+20)
  assert.deepEqual(rectangles(n).slice(4),rectangles(start).slice(4))
})


test('six score colors remain distinct, calibration renders only two translucent boxes',()=>{
  assert.equal(REGION_COLORS.length,6)
  assert.equal(new Set(REGION_COLORS).size,6)
  assert.ok(REGION_FILL_OPACITY > 0 && REGION_FILL_OPACITY <= .25)
  const overlay=readFileSync(new URL('../src/renderer/src/components/WaveformCalibrationOverlay.vue',import.meta.url),'utf8')
  const monitor=readFileSync(new URL('../src/renderer/src/WaveformMonitor.vue',import.meta.url),'utf8')
  assert.match(overlay, /displayRectangles\(props.modelValue\)/)
  assert.match(overlay, /:fill-opacity="REGION_FILL_OPACITY"/)
  assert.match(monitor, /import \{ REGION_COLORS as colors \}/)
})

test('R7 moves and resizes independently without changing the original six regions',()=>{
  const l=withBaseline(defaultLayout(640,480))
  for(const h of ['baseline-move','baseline-left','baseline-right','baseline-top','baseline-bottom']){
    for(const d of [-10000,-20,20,10000]){
      const n=dragLayout(l,h,d,d)
      assert.ok(validateLayout(n))
      assert.deepEqual(rectangles(n),rectangles(l))
    }
  }
  const moved=dragLayout(l,'move',10,-10)
  assert.deepEqual(moved.baseline,l.baseline)
  assert.notDeepEqual(rectangles(moved),rectangles(l))
})

test('suggested R7 starts below the six-region bottom when space permits',()=>{
  const l=withBaseline(defaultLayout(640,480))
  assert.ok(l.baseline.y>l.bottom_y)
  assert.equal('reference_y' in l.baseline,false)
})

test('default layout follows the screenshot and matches the calibrated preset',()=>{
  const preset=JSON.parse(readFileSync(new URL('../backend/src/zhuru_wave_backend/resources/rising_merge_defaults.json',import.meta.url),'utf8'))
  const l=defaultLayout(640,480)
  assert.deepEqual(l,preset.layout)
  assert.equal(l.split_y-l.top_y,21)
  assert.ok(l.baseline.y-l.bottom_y>=8)
})

test('preview and detection share active geometry without moving the baseline guard',()=>{
  const saved=Object.freeze(withBaseline(defaultLayout(640,480)))
  const rows=[108,135,356]
  const shifted=activeLayout(saved,{active_rows:rows,active_center_x:340})
  assert.equal(shifted.center_x,340)
  assert.deepEqual([shifted.top_y,shifted.split_y,shifted.bottom_y],rows)
  assert.equal(shifted.baseline,saved.baseline)
  assert.equal(shifted.inner_half_width,saved.inner_half_width)
  assert.equal(activeLayout(saved,{active_rows:null}),saved)
  assert.equal(activeLayout(saved,{active_rows:rows,active_center_x:1}),saved)
  assert.equal(activeLayout(saved,{active_rows:[170,160,280]}),saved)
  assert.equal(activeLayout(null,{active_rows:rows}),null)
})

test('raw point tracking replaces all seven rectangles without mutating the saved layout',()=>{
  const saved=Object.freeze(defaultLayout(640,480))
  const live={...saved,center_x:330,outer_half_width:230,inner_half_width:170,top_half_width:130,
    top_y:60,split_y:88,bottom_y:300,baseline:{x:100,y:330,width:460,height:19}}
  const current=activeLayout(saved,{active_layout:live})
  assert.deepEqual(rectangles(current),rectangles(live))
  assert.equal(current.baseline.y,330)
  assert.equal(activeLayout(null,{active_layout:live}),live)
  assert.equal(activeLayout(null,{active_layout:{...live,split_y:10}}),null)
  assert.equal(saved.baseline.y,388)
  assert.equal(activeLayout(saved,{active_layout:{...live,width:800}}),saved)
  assert.equal(activeLayout(saved,{active_layout:{...live,baseline:{...live.baseline,y:470}}}),saved)
})

test('top strip and all four side boxes share a moving boundary, even with legacy packets',()=>{
  const saved=Object.freeze(defaultLayout(640,480))
  const fixed=rectangles(saved)
  for(const dy of [-saved.top_y,-60,111,saved.bottom_y-8-saved.split_y]){
    const live={...saved,top_y:saved.top_y+dy,split_y:saved.split_y+dy}
    for(const geometry of [{active_layout:live},{active_layout:{...live,side_top_y:saved.split_y}},
      {active_rows:[live.top_y,live.split_y,live.bottom_y]}]){
      const current=activeLayout(saved,geometry)
      const boxes=rectangles(current)
      assert.deepEqual(boxes,fixed.map(box=>({...box,y:box.y+dy,height:box.id<=4?box.height-dy:box.height})))
      for(const side of boxes.slice(0,4)){
        assert.equal(side.y,boxes[4].y+boxes[4].height)
        assert.equal(side.y,boxes[5].y+boxes[5].height)
        assert.equal(side.y+side.height,saved.bottom_y)
      }
      assert.deepEqual(current.baseline,saved.baseline)
    }
  }
})

test('expanding calibration bounds keeps all seven regions on their voltage coordinates',()=>{
  const before=defaultLayout(640,480)
  const {layout,anchor}=reprojectCalibration(before,[-3,3,0,2],[-6,6,0,4],[80,400])
  assert.ok(validateLayout(layout))
  assert.deepEqual(anchor,[268,428])
  assert.equal(layout.center_x,320)
  assert.equal(layout.outer_half_width,131)
  assert.equal(layout.baseline.y,422)
  assert.equal(layout.split_y,282)
  const r=rectangles(layout)
  for(const side of r.slice(0,4))assert.equal(side.y,r[4].y+r[4].height)
  assert.deepEqual(before,defaultLayout(640,480))
  const wide=reprojectCalibration(before,[-3,3,-.2,2.2],[-3,300,-.2,300],[80,400])
  assert.ok(validateLayout(wide.layout))
  assert.equal(wide.anchor,null)
})

test('two visible boxes hide legacy partitions without constraining resize',()=>{
  const l=defaultLayout(640,480)
  const [main,base]=displayRectangles(l)
  assert.deepEqual(main,{id:1,x:l.center_x-l.outer_half_width,y:l.top_y,width:l.outer_half_width*2,height:l.bottom_y-l.top_y})
  assert.deepEqual(base,{id:2,...l.baseline})
  const narrow=dragBox(l,'outer-right',-199,0)
  const short=dragBox(narrow,'top',0,85)
  assert.ok(short.outer_half_width<l.inner_half_width && short.top_y>l.split_y)
  assert.ok(validateLayout(short))
  assert.equal(dragBox(l,'bottom',0,500).bottom_y,base.y)
  assert.equal(dragBox(l,'baseline-move',0,-500).baseline.y,l.bottom_y)
})

test('tracking projects voltages through the display view without moving detector anchors',()=>{
  const layout={...defaultLayout(640,480),projection:[-4,4,-1,9]}
  const saved=structuredClone(layout)
  const display={format:'xy-f32le-link-v1',bounds:[-3,3,-.2,2.2]}
  const tracking={top:5,bottom:1,baseline:.5,baseline_bottom:0}
  for (const view of [[-3,3,-1,6],[-5,5,-2,10]]) {
    const original=projectedRectangles(layout,display,view)
    const [body,guard]=projectedRectangles(layout,{...display,tracking},view)
    const y=v=>480*(.95-.9*(v-view[2])/(view[3]-view[2]))
    assert.deepEqual([body.y,guard.y],[y(5),y(.5)])
    assert.deepEqual([body.height,guard.height],[y(1)-y(5),Math.max(y(0)-y(.5),480*.04)])
    const narrow={...tracking,baseline_bottom:.49}
    const lower=projectedRectangles(layout,{...display,tracking:narrow},view)[1]
    assert.equal(lower.y,guard.y)
    assert.equal(lower.height,480*.04)
    for (const [idx,r] of [body,guard].entries()) {
      assert.equal(r.x,original[idx].x)
      assert.equal(r.width,original[idx].width)
    }
    const invalid={...tracking,baseline:1.1}
    assert.deepEqual(projectedRectangles(layout,{...display,tracking:invalid},view),original)
  }
  assert.deepEqual(layout,saved)
  assert.deepEqual(projectedRectangles(layout,display),displayRectangles(layout))
})

test('两种模式共用投影，顶部跟踪不拆开七区分界，不改变标定',()=>{
  const layout=defaultLayout(640,480)
  const display={format:'xy-f32le-link-v1',bounds:[-3,3,-.2,2.2],
    tracking:{top:1.92,bottom:.31,baseline:.18,baseline_bottom:.04}}
  const view=[-4,3,-1,3]
  const [body,base]=projectedRectangles(layout,display,view)
  const zones=projectedRectangles(layout,display,view,true)
  assert.deepEqual(zones.map(r=>r.id),[1,2,3,4,5,6,7])
  assert.deepEqual(zones[6],{...base,id:7})
  assert.equal(zones[4].y,body.y)
  assert.equal(zones[0].x,body.x)
  for(const r of zones.slice(0,4)){
    assert.equal(r.y,zones[4].y+zones[4].height)
    assert.ok(Math.abs(r.y+r.height-body.y-body.height)<1e-6)
  }
  assert.deepEqual(layout,defaultLayout(640,480))
  const smaller=dragBox(layout,'outer-right',-60,0)
  assert.equal(smaller.inner_half_width,Math.round(layout.inner_half_width*smaller.outer_half_width/layout.outer_half_width))
  const taller=dragBox(layout,'top',0,-48)
  assert.equal(taller.split_y-taller.top_y,Math.round((layout.split_y-layout.top_y)*(taller.bottom_y-taller.top_y)/(layout.bottom_y-layout.top_y)))
})

test('详细顶框以平台中线向上下等距扩展，顶部与侧边共用分界，简易框不受影响',()=>{
  const layout=defaultLayout(640,480)
  const tracking={top:6,bottom:1,baseline:.5,baseline_bottom:0,crown_center:4.5,crown_half:.6}
  const display={format:'xy-f32le-link-v1',bounds:[-3,3,-1,7],tracking}
  for(const view of [[-3,3,-1,7],[-5,5,-2,10]]){
    const py=v=>480*(.95-.9*(v-view[2])/(view[3]-view[2]))
    const [body,base]=projectedRectangles(layout,display,view)
    const items=projectedRectangles(layout,display,view,true)
    assert.equal(body.y,py(6))
    assert.deepEqual(items[6],{...base,id:7})
    for(const top of items.slice(4,6)){
      assert.ok(Math.abs(top.y+top.height/2-py(4.5))<1e-8)
      assert.equal(top.y,py(5.1))
      for(const side of items.slice(0,4)){
        assert.equal(side.y,top.y+top.height)
        assert.ok(Math.abs(side.y+side.height-py(1))<1e-8)
      }
    }
    for(const half of [-1,NaN,5]){
      const fallback=projectedRectangles(layout,{...display,tracking:{...tracking,crown_half:half}},view,true)
      assert.equal(fallback[4].y,body.y)
      assert.ok(fallback.every(box=>box.height>0))
    }
  }
})

test('肩部伸出时两顶框等宽扩展，视野平移缩放后仍对齐基线中心',()=>{
  const layout={...defaultLayout(640,480),top_half_width:80,projection:[-3,3,-1,7]}
  const tracking={top:6,bottom:1,baseline:.5,baseline_bottom:0,crown_center:4.5,crown_half:.7}
  const original={format:'xy-f32le-link-v1',bounds:[-2,2,0,6],tracking}
  for(const view of [[-3,3,-1,7],[-5,3,-2,10]]){
    const prev=projectedRectangles(layout,original,view,true)
    for(const [left,right] of [[-1.9,1.2],[-1,1.85]]){
      const frame={...original,tracking:{...tracking,crown_left:left,crown_right:right}}
      const boxes=projectedRectangles(layout,frame,view,true)
      const [, , , ,a,b]=boxes
      const x=v=>640*(.0375+.925*(v-view[0])/(view[1]-view[0]))
      assert.ok(a.x<=x(left)+1e-6 && b.x+b.width>=x(right)-1e-6)
      assert.ok(Math.abs(a.x+a.width-x(0))<1e-6 && Math.abs(b.x-x(0))<1e-6)
      assert.equal(a.width,b.width)
      assert.deepEqual(boxes.slice(0,4),prev.slice(0,4))
      assert.deepEqual(boxes[6],prev[6])
      assert.deepEqual(projectedRectangles(layout,frame,view),projectedRectangles(layout,original,view))
    }
  }
})
