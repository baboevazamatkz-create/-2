import { BaseEdge, Position, type EdgeProps } from '@xyflow/react'

type Point = { x:number; y:number }
export type RouteRect = { x:number; y:number; width:number; height:number }
const gap=12
function outward(p:Point,side:Position):Point {
  const d=22
  return {x:p.x+(side===Position.Left?-d:side===Position.Right?d:0),
          y:p.y+(side===Position.Top?-d:side===Position.Bottom?d:0)}
}
function intersects(a:Point,b:Point,r:RouteRect) {
  const l=r.x-gap, right=r.x+r.width+gap, top=r.y-gap, bottom=r.y+r.height+gap
  if(a.x===b.x) return a.x>l&&a.x<right&&Math.max(a.y,b.y)>top&&Math.min(a.y,b.y)<bottom
  if(a.y===b.y) return a.y>top&&a.y<bottom&&Math.max(a.x,b.x)>l&&Math.min(a.x,b.x)<right
  return true
}
function compact(points:Point[]):Point[] {
  const out:Point[]=[]
  for(const p of points){
    if(out.length&&out.at(-1)!.x===p.x&&out.at(-1)!.y===p.y)continue
    const b=out.at(-1),a=out.at(-2)
    if(a&&b&&((a.x===b.x&&b.x===p.x&&(b.y-a.y)*(p.y-b.y)>=0)||(a.y===b.y&&b.y===p.y&&(b.x-a.x)*(p.x-b.x)>=0)))out.pop()
    out.push(p)
  }
  return out
}
function score(points:Point[],rects:RouteRect[]) {
  let penalty=0
  for(let i=1;i<points.length;i++){
    const a=points[i-1],b=points[i]
    penalty+=Math.abs(a.x-b.x)+Math.abs(a.y-b.y)+14
    for(const r of rects) if(intersects(a,b,r))penalty+=1000000
  }
  return penalty
}
function lanes(values:number[],center:number) {
  const unique=[...new Set(values)]
  // Keep the nearest obstacle channels and the outer lanes; bounded for large schemas.
  return [...new Set([...unique.sort((a,b)=>Math.abs(a-center)-Math.abs(b-center)).slice(0,10),Math.min(...unique),Math.max(...unique)])]
}
export function routePoints(source:Point,target:Point,sourceSide:Position,targetSide:Position,rects:RouteRect[]) {
  const s=outward(source,sourceSide),t=outward(target,targetSide)
  const mx=(s.x+t.x)/2,my=(s.y+t.y)/2
  const xs=lanes([s.x,t.x,mx,...rects.flatMap(r=>[r.x-gap,r.x+r.width+gap])],mx)
  const ys=lanes([s.y,t.y,my,...rects.flatMap(r=>[r.y-gap,r.y+r.height+gap])],my)
  let best:Point[]=[s,{x:t.x,y:s.y},t],cost=Infinity
  const consider=(candidate:Point[])=>{
    const points=compact(candidate)
    const n=score(points,rects)
    if(n<cost){best=points;cost=n}
  }
  for(const x of xs)consider([s,{x,y:s.y},{x,y:t.y},t])
  for(const y of ys)consider([s,{x:s.x,y},{x:t.x,y},t])
  // Only search the additional doglegs if simple paths hit a block.
  if(cost>=1000000) for(const x of xs)for(const y of ys){
    consider([s,{x,y:s.y},{x,y},{x:t.x,y},t])
    consider([s,{x:s.x,y},{x,y},{x,y:t.y},t])
  }
  return compact([source,...best,target])
}
function roundedPath(points:Point[]) {
  if(!points.length)return ''
  let path='M '+points[0].x+' '+points[0].y
  for(let i=1;i<points.length-1;i++){
    const a=points[i-1],b=points[i],c=points[i+1]
    const before=Math.hypot(b.x-a.x,b.y-a.y),after=Math.hypot(c.x-b.x,c.y-b.y)
    const radius=Math.min(8,before/2,after/2)
    if(!radius){path+=' L '+b.x+' '+b.y;continue}
    const px=b.x+(a.x-b.x)*radius/before,py=b.y+(a.y-b.y)*radius/before
    const qx=b.x+(c.x-b.x)*radius/after,qy=b.y+(c.y-b.y)*radius/after
    path+=' L '+px+' '+py+' Q '+b.x+' '+b.y+' '+qx+' '+qy
  }
  const last=points.at(-1)!
  return path+' L '+last.x+' '+last.y
}
export function RoutedEdge({id,sourceX,sourceY,targetX,targetY,sourcePosition,targetPosition,data,style,markerEnd,interactionWidth}:EdgeProps) {
  const rectangles=(data?.rectangles as RouteRect[]|undefined)||[]
  const points=routePoints({x:sourceX,y:sourceY},{x:targetX,y:targetY},sourcePosition,targetPosition,rectangles)
  return <BaseEdge id={id} path={roundedPath(points)} style={style} markerEnd={markerEnd} interactionWidth={interactionWidth}/>
}

