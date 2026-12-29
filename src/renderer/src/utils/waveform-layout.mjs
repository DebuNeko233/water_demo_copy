// One constrained geometry; all coordinates are integer source-image pixels.
const clamp = (x, min, max) => Math.max(min, Math.min(max, Math.round(x)))

export function validateLayout(l) {
  const { width:w, height:h, center_x:c, top_y:t, split_y:s, bottom_y:b,
    outer_half_width:o, inner_half_width:i, top_half_width:u } = l
  return [w,h,c,t,s,b,o,i,u].every(Number.isInteger) &&
    w >= 1 && h >= 1 && w <= 4096 && h <= 4096 && w*h <= 4194304 &&
    t >= 0 && t <= s-8 && s <= b-8 && b <= h &&
    i >= 8 && i <= o-8 && u >= 8 && u <= o && o <= Math.min(c,w-c) &&
    (!l.baseline || validBaseline(l.baseline,w,h))
}

function validBaseline(r,w,h) {
  return [r.x,r.y,r.width,r.height].every(Number.isInteger) &&
    r.x>=0 && r.y>=0 && r.width>=16 && r.height>=8 &&
    r.x+r.width<=w && r.y+r.height<=h
}

// Initial suggestion only; position the top edge just below the normal green baseline.
export function withBaseline(l) {
  if (l.baseline) return l
  const y=clamp(l.bottom_y+1,0,l.height-8)
  const bottom=clamp(l.bottom_y+Math.max(8,l.height*.07),y+8,l.height)
  return {...l, baseline:{x:l.center_x-l.outer_half_width,y,width:2*l.outer_half_width,
    height:bottom-y}}
}

export function defaultLayout(width, height) {
  const o = Math.floor(width*262/640)
  const l = { width, height, center_x:Math.floor(width/2),
    top_y:Math.floor(height*86/480), split_y:Math.floor(height*107/480),
    bottom_y:Math.floor(height*362/480), outer_half_width:o,
    // 用户截图：顶部窄条、侧框下沿避开基线，R7 单独贴在基线下方。
    inner_half_width:Math.floor(width*186/640), top_half_width:Math.floor(width*168/640),
    baseline:{x:Math.floor(width*62/640),y:Math.floor(height*388/480),
      width:Math.floor(width*512/640),height:Math.max(8,Math.floor(height*21/480))} }
  if (!validateLayout(l)) throw new Error('Unsupported calibration dimensions')
  return l
}

export function rectangles(l) {
  if (!validateLayout(l)) throw new Error('Invalid waveform calibration')
  const {center_x:c,top_y:t,split_y:s,bottom_y:b,outer_half_width:o,inner_half_width:i,top_half_width:u}=l
  return [[c-o,s,c-i,b],[c+i,s,c+o,b],[c-i,s,c,b],[c,s,c+i,b],[c-u,t,c,s],[c,t,c+u,s]]
    .map(([x,y,x1,y1],j)=>({id:j+1,x,y,width:x1-x,height:y1-y}))
}

// 简易模式合并主体，底层区域号和存档仍沿用七区。
export function displayRectangles(l) {
  if (!validateLayout(l)) throw new Error('Invalid waveform calibration')
  const boxes=[{id:1,x:l.center_x-l.outer_half_width,y:l.top_y,
    width:2*l.outer_half_width,height:l.bottom_y-l.top_y}]
  if(l.baseline) boxes.push({...l.baseline,id:2})
  return boxes
}

export function regionRectangles(l) {
  const items=rectangles(l)
  if (l.baseline) items.push({...l.baseline,id:7})
  return items
}

