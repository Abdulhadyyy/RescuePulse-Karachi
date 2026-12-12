"use client"
import {useCallback,useEffect,useRef,useState} from "react"
import {Activity,Ambulance,Building2,ChevronDown,Check,HeartPulse,Info,LockKeyhole,Phone,Radio,RefreshCw,ShieldCheck,X} from "lucide-react"
import {api,Failure,request} from "@/lib/api"
import {labels,type Session,type Role,type State,type Catalog,type Intent} from "@/lib/types"
import Citizen from "@/components/Citizen"
import Driver from "@/components/Driver"
import Desk from "@/components/Desk"
import Command from "@/components/Command"

const guest:Session={role:"citizen",scope:"",token:""}
const icons={citizen:HeartPulse,driver:Ambulance,hospital:Building2,command:Radio}
type ScopedRole="driver"|"hospital"
type Target={role:ScopedRole|"command";scope:string;title:string}

function LockedList({role,catalog,select}:{role:ScopedRole;catalog:Catalog;select:(target:Target)=>void}){
 const Icon=icons[role]
 const units=role==="driver"
 const items=units?catalog.units.map(id=>({id,name:"Ambulance "+id,area:""})):catalog.sites
 return <section className="panel lockPanel stack">
   <div><p className="eyebrow">{labels[role]}</p><h1>{units?"Select an ambulance":"Select a hospital"}</h1></div>
   <div className="lockedList">
    {items.map(item=><button key={item.id} onClick={()=>select({role,scope:item.id,title:item.name})}>
      <span className="medIcon"><Icon/></span>
      <span><b>{item.name}</b>{item.area&&<small>{item.area}</small>}</span>
      <span className="lockedBadge"><LockKeyhole/>Locked</span>
    </button>)}
   </div>
 </section>
}

