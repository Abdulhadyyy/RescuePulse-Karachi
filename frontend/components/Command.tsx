"use client"
import {useState} from "react"
import {ChartNoAxesCombined,ChevronRight,History,Radio,RotateCcw,Trash2} from "lucide-react"
import {type Common,type CommandState,type Timeline,site,stamp,ref,unitName,mins,version,instructions} from "@/lib/types"
import MapPanel from "./MapPanel"
import BenchmarkLab from "./BenchmarkLab"

export default function Command({catalog,view,token,send,now,busy}:Common&{view:CommandState;token:string}){
 const [lab,setLab]=useState(false),[pick,choose]=useState(""),[query,filter]=useState("")
 const all=[...view.active,...view.history]
 const selected=all.find(x=>x.id===pick)??all[0]
 const matched=all.filter(c=>[ref(c.id),c.id,c.category,c.pickupName,c.status,site(catalog,c.hospital).name,unitName(c.unit)].join(" ").toLowerCase().includes(query.toLowerCase()))
 const vans=view.units.filter(u=>!view.active.some(c=>c.unit===u.unit)).map(u=>({unit:u.unit,position:u.post}))
 const stats=view.stats
 const title=(c:Timeline)=>ref(c.id)+" · "+c.pickupName
 return <div className="stack command">
  <div className="between heading">
    <div><p className="eyebrow">Citywide operations</p><h1>1122 Command &amp; Analytics</h1></div>
    <div className="modes"><button aria-pressed={!lab} onClick={()=>setLab(false)}><Radio/>Operations</button>
      <button aria-pressed={lab} onClick={()=>setLab(true)}><ChartNoAxesCombined/>Analytics &amp; AI Lab</button></div>
  </div>
  {!lab?<><div className="metrics">
    {[["Total ambulances dispatched",stats.dispatched],["Total patients admitted",stats.admitted],["Active cases",view.active.length],["Overrides",stats.overrides]].map(([k,n])=>
      <div key={k}><small>{k}</small><strong>{n}</strong></div>)}</div>
    <div className="twoCols commandMap">
      <section className="panel overflow-hidden"><div className="mapHead between"><h2>Citywide coverage</h2><span className="live">Live network</span></div>
        <MapPanel sites={catalog.sites} now={now} overview journeys={view.active} vans={vans}/></section>
      <section className="panel pad stack">
        <h2>Active cases · {view.active.length}</h2>
        {!view.active.length&&<p>No active calls. Start a request in Citizen / Patient.</p>}
        {view.active.map(c=><article key={c.id} className="rowbox stack compact">
          <button className="between" onClick={()=>choose(c.id)}><b>{title(c)}</b><ChevronRight/></button>
          <p>{instructions[c.status]} · {unitName(c.unit)}<br/>{site(catalog,c.hospital).name}</p>
          <button className="plain" disabled={busy} onClick={()=>{
            if(window.confirm("End this case and release its unit and reservation? History and counts will stay intact."))
              void send({action:"reset",...version(c)})
          }}><RotateCcw/>Reset Active Case</button>
        </article>)}
        <h3>Free beds across services</h3>
        {catalog.sites.map(h=><div className="between" key={h.id}><span>{h.name}</span><b>{Object.values(view.inventory[h.id]).reduce((sum,b)=>sum+b.available,0)}</b></div>)}
      </section>
    </div>
    <section className="panel pad stack">
      <div className="between"><h2><History/>Case History</h2>
        <button className="plain caution" disabled={busy||!!view.active.length} onClick={()=>{
          if(window.confirm("Permanently clear all case logs, walk-in history and historical totals? Current occupied beds will stay occupied.")){
            void send({action:"clear",expected_version:view.revision,confirmation:"CLEAR HISTORY"})
          }
        }}><Trash2/>Clear All History</button></div>
      {!!view.active.length&&<p className="small">Finish or reset active cases before clearing history.</p>}
      <input type="search" aria-label="Search case history" value={query} onChange={e=>filter(e.target.value)} placeholder="Search by case, hospital, location or unit"/>
      <div className="scroll"><table><thead><tr>{["Case","Time · Karachi","Pickup","Unit","Destination","Status"].map(t=><th key={t}>{t}</th>)}</tr></thead>
      <tbody>{matched.map(c=><tr key={c.id} className={selected?.id===c.id?"selectedRow":""}>
        <td><button className="link" onClick={()=>choose(c.id)}>{ref(c.id)}</button></td><td>{stamp(c.created)}</td><td>{c.pickupName}</td><td>{unitName(c.unit)}</td>
        <td>{site(catalog,c.hospital).name}</td><td>{c.status}</td></tr>)}</tbody></table></div>
      {!matched.length&&<p>No matching incidents.</p>}
      {selected&&<><h3>{title(selected)} · Event timeline</h3>
        <ol className="timeline">{selected.events.map((e,i)=><li key={i}><time>{stamp(e.time)}</time><span>{e.text}</span></li>)}</ol>
        {selected.overrides.map(o=><p className="warning" key={o.time}>Recorded override · {o.reason}</p>)}
      </>}
      <details><summary>Walk-in admission log ({view.walkins.length})</summary>
        {view.walkins.map(w=><p key={w.id}>{stamp(w.time)} · {site(catalog,w.hospital).name} · {w.category} · {w.discharged?"Discharged "+stamp(w.discharged):"Admitted"}</p>)}</details>
    </section>
  </>:<>
    <div className="panel pad stack">
      <h2>Patient arrivals by category</h2><p>Admissions since the last history reset, including walk-ins. The opening census is excluded.</p>
      {catalog.categories.map(k=><div className="bar" key={k}><b>{k}</b><progress value={view.arrivals[k]} max={Math.max(1,...Object.values(view.arrivals))}/><strong>{view.arrivals[k]}</strong></div>)}
    </div>
    <section className="panel pad stack">
      <h2>Decision explanation</h2>
      {!selected?<p>Dispatch an ambulance to inspect the route and allocation decisions.</p>:<>
        <label>Case<select value={selected.id} onChange={e=>choose(e.target.value)}>
          {all.map(c=><option key={c.id} value={c.id}>{title(c)} · {c.category}</option>)}</select></label>
        <div className="twoCols">
          <article className="rowbox stack compact">
            <h3>Why this ambulance?</h3>
            <p>{selected.unit?unitName(selected.unit)+(selected.auto?" was the fastest remaining eligible unit at automatic acceptance.":" was the first to accept the manual offer."):"No crew accepted this request."}</p>
            {selected.candidates.map(u=><div className="between" key={u.unit}><b>{unitName(u.unit)}</b><span>{mins(u.eta)} to pickup</span></div>)}
          </article>
          <article className="rowbox stack compact">
            <h3>Why this hospital?</h3>
            <p>The citizen requested {site(catalog,selected.original).name}. Capacity was checked again during booking.</p>
            {selected.choices.map(h=><div className="between small" key={h.id}><span>{site(catalog,h.id).name}</span><b>{mins(h.eta)} · {h.free} free</b></div>)}
            {selected.overrides.map(o=><p key={o.time}>Override to {site(catalog,o.destination).name} · {o.reason}</p>)}
          </article>
        </div>
        <h3>Route and telemetry · {selected.auto?"Automatic":"Manual"} simulation</h3>
        {selected.legs.map((leg,i)=><article className="notice" key={i}>
          <b>{leg.leg} · {leg.algorithm} · {leg.minutes.toFixed(2)} min</b>
          <p>{leg.path.join(" → ")}</p><small>{stamp(leg.time)} · {leg.expanded} expanded · {leg.peak} peak queue · {leg.heuristic}</small>
        </article>)}
        {!selected.legs.length&&<p>No route assigned yet.</p>}
        {!!selected.samples.length&&<details>
          <summary>Simulated position updates · {selected.samples.length}</summary>
          <div className="scroll"><table><thead><tr>{["Karachi time","Journey stage","Landmark","Simulated coordinates","Leg ETA"].map(t=><th key={t}>{t}</th>)}</tr></thead>
            <tbody>{selected.samples.map((s,i)=><tr key={i}>
              <td>{stamp(s.time)}</td><td>{s.stage}</td><td>{s.place}</td><td>{s.lat.toFixed(4)}, {s.lon.toFixed(4)}</td><td>{mins(s.remaining)}</td>
            </tr>)}</tbody>
          </table></div>
        </details>}
        <p className="small">The operational graph uses synthetic roads. The controlled A*, Dijkstra and BFS experiment below uses a separate fixed test network.</p>
      </>}
    </section>
    <BenchmarkLab token={token}/>
  </>}
 </div>
}
