"use client"
import dynamic from "next/dynamic"
import type {Case,Point,Site} from "@/lib/types"
export interface Van {unit:string;position:Point;eta?:number}
export type MapProps={pickup?:Point;sites:Site[];destination?:string;vans:Van[];journeys:Case[];now:number;overview?:boolean}
const Map=dynamic(()=>import("./KarachiMap"),{ssr:false,loading:()=> <div className="mapLoading">Opening Karachi map…</div>})
export default function MapPanel(props:MapProps){return <div className="mapWrap"><Map {...props}/></div>}
