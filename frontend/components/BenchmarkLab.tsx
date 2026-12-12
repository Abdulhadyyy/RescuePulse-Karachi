"use client";
import { useEffect, useState } from "react";
import { ChartNoAxesCombined, RefreshCw, Download } from "lucide-react";
import { api } from "@/lib/api";
import type { Report } from "@/lib/types";

const names:Record<string,string>={astar:"A*",dijkstra:"Dijkstra",bfs:"BFS"};
const fmt=(n?:number|null)=>typeof n==="number" ? n.toFixed(2) : "—";

function Results({report}:{report:Report}) {
  const [category,setCategory]=useState("");
  const [method,setMethod]=useState("");
  const [errors,setErrors]=useState(false);
  const [page,setPage]=useState(0);
  const {metadata,rows,summary,failures}=report;
  const fleet=report.fleet?.result;
  const cases=rows.filter(r=>(!category||r.category===category)&&(!method||r.algorithm===method)&&(!errors||!r.valid));
  const pages=Math.max(1,Math.ceil(cases.length/10));
  function download(){
    const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}));
    const a=document.createElement("a");a.href=url;a.download="benchmark.json";a.click();
    setTimeout(()=>URL.revokeObjectURL(url),2000);
  }
  return <div className="space-y-5">
    <div className="flex flex-wrap items-center gap-3">
      <span className="badge">Seed {metadata.seed}</span><b>{metadata.case_count} cases · {metadata.snapshot_count} snapshots · {rows.length} runs</b>
      <button className="plain ml-auto" onClick={download}><Download/>JSON</button>
    </div>
    <p className={"notice "+(failures.length||report.weighted_mismatches?"warn":"")}>
      A* / Dijkstra mismatches · {report.weighted_mismatches??"—"} &nbsp; | &nbsp;
      BFS cost differences · {report.bfs_cost_differences??"—"} &nbsp; | &nbsp; Validation failures · {failures.length}
    </p>
    {!!failures.length && <details><summary>Inspect failures</summary>
      {failures.map((f,i)=><p key={i}>Case {f.case_id} · {f.phase} · {f.algorithm} · {f.error}</p>)}
    </details>}
    <div className="scroll"><table>
      <caption>Search performance across fixture snapshots</caption>
      <thead><tr>{["Algorithm","Routes found","Mean cost (min)","Mean expanded","Median search (µs)","Median prep (µs)","Mean peak queue","Max queue"].map(k=><th key={k}>{k}</th>)}</tr></thead>
      <tbody>{Object.entries(summary).map(([k,x])=><tr key={k}>
        <th>{names[k]||k}</th><td>{x.successful_routes} / {x.snapshots}</td>
        <td>{fmt(x.mean_cost_min)}</td><td>{fmt(x.mean_expanded)}</td><td>{fmt(x.median_search_us)}</td>
        <td>{fmt(x.median_preprocessing_us)}</td><td>{fmt(x.mean_peak_queue)}</td><td>{x.maximum_peak_queue}</td>
      </tr>)}</tbody>
    </table></div>
    <p className="small">A* and Dijkstra minimize travel time to eligible gates. BFS minimizes hops. Mean cost uses successful routes. Expected unreachable outcomes can be valid. Search timing excludes preprocessing.</p>
    <div className="flex flex-wrap items-end gap-3">
      <label>Scenario<select value={category} onChange={e=>{setCategory(e.target.value);setPage(0)}}>
        <option value="">All cases</option>{Array.from(new Set(rows.map(r=>r.category))).map(k=><option key={k} value={k}>{k.replaceAll("_"," ")}</option>)}</select></label>
      <label>Algorithm<select value={method} onChange={e=>{setMethod(e.target.value);setPage(0)}}>
        <option value="">All methods</option>{Object.keys(summary).map(k=><option key={k} value={k}>{names[k]||k}</option>)}</select></label>
      <button className="plain" aria-pressed={errors} onClick={()=>{setErrors(!errors);setPage(0)}}>Failures only</button>
    </div>
    <div className="scroll"><table>
      <caption>Individual runs · {cases.length} matches</caption>
      <thead><tr>{["Case / phase","Method","Result","Min","Hops","Expanded","Peak","Search µs","Prep µs","Heuristic","Path"].map(h=><th key={h}>{h}</th>)}</tr></thead>
      <tbody>{cases.slice(page*10,page*10+10).map(r=><tr key={[r.case_id,r.phase,r.algorithm].join("-")}>
        <th title={r.description}>{r.case_id} · {r.phase}</th><td>{names[r.algorithm]||r.algorithm}</td>
        <td>{r.valid?r.status:"FAILED"}</td><td>{fmt(r.cost_min)}</td><td>{r.hops??"—"}</td>
        <td>{r.expanded}</td><td>{r.peak_queue}</td><td>{fmt(r.median_search_us)}</td>
        <td>{fmt(r.preprocessing_ns/1000)}</td><td>{r.heuristic_mode}</td><td>{r.path.join(" → ")||"—"}</td>
      </tr>)}</tbody>
    </table></div>
    <div className="flex justify-between items-center gap-2">
      <button className="plain" disabled={!page} onClick={()=>setPage(page-1)}>Previous</button>
      <span>{page+1} / {pages}</span><button className="plain" disabled={page+1>=pages} onClick={()=>setPage(page+1)}>Next</button>
    </div>
    {fleet && <><h3>Standby optimization · Random-restart hill climbing</h3>
      <p className="small">{fleet.restarts} restarts · {fleet.evaluated_states} states evaluated · relocation cost in equivalent minutes</p>
      <div className="scroll"><table><caption>Demand-weighted pickup performance</caption>
        <thead><tr>{["Deployment","Mean min","P95 min","Worst zone min","Penalty min","Objective","Posts"].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{(["baseline","optimized"] as const).map(k=>{
          const v=fleet[k];
          return <tr key={k}><th>{k}</th><td>{fmt(v.mean_eta)}</td><td>{fmt(v.p95_eta)}</td>
            <td>{fmt(v.worst_zone_eta)}</td><td>{fmt(v.relocation_penalty)}</td><td>{fmt(v.objective)}</td>
            <td>{Object.entries(k==="baseline"?fleet.baseline_assignment:fleet.best_assignment).map(([c,n])=>c+" → "+n).join(" · ")}</td></tr>
        })}</tbody>
      </table></div></>}
  </div>
}

