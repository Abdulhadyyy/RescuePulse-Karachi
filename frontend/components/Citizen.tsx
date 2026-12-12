"use client"
import {useCallback,useEffect,useRef,useState} from "react"
import {Ambulance,ArrowRight,Check,ChevronDown,Clock3,HeartPulse,Hospital,LocateFixed,MapPin,Radio,Siren} from "lucide-react"
import {eta,instructions,mins,site,unitName,version,type Common,type CitizenState,type Place,type Point} from "@/lib/types"
import MapPanel from "./MapPanel"

const quick=["Korangi Creek","Saddar","NIPA","Gulshan-e-Iqbal","Malir"]
function closest(places:Place[],a:number,b:number){
 const rad=Math.PI/180
 function distance(p:Place){
   const h=Math.sin((a-p.lat)*rad/2)**2+Math.cos(a*rad)*Math.cos(p.lat*rad)*Math.sin((b-p.lon)*rad/2)**2
   return 12742*Math.asin(Math.min(1,Math.sqrt(h)))
 }
 const first=[...places].sort((x,y)=>distance(x)-distance(y))[0]
 return a>=24.76&&a<=25.05&&b>=66.90&&b<=67.37&&distance(first)<=6?first.id:null
}
type Props=Common&{view:CitizenState;pickup:string;category:string;auto:boolean;setPickup:(id:string)=>void;choose:(cat:string)=>void}
export default function Citizen({catalog,view,pickup,category,auto,setPickup,choose,busy,send,now}:Props){
 const [preferred,setPreferred]=useState("")
 const [message,setMessage]=useState("")
 const [hidden,hide]=useState("")
 const attempt=useRef(0)
 const record=view.case
 const finished=record?.status==="Admitted"||record?.status==="Reset"
 const c=record&&(!finished||record.id!==hidden)?record:null
 const locate=useCallback(()=>{
   const seq=++attempt.current
   setMessage("Locating you…")
   const done=(id:string|null)=>{
     if(seq!==attempt.current)return
     setPickup(id||"0")
     setMessage(id?"Closest simulated pickup selected.":"Using the Korangi Creek / Air University demo pickup.")
   }
   if(!navigator.geolocation){done(null);return}
   navigator.geolocation.getCurrentPosition(p=>done(closest(catalog.places,p.coords.latitude,p.coords.longitude)),
     ()=>done(null),{timeout:6000,maximumAge:60000})
 },[catalog,setPickup])
 useEffect(()=>{
   if(!c)locate()
   return ()=>{attempt.current++}
 },[locate,!!c])
 const location=catalog.places.find(p=>p.id===(c?.pickup||pickup))!
 const point:Point=[location.lat,location.lon]
 const ready=view.pickup===pickup&&view.category===category
 const choices=ready?view.choices:[]
 const best=choices.filter(h=>h.free>0&&h.eta!==null).slice(0,3)
 const target=c?.hospital||preferred||best[0]?.id||""
 const selected=choices.find(h=>h.id===target)
 const nearest=view.nearby
 const active=!!c?.unit&&!finished
 const block=!selected||!selected.free||selected.eta===null||!nearest.length
 const manualTips={
   "Searching":"Open Ambulance Driver and choose one of the offered units. Accept within 60 seconds.",
   "To pickup":"In Ambulance Driver, advance to the pickup point.",
   "At pickup":"Use the driver screen to confirm pickup and lock the bed.",
   "To hospital":"Advance to the gate in the driver screen, or have the receiving desk confirm arrival.",
   "At gate":"Open Hospital ER, choose the selected facility, then confirm admission.",
   "Needs attention":"Retry the request or cancel before starting again.",Admitted:"",Reset:""}
 return <div className="citizenGrid">
   <section className="panel requestPanel">
     {!c?<><div><p className="eyebrow">Citizen / Patient</p><h1>Request an ambulance</h1></div>
       <div className="fieldGroup">
         <div className="between"><label htmlFor="pickup">Pickup location</label>
           <button className="link" onClick={locate}><LocateFixed/>Current Location</button></div>
         <div className="selectWrap"><MapPin/><select id="pickup" value={pickup} onChange={e=>{attempt.current++;setMessage("");setPickup(e.target.value)}}>
           {catalog.places.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select><ChevronDown/></div>
         <div className="chips">{quick.map((q,i)=><button key={q} aria-pressed={pickup===String(i)}
           onClick={()=>{attempt.current++;setMessage("");setPickup(String(i))}}>{q}</button>)}</div>
         {message&&<p className="small">{message}</p>}
       </div>
       <div className="fieldGroup"><label htmlFor="category">Emergency type</label>
         <div className="selectWrap"><HeartPulse/><select id="category" value={category} onChange={e=>choose(e.target.value)}>
           {catalog.categories.map(cat=><option key={cat}>{cat}</option>)}</select><ChevronDown/></div>
       </div>
       <div className="fieldGroup">
         <div className="between"><b>Nearest eligible hospitals</b><span className="small">From pickup</span></div>
         {best.map(option=>{
           const h=site(catalog,option.id)
           return <button key={h.id} className="hospitalChoice" aria-pressed={target===h.id} onClick={()=>setPreferred(h.id)}>
             <span className="hospitalIcon"><Hospital/></span><span className="grow"><b>{h.name}</b><small>{h.area} · {option.free} beds free</small></span>
             <strong>{mins(option.eta)}</strong><i>{target===h.id&&<Check/>}</i>
           </button>
         })}
         {!best.length&&<p>{ready?"No eligible hospital is available.":"Updating hospital options…"}</p>}
         <select aria-label="Select Any Karachi Hospital" className="customSite" value={preferred} onChange={e=>setPreferred(e.target.value)}>
           <option value="">Select Any Karachi Hospital</option>
           {catalog.sites.map(h=>{
             const opt=choices.find(v=>v.id===h.id)
             return <option key={h.id} value={h.id} disabled={!opt?.free||opt.eta===null}>{h.name} ({h.area}) · {opt?.free||0} beds</option>
           })}
         </select>
         {preferred&&selected&&<p className="small">Your choice · {site(catalog,preferred).name} · {mins(selected.eta)} · {selected.free} free</p>}
       </div>
       {!nearest.length&&<p className="warning">All ambulances are busy. No request has been sent.</p>}
       {preferred&&ready&&(!selected?.free||selected.eta===null)&&<p className="warning">Your hospital is unavailable. Choose another destination.</p>}
       <button className="sos" disabled={busy||block||!ready} onClick={()=>{
         attempt.current++
         void send({action:"sos",expected_version:0,auto,category,hospital:target,pickup})
       }}><Siren/>SOS · DISPATCH AMBULANCE NOW<ArrowRight/></button>
       <p className="small center">{auto?"Auto Mode simulates crew acceptance, pickup and admission.":"Manual Mode waits for the driver and hospital to act."}</p>
     </>:<>
       <div><p className="eyebrow">{c.auto?"Auto":"Manual"} Mode · {c.category}</p><h1 aria-live="polite">{instructions[c.status]}</h1></div>
       <div className="trackingCard"><span className="medIcon"><Ambulance/></span>
         <div><h2>{unitName(c.unit)}</h2><p>{c.status==="Searching"?"Offer window · "+Math.max(0,Math.ceil((c.expires||now)-now))+" s":
          c.status==="To pickup"||c.status==="To hospital"?"Estimated arrival · "+eta(c,now):instructions[c.status]}</p></div></div>
       <div className="stops"><p><MapPin/><span><small>Pickup</small><b>{c.pickupName}</b></span></p>
        <p><Hospital/><span><small>Receiving hospital</small><b>{site(catalog,c.hospital).name}</b>
          <small>{c.lock==="Hard"?"Bed secured · bay preparation":c.lock==="Soft"?"Bed reserved":c.status==="Admitted"?"Patient admitted":finished?"Request closed":"Awaiting bed reservation"}</small></span></p></div>
       {c.priority===0&&<p className="warning">The hospital has authorized a priority transfer. Follow the updated destination.</p>}
       {c.status==="Needs attention"&&<p className="warning">The offer expired or the chosen hospital is full. No new destination was selected.</p>}
       {!finished&&!auto&&<div className="notice"><b>Next step</b><p>{manualTips[c.status]}</p>
          {c.status==="Searching"&&<p>{view.nearby.map(v=>unitName(v.unit)).join(" · ")}</p>}</div>}
       {c.status==="Needs attention"&&<button className="primary" disabled={busy} onClick={()=>void send({action:"retry",...version(c)})}>Offer again</button>}
       {["Searching","Needs attention"].includes(c.status)&&<button className="plain" disabled={busy} onClick={()=>void send({action:"cancel",...version(c)})}>Cancel request</button>}
       {finished&&<button className="primary" onClick={()=>{hide(c.id);setPreferred("")}}>Start a new request</button>}
     </>}
   </section>
   <div className="stack mapSide">
     <section className="panel overflow-hidden">
       <div className="mapHead between"><h2><Radio/>Karachi emergency fleet</h2><span className="live">Simulation</span></div>
       <MapPanel pickup={point} sites={catalog.sites} destination={target} vans={active||finished&&c?[]:nearest} journeys={c&&active?[c]:[]} now={now}/>
       <div className="legend"><span>Pickup</span><span>Ambulance</span><span>Hospital</span></div>
     </section>
     {!active&&!(c&&finished)&&<section className="panel pad stack compact fleetStrip"><div className="between">
       <h2>Fleet Telemetry (Closest Units)</h2><span className="small">Time to pickup</span></div>
       <div className="nearby">{nearest.map(v=><div key={v.unit}><Ambulance/><b>{unitName(v.unit)}</b><small><Clock3/>{mins(v.eta)} away</small></div>)}</div>
     </section>}
     {active&&<p className="notice">Movement is accelerated for the exercise. Travel estimates use simulated road times.</p>}
   </div>
 </div>
}