// 显示框只读检测几何。基线中心沿用标定，显示窗的电压直接映射到画布。
export function projectedRectangles(layout, display, view, detailed=false) {
  const boxes=displayRectangles(layout)
  const regions=detailed ? regionRectangles(layout) : boxes
  if (!view || display.format!=='xy-f32le-link-v1') return regions
  const [l,r,b,t]=layout.projection??display.bounds
  const [x0,x1,y0,y1]=view
  const sx=(r-l)/(x1-x0), sy=(t-b)/(y1-y0)
  const tx=layout.width*(.0375*(1-sx)+.925*(l-x0)/(x1-x0))
  const ty=layout.height*(.95*(1-sy)-.9*(b-y0)/(y1-y0))
  const py=v=>layout.height*(.95-.9*(v-y0)/(y1-y0))
  const a=display.tracking
  const follow=a && [a.top,a.bottom,a.baseline,a.baseline_bottom].every(Number.isFinite)
    && a.top>a.bottom && a.bottom>a.baseline && a.baseline>a.baseline_bottom
  const projected=boxes.map(box=>{
    // 固定标定和旧录像仍使用原投影。
    const y=follow?py(box.id===1?a.top:a.baseline):box.y*sy+ty
    let height=follow?py(box.id===1?a.bottom:a.baseline_bottom)-y:box.height*sy
    // 波形骤降、视野尚未收紧时，向下留出框号的高度，基线侧边界不动。
    if (follow && box.id===2) height=Math.max(height,.04*layout.height)
    return {id:box.id,x:box.x*sx+tx,y,width:box.width*sx,height}
  })
  if (!detailed) return projected
  // 详细模式围绕顶部平台中线对称展开，旧录像缺少中线时沿用标定比例。
  const [body,baseline]=projected
  const centered=follow && Number.isFinite(a.crown_center) && Number.isFinite(a.crown_half)
    && a.crown_half>0 && a.crown_center-a.crown_half>a.bottom
  const upper=centered?py(a.crown_center+a.crown_half):body.y
  const split=centered?py(a.crown_center-a.crown_half)
    :body.y+body.height*(layout.split_y-layout.top_y)/(layout.bottom_y-layout.top_y)
  // 取离基线中心较远的肩部，左右等宽向外展开，不改变 1–4 的横向边界。
  const axis=body.x+body.width/2
  const px=v=>layout.width*(.0375+.925*(v-x0)/(x1-x0))
  let radius=layout.top_half_width*sx
  if(centered && Number.isFinite(a.crown_left) && Number.isFinite(a.crown_right)
      && a.crown_left<a.crown_right){
    radius=Math.min(body.width/2,Math.max(radius,axis-px(a.crown_left),px(a.crown_right)-axis))
  }
  return regions.map(box=>{
    if (box.id===7) return {...baseline,id:7}
    if (box.id>=5) return {id:box.id,x:box.id===5?axis-radius:axis,width:radius,y:upper,height:split-upper}
    return {id:box.id,x:box.x*sx+tx,width:box.width*sx,y:split,height:body.y+body.height-split}
  })
}

// 旧分界和内框随外边界收缩，不能用不可见的旧分界限制拖动范围。
export function dragBox(l, handle, dx, dy) {
  const n={...l}
  const edge=l.baseline?.y ?? l.height
  if (handle==='top' || handle==='bottom') {
    if (handle==='top') n.top_y=clamp(l.top_y+dy,0,l.bottom_y-16)
    else n.bottom_y=clamp(l.bottom_y+dy,l.top_y+16,Math.max(l.top_y+16,edge))
    const fraction=(l.split_y-l.top_y)/(l.bottom_y-l.top_y)
    n.split_y=clamp(n.top_y+fraction*(n.bottom_y-n.top_y),n.top_y+8,n.bottom_y-8)
  } else if (handle==='outer-left' || handle==='outer-right') {
    n.outer_half_width=clamp(l.outer_half_width+(handle==='outer-left'?-dx:dx),
      16,Math.min(l.center_x,l.width-l.center_x))
    const factor=n.outer_half_width/l.outer_half_width
    n.inner_half_width=clamp(l.inner_half_width*factor,8,n.outer_half_width-8)
    n.top_half_width=clamp(l.top_half_width*factor,8,n.outer_half_width)
  } else {
    if (handle==='move') dy=Math.min(dy,edge-l.bottom_y)
    if (l.baseline && (handle==='baseline-top' || handle==='baseline-move'))
      dy=Math.max(dy,l.bottom_y-edge)
    return dragLayout(l,handle,dx,dy)
  }
  return n
}

