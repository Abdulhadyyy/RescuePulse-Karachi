import type {Report,Session} from "./types"
export const base=(process.env.NEXT_PUBLIC_API_BASE_URL||"http://127.0.0.1:8000").replace(/\/+$/,"")
export class Failure extends Error {constructor(public status:number,msg:string){super(msg)}}
let visit=""
function visitor(){
 if(!visit){
   try{visit=sessionStorage.getItem("rp-exercise")||crypto.randomUUID();sessionStorage.setItem("rp-exercise",visit)}
   catch{visit=crypto.randomUUID()}
 }
 return visit
}
export async function request<T>(path:string,auth:Session|string="",body?:unknown,key?:string,signal?:AbortSignal):Promise<T>{
 const token=typeof auth==="string"?auth:auth.token
 const headers:Record<string,string>={Accept:"application/json"}
 if(token)headers.Authorization="Bearer "+token
 else if(path.startsWith("/api/state")||path==="/api/action")headers["X-Visitor"]=visitor()
 if(typeof auth!=="string"&&auth.scope)headers["X-Scope"]=auth.scope
 if(body!==undefined)headers["Content-Type"]="application/json"
 if(key)headers["Idempotency-Key"]=key
 const controller=new AbortController()
 const abort=()=>controller.abort()
 if(signal?.aborted)abort()
 signal?.addEventListener("abort",abort,{once:true})
 const timer=setTimeout(abort,9000)
 try{
  const res=await fetch(base+path,{method:body===undefined?"GET":"POST",headers,cache:"no-store",
   redirect:"error",referrerPolicy:"no-referrer",signal:controller.signal,body:body===undefined?undefined:JSON.stringify(body)})
  const value=await res.json()
  if(!res.ok)throw new Failure(res.status,typeof value.detail==="string"?value.detail:"Check the selected details.")
  return value as T
 } finally{clearTimeout(timer);signal?.removeEventListener("abort",abort)}
}
export const api={
 benchmarks:(signal:AbortSignal,token:string)=>request<Report>("/api/benchmarks",token,undefined,undefined,signal),
 logout:(s:Session)=>s.token&&void request("/api/logout",s,{}).catch(()=>undefined)
}
