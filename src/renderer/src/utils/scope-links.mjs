// All distances are fractions of the visible voltage ranges, independent of canvas size.
const scanLimit=.12, beamLimit=.40
const cos25=Math.cos(25*Math.PI/180)

function aligned(ax,ay,bx,by) {
  const len=Math.hypot(ax,ay)*Math.hypot(bx,by)
  return len>1e-10 && ax*bx+ay*by>=cos25*len
}

// Compare the short secants and the four-point trends. Both must point through
// the gap. Never use samples beyond another cut as supporting evidence.
function supported(path,j,previous,sx,sy,dx,dy) {
  const {xy,steps,link}=path
  if (Math.abs(dx)>scanLimit || Math.abs(dy)>.70 || j+3>=link.length) return false
  const prior=previous && {xy:previous.raw.xy,link:previous.link}
  if (j<4 && (!prior || !previous.steps || prior.link.length+j<4)) return false
  let ax=0,ay=0,bx=0,by=0,ta=0,tb=0
  for(let k=0;k<3;k++) {
    const a=j-1-k, b=j+1+k
    const p=a>=0?path:prior
    const i=a>=0?a:prior.link.length+a
    const dt=a>=0?steps[i]:previous.steps[i]
    if (!p.link[i] || !dt || !link[b] || !steps[b]) return false
    const q=i? p.xy:prior.xy
    const u=i?2*i-2:q.length-2
    const x=(p.xy[2*i]-q[u])*sx, y=(p.xy[2*i+1]-q[u+1])*sy
    const X=(xy[2*b]-xy[2*b-2])*sx, Y=(xy[2*b+1]-xy[2*b-1])*sy
    if (Math.abs(x)>scanLimit || Math.abs(X)>scanLimit || Math.abs(y)>beamLimit || Math.abs(Y)>beamLimit) return false
    if (k===0 && (!aligned(dx,dy,x,y) || !aligned(dx,dy,X,Y))) return false
    ax+=x; ay+=y; bx+=X; by+=Y; ta+=dt; tb+=steps[b]
  }
  if (!aligned(ax,ay,bx,by) || !aligned(dx,dy,ax,ay) || !aligned(dx,dy,bx,by)) return false
  const speed=Math.hypot(dx,dy)/steps[j]
  const left=Math.hypot(ax,ay)/ta, right=Math.hypot(bx,by)/tb
  return speed>=.25*Math.max(left,right) && speed<=3*Math.min(left,right)
}

export function traceLinks(path,previous,{bounds,sample_rate:rate}) {
  const {xy,steps,link}=path
  const sx=1/(bounds[1]-bounds[0]), sy=1/(bounds[3]-bounds[2])
  const timed=steps && rate>0
  const limit=Math.max(1,rate*12e-6)
  if(!previous) link[0]=0
  let x=previous?.raw.xy.at(-2), y=previous?.raw.xy.at(-1)
  for(let j=0;j<link.length;j++){
    const X=xy[2*j], Y=xy[2*j+1]
    if(link[j]){
      const dx=(X-x)*sx, dy=(Y-y)*sy
      const far=(dx/scanLimit)**2+(dy/beamLimit)**2>1
      const hole=timed && !path.thinned && steps[j]>limit
      if (steps && !steps[j]) link[j]=0
      else if (far || hole) {
        if(!timed || steps[j]>6 || !supported(path,j,previous,sx,sy,dx,dy)) link[j]=0
        else (path.bridges??=new Set()).add(j)
      }
    }
    x=X; y=Y
  }
}

// Smoothing may move the endpoints. Never reconnect a raw break after fitting.
export function checkFitted(path,previous,bounds) {
  const {xy,link}=path
  const sx=1/((bounds[1]-bounds[0])*scanLimit), sy=1/(bounds[3]-bounds[2])
  let x=previous?.xy.at(-2), y=previous?.xy.at(-1)
  for(let j=0;j<link.length;j++) {
    const X=xy[2*j],Y=xy[2*j+1]
    if(link[j]){
      const dx=(X-x)*sx, dy=(Y-y)*sy
      if(dx*dx+(dy/beamLimit)**2>1 && (!path.bridges?.has(j) || Math.abs(dx)>1 || Math.abs(dy)>.70)) link[j]=0
    }
    x=X; y=Y
  }
}