export function dragLayout(l, handle, dx, dy) {
  if (!validateLayout(l)) throw new Error('Invalid waveform calibration')
  const n = {...l}
  if (handle.startsWith('baseline-')) {
    if (!l.baseline) throw new Error('Baseline not configured')
    const r=l.baseline, b={...r}
    const right=r.x+r.width, bottom=r.y+r.height
    switch(handle) {
      case 'baseline-move': {
        const x=clamp(r.x+dx,0,l.width-r.width)
        const y=clamp(r.y+dy,0,l.height-r.height)
        b.x=x; b.y=y
        break
      }
      case 'baseline-left': b.x=clamp(r.x+dx,0,right-16); b.width=right-b.x; break
      case 'baseline-right': b.width=clamp(r.width+dx,16,l.width-r.x); break
      case 'baseline-top': b.y=clamp(r.y+dy,0,bottom-8); b.height=bottom-b.y; break
      case 'baseline-bottom': b.height=clamp(r.height+dy,8,l.height-r.y); break
      default: throw new Error('Unknown baseline handle')
    }
    return {...n,baseline:b}
  }
  const c=l.center_x, o=l.outer_half_width, i=l.inner_half_width, u=l.top_half_width
  const maxO=Math.min(c,l.width-c)
  switch(handle) {
    case 'move': {
      n.center_x=clamp(c+dx,o,l.width-o)
      const d=clamp(dy,-l.top_y,l.height-l.bottom_y)
      n.top_y+=d; n.split_y+=d; n.bottom_y+=d
      break
    }
    case 'center': n.center_x=clamp(c+dx,o,l.width-o); break
    case 'outer-left': case 'outer-right':
      n.outer_half_width=clamp(o+(handle==='outer-left'?-dx:dx),Math.max(i+8,u),maxO); break
    case 'inner-left': case 'inner-right':
      n.inner_half_width=clamp(i+(handle==='inner-left'?-dx:dx),8,o-8); break
    case 'top-left': case 'top-right':
      n.top_half_width=clamp(u+(handle==='top-left'?-dx:dx),8,o); break
    case 'top': n.top_y=clamp(l.top_y+dy,0,l.split_y-8); break
    case 'split': n.split_y=clamp(l.split_y+dy,l.top_y+8,l.bottom_y-8); break
    case 'bottom': n.bottom_y=clamp(l.bottom_y+dy,l.split_y+8,l.height); break
    default: throw new Error('Unknown drag handle')
  }
  return n
}

// Use the detector's coordinates for this packet, never overwrite the saved calibration.
export function activeLayout(layout, geometry) {
  const active=geometry?.active_layout
  if (!layout) return active && validateLayout(active) ? active : layout
  if (active) return active.width===layout.width && active.height===layout.height &&
    validateLayout(active) ? active : layout
  if (!geometry?.active_rows) return layout
  const [top_y,split_y,bottom_y]=geometry.active_rows
  const current={...layout,top_y,split_y,bottom_y,center_x:geometry.active_center_x??layout.center_x}
  return validateLayout(current) ? current : layout
}

// 扩大标定视野时，把原框按电压位置移入新坐标。侧框和顶框仍共用同一个分界。
export function reprojectCalibration(layout, before, after, anchor) {
  const [l,r,b,t]=before, [x0,x1,y0,y1]=after
  const sx=(r-l)/(x1-x0), sy=(t-b)/(y1-y0)
  const {width:w,height:h}=layout
  const x=v=>Math.round(v*sx+w*(.0375*(1-sx)+.925*(l-x0)/(x1-x0)))
  const y=v=>Math.round(v*sy+h*(.95*(1-sy)-.9*(b-y0)/(y1-y0)))
  const center=clamp(x(layout.center_x),16,w-16)
  const outer=clamp(layout.outer_half_width*sx,16,Math.min(center,w-center))
  const split=clamp(y(layout.split_y),8,h-8)
  const next={...layout,center_x:center,outer_half_width:outer,
    inner_half_width:clamp(layout.inner_half_width*sx,8,outer-8),
    top_half_width:clamp(layout.top_half_width*sx,8,outer),
    top_y:clamp(y(layout.top_y),0,split-8),split_y:split,bottom_y:clamp(y(layout.bottom_y),split+8,h)}
  const roi=layout.baseline
  if(roi){
    const left=clamp(x(roi.x),0,w-16), top=clamp(y(roi.y),0,h-8)
    next.baseline={x:left,y:top,width:clamp(roi.width*sx,16,w-left),height:clamp(roi.height*sy,8,h-top)}
  }
  const heights=anchor?.map(y)
  return {layout:next,anchor:heights && heights[1]-heights[0]>=24 ? heights : null}
}