export default function BenchmarkLab({token}:{token:string}){
  const [run,setRun]=useState(0);
  const [report,setReport]=useState<Report|null>(null);
  const [error,setError]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    const s=controller.signal;
    api.benchmarks(s,token).then(r=>{
      if(!Array.isArray(r.rows)||!r.metadata||!r.summary||!Array.isArray(r.failures)) throw Error();
      if(!s.aborted) setReport(r);
    }).catch(()=>{if(!s.aborted)setError(true)});
    return ()=>controller.abort();
  },[run,token]);
  return <section id="lab" className="panel pad space-y-4 scroll-mt-4">
    <div className="flex justify-between items-center flex-wrap gap-3">
      <div><p className="eyebrow">Experiment results</p><h2><ChartNoAxesCombined/>AI Benchmark Lab</h2></div>
      <button className="plain" onClick={()=>{setReport(null);setError(false);setRun(n=>n+1)}}><RefreshCw/>Refresh report</button>
    </div>
    <h3>Capacity-Constrained Single-Objective A* Search</h3>
    {error?<p className="notice warn">Benchmark service unavailable. Check the API connection and refresh.</p>:
      !report?<p role="status">Loading benchmark report…</p>:report.rows.length?<Results report={report}/>:
        <div className="rowbox space-y-2"><b>No benchmark results yet</b>
          <p>Run this in the backend directory, then refresh the report.</p>
          <pre>python benchmark.py --seed 2540000 --cases 50 --out reports</pre>
        </div>}
  </section>
}
