"use client"
import {useEffect,useRef,useState} from "react"
import {LockKeyhole,ArrowRight,BedDouble,Check,ClipboardList,Hospital,LogOut,ShieldAlert,X} from "lucide-react"
import {type Common,type HospitalState,site,unitName,ref,stamp,version,eta} from "@/lib/types"
type Entry=HospitalState["incoming"][number]
export default function Desk({view,catalog,lock,send,now,busy}:Common&{view:HospitalState;lock:()=>void}){
 const [cat,select]=useState(catalog.categories[0])
 const [target,review]=useState<Entry|null>(null)
 const [reason,note]=useState(""),[dest,choose]=useState(""),[stabilized,confirm]=useState(false)
 const dialog=useRef<HTMLDialogElement>(null)
 const h=site(catalog,view.scope),b=view.beds[cat]
 const row=view.incoming.find(r=>r.id===target?.id)
 const late=row?.late||false
 const patients=view.patients.filter(p=>p.category===cat).sort((a,b)=>b.admitted-a.admitted)
 const close=()=>{dialog.current?.close();review(null);note("");choose("");confirm(false)}
 useEffect(()=>{if(target&&!dialog.current?.open)dialog.current?.showModal()},[target])
 return <div className="stack">
   <div className="between heading">
     <div><p className="eyebrow">Hospital ER · {h.area}</p><h1>{h.name}</h1></div>
     <button className="plain lockSwitch" disabled={busy} onClick={lock}><LockKeyhole/>Lock / Switch Hospital</button>
   </div>
   <section className="panel pad stack">
     <div className="between"><h2><BedDouble/>Bed availability</h2><span className="live">Live desk</span></div>
     <div className="chips serviceTabs">{catalog.categories.map(k=><button aria-pressed={cat===k} key={k} onClick={()=>select(k)}>{k} · {view.beds[k].available} free</button>)}</div>
     <div className="metrics">{[["Total staffed",b.total],["Available",b.available],["Reserved",b.reserved],["Occupied",b.occupied]].map(([key,val])=>
       <div key={key}><small>{key}</small><strong>{val}</strong></div>)}</div>
     <div className="between"><p>{cat} · Each admission uses one bed.</p>
       <button className="primary" disabled={!b.available||busy} onClick={()=>void send({action:"walk",category:cat,expected_version:b.version})}><Hospital/>Admit Walk-in Patient</button>
     </div>
   </section>
   <div className="twoCols">
     <section className="panel pad stack">
       <h2><ClipboardList/>Incoming ambulances <span className="badge">{view.incoming.length}</span></h2>
       {!view.incoming.length&&<p>No ambulances are reserved for this hospital.</p>}
       {view.incoming.map(r=><article className="rowbox stack compact" key={r.id}>
         <div className="between"><b>{unitName(r.unit)} · {ref(r.id)}</b><span className="badge">{r.lock} Lock</span></div>
         {r.priority===0&&<p className="warning">Priority 0 · Critical transfer</p>}
         <p>{r.category} · {r.lock==="Soft"?"Awaiting patient pickup":r.status==="At gate"?"At the entrance":eta(r,now)+" to the gate"}</p>
         {r.lock==="Hard"&&<>
           <button disabled={busy} className="primary" onClick={()=>{if(window.confirm("Confirm this patient has arrived and is being admitted here?"))void send({action:"admit",...version(r)})}}>
             <Check/>Confirm Arrival / Admit Patient</button>
           <button className="plain caution" disabled={busy||!r.alternatives.length} onClick={()=>review(r)}><ShieldAlert/>Head Doctor Override</button>
         </>}
       </article>)}
     </section>
     <section className="panel pad stack">
       <h2>Admitted patients <span className="badge">{patients.length}</span></h2>
       <p className="small">Showing {cat} only. Select another service above to manage its admissions.</p>
       {!patients.length&&<p>No occupied beds in this service.</p>}
       {patients.map(p=><div key={p.id} className="patient between">
         <div><b>{p.source} · {ref(p.case||p.id)}</b><small>{p.admitted?stamp(p.admitted):"Present when the exercise began"}</small></div>
         <button className="plain" disabled={busy} aria-label={"Discharge Patient "+ref(p.case||p.id)} onClick={()=>{
           if(window.confirm("Discharge "+ref(p.case||p.id)+" and release one "+cat+" bed?"))
             void send({action:"discharge",category:cat,id:p.id,expected_version:b.version})
         }}><LogOut/>Discharge Patient</button>
       </div>)}
     </section>
   </div>
   <dialog ref={dialog} onCancel={close} aria-label="Head Doctor Override">
    {target&&<form className="stack" onSubmit={async e=>{
      e.preventDefault()
      if(!dest||!reason.trim()||!row||row.version!==target.version||(late&&!stabilized))return
      const response=send({action:"override",...version(target),backup:dest,reason:reason.trim(),stabilized})
      close();await response
    }}>
     <div className="between"><h2>Head Doctor Override</h2><button type="button" aria-label="Close" onClick={close}><X/></button></div>
     <p>{unitName(target.unit)} · {target.category} · {ref(target.id)}</p>
     <p className="warning">Demo Head Doctor action. The original slot stays reserved until a backup slot is secured.</p>
     <label>Backup hospital<select required value={dest} onChange={e=>choose(e.target.value)}>
       <option value="">Choose a receiving hospital</option>
       {target.alternatives.map(k=><option key={k} value={k}>{site(catalog,k).name}</option>)}</select></label>
     <label>Clinical reason · fictional details only<textarea required rows={3} maxLength={400} value={reason} onChange={e=>note(e.target.value)}/></label>
     {late&&<label className="check"><input type="checkbox" checked={stabilized} onChange={e=>confirm(e.target.checked)}/>I confirm stabilization handover at the current gate and authorize onward transfer.</label>}
     {row?.version!==target.version&&<p className="warning">This case has changed. Reopen the latest arrival.</p>}
     <button className="danger" disabled={busy||!reason.trim()||!dest||row?.version!==target.version||(late&&!stabilized)}>Authorize priority transfer<ArrowRight/></button>
    </form>}
   </dialog>
 </div>
}
