"use client"
import {LockKeyhole,Ambulance,Check,Clock,MapPin,Navigation} from "lucide-react"
import {site,unitName,eta,version,instructions,remaining,type Common,type DriverState,type Point} from "@/lib/types"
import MapPanel from "./MapPanel"

export default function Driver({view,catalog,lock,busy,send,now}:Common&{view:DriverState;lock:()=>void}){
 const c=view.case
 const pickup=c&&catalog.places.find(p=>p.id===c.pickup)
 const point:Point|undefined=pickup?[pickup.lat,pickup.lon]:undefined
 const receiving=c&&site(catalog,c.hospital)
 return <div className="stack driverPage">
   <div className="between heading"><div><p className="eyebrow">Ambulance Driver</p><h1>{unitName(view.scope)}</h1></div>
     <button className="plain lockSwitch" disabled={busy} onClick={lock}><LockKeyhole/>Lock / Switch Unit</button>
   </div>
   {c&&receiving?<section className="panel overflow-hidden">
      <div className="pad stack">
        <div className="between"><span className="badge">{c.auto?"Auto Mode":"Manual Mode"}</span><b>{c.category}</b></div>
        <h2 className="driverStatus" role="status">{instructions[c.status]}</h2>
        <p><b>Pickup</b> · {c.pickupName}<br/><b>Hospital</b> · {receiving.name} ({receiving.area})</p>
        <p className="notice">{c.lock==="Soft"?"Bed reserved · Confirm patient pickup to secure the bed.":"Bed secured · Emergency entrance"} {c.status.startsWith("To ")&&" · "+eta(c,now)}</p>
        {c.priority===0&&<p className="warning">Priority transfer authorized. Destination updated.</p>}
        {c.auto?<p>Auto Mode is advancing this trip.</p>:<>
          {c.status==="To pickup"&&<button className="primary large" disabled={busy} onClick={()=>void send({action:"reach_pickup",...version(c)})}><Navigation/>Advance to pickup</button>}
          {c.status==="At pickup"&&<button className="primary large" disabled={busy} onClick={()=>void send({action:"board",...version(c)})}><Check/>Patient Picked Up &amp; Lock Bed (Hard Lock)</button>}
          {c.status==="To hospital"&&<button className="primary large" disabled={busy} onClick={()=>void send({action:"gate",...version(c)})}><MapPin/>Arrived at Hospital Gate</button>}
          {c.status==="At gate"&&<p>Waiting for {receiving.name} to confirm admission.</p>}
        </>}
      </div>
      <MapPanel now={now} pickup={point} sites={[receiving]} destination={c.hospital} vans={[]} journeys={[c]}/>
    </section>:view.offers.length?view.offers.map(o=>
      <section className="panel pad stack" key={o.id}>
        <div className="between"><h2><Ambulance/>New dispatch offer</h2><span className="badge"><Clock/>{remaining(o.expires,now)} s</span></div>
        <h2 className="driverStatus">{o.pickupName}</h2>
        <p>{o.category} · {site(catalog,o.hospital).name}</p>
        {o.auto?<p>Auto Mode is assigning an ambulance.</p>:<button disabled={busy||!remaining(o.expires,now)} className="primary large" onClick={()=>void send({action:"accept",...version(o)})}>Accept Dispatch</button>}
        <p className="small">The first unit to accept gets the assignment.</p>
      </section>):<section className="panel empty"><span className="medIcon"><Ambulance/></span><h2>Ready for dispatch</h2>
        <p>No active assignment or offer for this ambulance.</p></section>}
 </div>
}