function Pin({role,scope,title,close,enter}:Target&{close:()=>void;enter:(s:Session)=>void}){
 const ref=useRef<HTMLDialogElement>(null)
 const [value,setValue]=useState(""),[error,err]=useState(""),[busy,wait]=useState(false)
 const controller=useRef<AbortController|null>(null)
 useEffect(()=>{const d=ref.current;d?.showModal();return ()=>{controller.current?.abort();d?.close()}},[])
 return <dialog ref={ref} onCancel={close} aria-labelledby="unlock">
  <form className="stack" autoComplete="off" onSubmit={async e=>{
   e.preventDefault()
   if(busy||value.length!==4)return
   const c=new AbortController();controller.current=c;wait(true);err("")
   try{
    const s=await request<Session>("/api/login","",{role,pin:value,scope},undefined,c.signal)
    if(c.signal.aborted){api.logout(s);return}
    if(s.role!==role||s.scope!==scope){api.logout(s);throw new Failure(403,"Please select your workspace again.")}
    enter(s)
   }catch(ex){if(!c.signal.aborted){err(ex instanceof Failure?ex.message:"Cannot reach the server.");setValue("");wait(false)}}
  }}>
    <div className="between"><span className="medIcon"><LockKeyhole/></span><button type="button" aria-label="Close PIN" onClick={close}><X/></button></div>
    <div><h2 id="unlock">{title}</h2><label htmlFor="pinEntry">Enter PIN</label></div>
    <input id="pinEntry" autoFocus autoComplete="off" className="pinInput" type="password" inputMode="numeric" maxLength={4}
      value={value} onChange={e=>setValue(e.target.value.replace(/[^0-9]/g,""))}/>
    {error&&<p role="alert" className="warning">{error}</p>}
    <button disabled={value.length!==4||busy} className="primary">{busy?"Checking…":"Unlock workspace"}</button>
  </form>
 </dialog>
}
const friendly=(e:unknown)=>e instanceof Failure?e.message:"Connection lost. Check the local API and retry."
type Pending={action:Intent;key:string}
export default function Page(){
 const [s,setSession]=useState(guest),[menu,setMenu]=useState(false),[pin,setPin]=useState<Target|null>(null)
 const [locked,setLocked]=useState<ScopedRole|null>(null)
 const [catalog,setCatalog]=useState<Catalog|null>(null),[view,setView]=useState<State|null>(null)
 const [pickup,setPickup]=useState("0"),[category,choose]=useState("Trauma ICU"),[auto,mode]=useState(true)
 const [fault,setFault]=useState(""),[problem,setProblem]=useState(""),[retry,setRetry]=useState<Pending|null>(null)
 const [busy,setBusy]=useState(false),[reload,reconnect]=useState(0)
 const [now,setNow]=useState(0),offset=useRef(0)
 const reading=useRef<AbortController|null>(null),writing=useRef(false)
 const menuRef=useRef<HTMLDivElement>(null)
 const roleShown=locked??s.role
 const RoleIcon=icons[roleShown]
 const change=useCallback((next:Session)=>{
   reading.current?.abort();reading.current=null
   setSession(next);setView(null);setMenu(false);setPin(null);setRetry(null);setFault("");setProblem("")
   window.scrollTo(0,0)
 },[])
 function enter(next:Session,selectRole:ScopedRole|null=null){
   api.logout(s)
   setLocked(selectRole)
   change({...next})
 }
 function chooseRole(role:Role){
   setMenu(false)
   if(role===roleShown)return
   if(role==="command"){
     setPin({role,scope:"",title:labels.command})
   }else enter(guest,role==="citizen"?null:role)
 }
 const refresh=useCallback(async()=>{
   if(reading.current)return
   const c=new AbortController();reading.current=c
   try{
     const params=new URLSearchParams({pickup,category})
     const v=await request<State>("/api/state?"+params,s,undefined,undefined,c.signal)
     if(c.signal.aborted)return
     if(v.role!==s.role||v.scope!==s.scope)throw new Failure(401,"This session has changed.")
     offset.current=v.now-Date.now()/1000
     setNow(v.now);setView(v);setFault("")
   }catch(e){
     if(c.signal.aborted)return
     if(e instanceof Failure&&e.status===401&&s.token){change(guest);setProblem("Session ended. Select a role to sign in again.")}
     else setFault(friendly(e))
   }finally{if(reading.current===c)reading.current=null}
 },[s,pickup,category,change])
 useEffect(()=>{
   const c=new AbortController()
   request<Catalog>("/api/catalog","",undefined,undefined,c.signal).then(v=>{if(!c.signal.aborted)setCatalog(v)}).catch(()=>{if(!c.signal.aborted)setFault("Cannot load the Karachi network.")})
   return ()=>c.abort()
 },[reload])
 useEffect(()=>{
   const close=(e:Event)=>{if(!menuRef.current?.contains(e.target as Node))setMenu(false)}
   const key=(e:KeyboardEvent)=>{if(e.key==="Escape")setMenu(false)}
   document.addEventListener("pointerdown",close);document.addEventListener("keydown",key)
   const t=setInterval(()=>setNow(Date.now()/1000+offset.current),350)
   return ()=>{clearInterval(t);document.removeEventListener("pointerdown",close);document.removeEventListener("keydown",key)}
 },[])
 useEffect(()=>{
   void refresh()
   const t=setInterval(()=>{if(!writing.current&&!document.hidden)void refresh()},1400)
   const visible=()=>{if(!document.hidden&&!writing.current)void refresh()}
   document.addEventListener("visibilitychange",visible)
   return ()=>{clearInterval(t);document.removeEventListener("visibilitychange",visible);reading.current?.abort();reading.current=null}
 },[refresh,reload])
 async function send(action:Intent,previous?:string){
   if(writing.current||fault||(retry&&!previous))return false
   writing.current=true;setBusy(true);setProblem("");setRetry(null)
   reading.current?.abort();reading.current=null
   const key=previous||crypto.randomUUID()
   try{
     await request("/api/action",s,action,key)
     return true
   }catch(e){
     if(!(e instanceof Failure)||e.status>=500){setRetry({action,key});setProblem("Update unconfirmed. Check the latest state before retrying.")}
     else setProblem((e.status===409?"Update conflict. ":"")+friendly(e))
     return false
   }finally{
     await refresh();writing.current=false;setBusy(false)
   }
 }
 const open=view?.role==="citizen"&&view.case&&!["Admitted","Reset"].includes(view.case.status)?view.case:null
 const choosing=view?.role==="citizen"&&(view.pickup!==pickup||view.category!==category)
 const common=catalog?{catalog,now,send,busy:busy||!!fault||!!retry||choosing}:null
 const modeAuto=open?.auto??auto
 return <>
   <div className="simulation"><div className="shell between">
    <span><Info/>Academic simulation · Hospital capacity, ambulance locations and routes are fictional.</span>
    <a href="tel:1122"><Phone/>Real emergency? Call 1122</a>
   </div></div>
   <header><div className="shell mast">
     <div className="brand"><span className="logo"><Activity/></span><div>Rescue<span>Pulse</span><small>Karachi</small></div></div>
     <div className="controls">
       {roleShown==="citizen"&&<div className="modes" aria-label="Dispatch mode">
         {[true,false].map(a=><button key={String(a)} aria-pressed={modeAuto===a} disabled={!!open||busy} onClick={()=>mode(a)}>{a?"Auto Mode":"Manual Mode"}</button>)}
       </div>}
       <span role="status" className={"network "+(fault?"offline":catalog&&view?"ready":"waiting")}>
         {fault?"Disconnected":catalog&&view?"Live network":"Connecting"}
       </span>
       <div ref={menuRef} className="role">
         <button className="roleButton" disabled={busy} onClick={()=>setMenu(!menu)} aria-expanded={menu}>
          <RoleIcon/>{labels[roleShown]}<ChevronDown/></button>
         {menu&&<div className="roleOptions">
          <div className="eyebrow">Switch role</div>
          {(Object.keys(labels) as Role[]).map(role=>{
           const Icon=icons[role]
           return <button key={role} onClick={()=>chooseRole(role)}>
             <Icon/>{labels[role]}{role===roleShown?<Check/>:role!=="citizen"?<LockKeyhole/>:null}
           </button>
          })}
         </div>}
       </div>
     </div>
   </div></header>
   <main className="shell">
     {(fault||problem||!catalog)&&<div className="warning between" role="alert"><span>{fault||problem||"Connecting to the Karachi demo…"}</span>
       {(fault||!catalog)&&<button className="plain" onClick={()=>reconnect(x=>x+1)}>Reconnect</button>}
       {retry&&!fault&&<button className="plain" onClick={()=>void send(retry.action,retry.key)}>Retry safely</button>}
       {problem&&<button aria-label="Dismiss" onClick={()=>{setProblem("");setRetry(null)}}><X/></button>}
     </div>}
     {locked&&catalog&&<LockedList role={locked} catalog={catalog} select={setPin}/>}
     {!locked&&common&&view&&<>
       {view.role==="citizen"&&<Citizen {...common} view={view} pickup={pickup} category={category} auto={modeAuto} setPickup={setPickup} choose={choose}/>}
       {view.role==="driver"&&<Driver {...common} view={view} lock={()=>enter(guest,"driver")}/>}
       {view.role==="hospital"&&<Desk {...common} view={view} lock={()=>enter(guest,"hospital")}/>}
       {view.role==="command"&&<Command {...common} view={view} token={s.token}/>}
     </>}
     {!locked&&!view&&!fault&&<p className="loading"><RefreshCw/> Opening {labels[s.role]}…</p>}
     <footer><ShieldCheck/>Demo only · No real ambulance is dispatched · No deposit, gate code or access ban</footer>
   </main>
   {pin&&<Pin {...pin} close={()=>setPin(null)} enter={enter}/>}
 </>
}
