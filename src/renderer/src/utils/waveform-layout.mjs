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
  return [r.x,r.y,r.width,r.height,r.reference_y].every(Number.isInteger) &&
    r.x>=0 && r.y>=0 && r.width>=16 && r.height>=8 &&
    r.x+r.width<=w && r.y+r.height<=h &&
    r.reference_y>=r.y && r.reference_y<r.y+r.height
}

// Initial suggestion only; the administrator must position the reference on a known normal image.
export function withBaseline(l) {
  if (l.baseline) return l
  const y=clamp(l.bottom_y-Math.max(4,l.height*.02),0,l.height-8)
  const bottom=clamp(l.bottom_y+Math.max(8,l.height*.07),y+8,l.height)
  return {...l, baseline:{x:l.center_x-l.outer_half_width,y,width:2*l.outer_half_width,
    height:bottom-y,reference_y:clamp(l.bottom_y,y,bottom-1)}}
}

export function defaultLayout(width, height) {
  const o = Math.floor(width*.4)
  const l = { width, height, center_x:Math.floor(width/2),
    top_y:Math.floor(height*.15), split_y:Math.floor(height*.4),
    bottom_y:Math.floor(height*.85), outer_half_width:o,
    inner_half_width:Math.floor(o*.55), top_half_width:Math.floor(o*.55) }
  if (!validateLayout(l)) throw new Error('Unsupported calibration dimensions')
  return l
}

export function rectangles(l) {
  if (!validateLayout(l)) throw new Error('Invalid waveform calibration')
  const {center_x:c,top_y:t,split_y:s,bottom_y:b,outer_half_width:o,inner_half_width:i,top_half_width:u}=l
  return [[c-o,s,c-i,b],[c+i,s,c+o,b],[c-i,s,c,b],[c,s,c+i,b],[c-u,t,c,s],[c,t,c+u,s]]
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
        b.x=x; b.y=y; b.reference_y+=y-r.y
        break
      }
      case 'baseline-left': b.x=clamp(r.x+dx,0,right-16); b.width=right-b.x; break
      case 'baseline-right': b.width=clamp(r.width+dx,16,l.width-r.x); break
      case 'baseline-top': b.y=clamp(r.y+dy,0,Math.min(bottom-8,r.reference_y)); b.height=bottom-b.y; break
      case 'baseline-bottom': b.height=clamp(r.height+dy,Math.max(8,r.reference_y-r.y+1),l.height-r.y); break
      case 'baseline-reference': b.reference_y=clamp(r.reference_y+dy,r.y,bottom-1); break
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
