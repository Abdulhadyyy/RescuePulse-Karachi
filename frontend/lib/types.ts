export type Role="citizen"|"driver"|"hospital"|"command"
export const labels:Record<Role,string>={citizen:"Citizen / Patient",driver:"Ambulance Driver",hospital:"Hospital ER",command:"1122 Command & Analytics"}
export type Session={role:Role;scope:string;token:string}
export type Point=[number,number]
export type Site={id:string;name:string;area:string;lat:number;lon:number}
export type Place=Omit<Site,"area">
export interface Catalog{sites:Site[];places:Place[];categories:string[];units:string[]}
export type Choice={id:string;free:number;eta:number|null}
export type Nearby={unit:string;eta:number;position:Point}
export type Stage="Searching"|"Needs attention"|"To pickup"|"At pickup"|"To hospital"|"At gate"|"Reset"|"Admitted"
export type Incoming={id:string;version:number;status:Stage;category:string;hospital:string;unit:string|null;auto:boolean;
  lock:"Soft"|"Hard"|null;priority:number|null;minutes:number;since:number;due:number|null}
export type Case=Incoming & {created:number;expires:number|null;pickup:string;pickupName:string;path:Point[]}
export type Timeline=Case & {samples:{time:number;stage:Stage;place:string;lat:number;lon:number;remaining:number}[];events:{time:number;text:string}[];legs:{time:number;leg:string;minutes:number;path:string[];algorithm:string;expanded:number;peak:number;heuristic:string}[];
  original:string;candidates:Nearby[];choices:Choice[];overrides:{origin:string;destination:string;reason:string;time:number}[]}
export type Bed={total:number;reserved:number;available:number;occupied:number;version:number}
export type Patient={id:string;source:string;admitted:number;category:string;case:string|null}
export type Base={now:number;scope:string;revision:number}
export type CitizenState=Base & {role:"citizen";case:Case|null;nearby:Nearby[];choices:Choice[];category:string;pickup:string}
export type DriverState=Base & {role:"driver";case:Case|null;offers:Case[];post:Point}
export type HospitalState=Base & {role:"hospital";beds:Record<string,Bed>;patients:Patient[];incoming:(Incoming & {alternatives:string[];late:boolean})[]}
export type CommandState=Base & {role:"command";active:Timeline[];history:Timeline[];stats:{dispatched:number;admitted:number;overrides:number};
  units:{unit:string;post:Point}[];inventory:Record<string,Record<string,Bed>>;arrivals:Record<string,number>;walkins:{time:number;hospital:string;category:string;id:string;discharged?:number}[]}
export type State=CitizenState|DriverState|HospitalState|CommandState
export type Intent={action:"sos"|"cancel"|"retry"|"accept"|"reach_pickup"|"board"|"gate"|"admit"|"override"|"walk"|"discharge"|"reset"|"clear";
 expected_version:number;id?:string;category?:string;auto?:boolean;hospital?:string;pickup?:string;backup?:string;stabilized?:boolean;reason?:string;confirmation?:string}
export type Common={catalog:Catalog;busy:boolean;now:number;send:(action:Intent)=>Promise<boolean>}
export function site(c:Catalog,id:string){return c.sites.find(h=>h.id===id)!}
export function unitName(u:string|null){return u?"Ambulance "+u:"Awaiting crew"}
export function stamp(t:number){return new Date(t*1000).toLocaleString("en-GB",{timeZone:"Asia/Karachi",day:"numeric",month:"short",hour:"2-digit",minute:"2-digit",second:"2-digit"})}
export const mins=(m:number|null)=>m===null?"Unavailable":m===0?"Here":m<1?"<1 min":Math.round(m)+" min"
export const ref=(s:string)=>"#"+s.slice(0,6).toUpperCase()
export const version=(r:{id:string;version:number})=>({id:r.id,expected_version:r.version})
export const remaining=(t:number|null,now:number)=>Math.max(0,Math.ceil((t??now)-now))
export const progress=(c:Incoming,now:number)=>c.status==="At pickup"||c.status==="At gate"||c.status==="Admitted"?1:
 c.auto&&c.due?Math.max(0,Math.min(1,(now-c.since)/(c.due-c.since))):0
export const eta=(c:Incoming,now:number)=>mins(c.minutes*(1-progress(c,now)))
export const instructions:Record<Stage,string>={
 Searching:"Finding a nearby ambulance","Needs attention":"No confirmed assignment","To pickup":"Ambulance on the way",
 "At pickup":"Ambulance at pickup","To hospital":"Travelling to hospital","At gate":"At the hospital entrance",Admitted:"Admission confirmed",Reset:"Exercise closed"}

interface Search {
  status:"OPTIMAL"|"NO_ROUTE"|"NO_ELIGIBLE_GOAL"|"INVALID_INPUT";
  goal:string|null; path:string[]; cost_min:number|null; expanded:number;
  peak_queue:number; hops:number|null; heuristic_mode:string;
}
export interface CaseRow extends Search {
  algorithm:string; case_id:number; category:string; phase:string; description:string;
  start:string; eligible_goals:string[]; preprocessing_ns:number; median_search_us:number;
  same_weighted_cost:boolean; valid:boolean; errors:string[];
}
interface Summary {
  snapshots:number; successful_routes:number; mean_cost_min:number|null; mean_expanded:number;
  mean_peak_queue:number; maximum_peak_queue:number; median_search_us:number;
  median_preprocessing_us:number; valid_rows:number; weighted_cost_matches:number;
}
interface Metrics {
  mean_eta:number; p95_eta:number; worst_zone_eta:number; relocation_penalty:number; objective:number;
}
interface Fleet {
  baseline:Metrics; optimized:Metrics; baseline_assignment:Record<string,string>;
  best_assignment:Record<string,string>; restarts:number; iterations:number; evaluated_states:number;
}
export interface Report {
  status?:string;
  metadata:{case_count?:number; snapshot_count?:number; seed?:number; generated_at?:string};
  rows:CaseRow[]; summary:Record<string,Summary>;
  failures:{case_id:number;phase:string;algorithm:string;error:string}[];
  weighted_mismatches?:number; bfs_cost_differences?:number; fleet:{result?:Fleet};
}

