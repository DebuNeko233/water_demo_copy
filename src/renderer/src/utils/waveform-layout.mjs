// One constrained geometry; all coordinates are integer source-image pixels.
const clamp = (x, min, max) => Math.max(min, Math.min(max, Math.round(x)))

export function validateLayout(l) {
  const { width:w, height:h, center_x:c, top_y:t, split_y:s, bottom_y:b,
    outer_half_width:o, inner_half_width:i, top_half_width:u } = l
  return [w,h,c,t,s,b,o,i,u].every(Number.isInteger) &&
    w >= 1 && h >= 1 && w <= 4096 && h <= 4096 && w*h <= 4194304 &&
    t >= 0 && t <= s-8 && s <= b-8 && b <= h &&
    (l.side_top_y === undefined || (Number.isInteger(l.side_top_y) && l.side_top_y >= 0 && l.side_top_y <= b-8)) &&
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
  const side=l.side_top_y??s
  return [[c-o,side,c-i,b],[c+i,side,c+o,b],[c-i,side,c,b],[c,side,c+i,b],[c-u,t,c,s],[c,t,c+u,s]]
    .map(([x,y,x1,y1],j)=>({id:j+1,x,y,width:x1-x,height:y1-y}))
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
  if (!layout) return layout
  const active=geometry?.active_layout
  if (active) return active.width===layout.width && active.height===layout.height &&
    validateLayout(active) ? active : layout
  if (!geometry?.active_rows) return layout
  const [top_y,split_y,bottom_y]=geometry.active_rows
  const current={...layout,top_y,split_y,bottom_y,center_x:geometry.active_center_x??layout.center_x}
  return validateLayout(current) ? current : layout
}
