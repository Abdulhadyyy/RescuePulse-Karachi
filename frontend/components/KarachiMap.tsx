"use client"
import {useEffect,useState} from "react"
import {MapContainer,TileLayer,ImageOverlay,Marker,Polyline,Tooltip,useMap} from "react-leaflet"
import {divIcon} from "leaflet"
import {Layers,LocateFixed} from "lucide-react"
import {mins,progress,type Point,type Case} from "@/lib/types"
import type {MapProps} from "./MapPanel"

const van='<path d="M2 6h12v11H2zM14 10h5l3 4v3h-8M6 11h4m-2-2v4"/><circle cx="6" cy="18" r="2"/><circle cx="18" cy="18" r="2"/>'
const pick='<circle cx="12" cy="12" r="4"/><circle cx="12" cy="12" r="9"/>'
const cross='<path d="M9 4h6v5h5v6h-5v5H9v-5H4V9h5Z" fill="white" stroke="none"/>'
function pin(cls:string,body:string,label=""){
 return divIcon({className:"mapMarker",iconSize:[34,34],iconAnchor:[17,17],
 html:'<div class="pin '+cls+'"><svg width="22" height="22" viewBox="0 0 24 24" stroke-width="1.9" stroke-linejoin="round" stroke-linecap="round" stroke="currentColor" fill="none">'+body+'</svg></div>'+(label?'<div class="pinText">'+label+'</div>':'')})
}
function Fit({extent,reset}:{extent:string;reset:number}){
 const map=useMap()
 useEffect(()=>{
  const points=JSON.parse(extent) as Point[]
  const fit=()=>{map.invalidateSize();if(points.length)map.fitBounds(points,{paddingTopLeft:[50,65],paddingBottomRight:[50,76],maxZoom:14,animate:false})}
  fit()
  const observer=new ResizeObserver(()=>{if(map.getContainer().clientWidth)fit()})
  observer.observe(map.getContainer())
  return ()=>observer.disconnect()
 },[extent,map,reset])
 return null
}
function locate(c:Case,now:number):Point{
 const path=c.path
 const offset=progress(c,now)*(path.length-1)
 const left=Math.floor(offset),a=path[left],b=path[left+1]||a
 return [a[0]+(b[0]-a[0])*(offset-left),a[1]+(b[1]-a[1])*(offset-left)]
}
export default function KarachiMap({pickup,sites,destination,vans,journeys,now,overview}:MapProps){
 const [street,setStreet]=useState(false),[reset,center]=useState(0)
 const [failed,setFailed]=useState(false)
 const active=journeys.filter(c=>c.unit&&c.path.length)
 const fit=[...(pickup?[pickup]:[]),...vans.map(v=>v.position),
   ...sites.filter(h=>overview||h.id===destination).map(h=>[h.lat,h.lon]),...active.flatMap(c=>c.path)]
 return <>
  <MapContainer className="cityMap" center={[24.88,67.09]} zoom={11} maxZoom={17} minZoom={10}
    maxBounds={[[24.64,66.79],[25.13,67.49]]} zoomControl={true} scrollWheelZoom={false} zoomSnap={.25}>
    <Fit extent={JSON.stringify(fit)} reset={reset}/>
    {!street && <ImageOverlay url="/karachi.svg" bounds={[[24.68,66.85],[25.08,67.45]]} attribution="Illustrative geography"/>}
    {street && <TileLayer url="https://tile.openstreetmap.org/{z}/{x}/{y}.png" zIndex={2}
      eventHandlers={{tileerror:()=>{setStreet(false);setFailed(true)}}}
      attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'/>}
    {sites.map(h=><Marker key={h.id} position={[h.lat,h.lon]} zIndexOffset={destination===h.id?200:0}
      title={h.name} icon={pin(h.id===destination?"destination":"hospital",cross)}>
      <Tooltip>{h.name} · {h.area}</Tooltip></Marker>)}
    {active.map(c=><Polyline key={c.id} positions={c.path} pathOptions={{color:"#087e75",weight:6,opacity:.84}}/>)}
    {pickup&&<Marker zIndexOffset={350} position={pickup} icon={pin("pickup",pick,"Pickup")}/>}
    {vans.map(v=><Marker key={v.unit} position={v.position} icon={pin("van",van,v.eta===undefined?"Unit "+Number(v.unit):mins(v.eta))}
      zIndexOffset={410}><Tooltip>Ambulance {v.unit}</Tooltip></Marker>)}
    {active.map(c=><Marker key={c.id} position={locate(c,now)} zIndexOffset={510}
      icon={pin("van driving",van,"Unit "+Number(c.unit))}><Tooltip>Ambulance {c.unit}</Tooltip></Marker>)}
  </MapContainer>
  <div className="mapTools">
    <button type="button" onClick={()=>{setFailed(false);setStreet(!street)}}><Layers/>{street?"Illustrated map":"Street map"}</button>
    <button type="button" aria-label="Recenter map" onClick={()=>center(x=>x+1)}><LocateFixed/></button>
  </div>
  {failed&&<span className="tileWarning">Using the offline map</span>}
 </>
}
