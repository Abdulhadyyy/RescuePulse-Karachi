"""Seeded RescuePulse routing experiments on synthetic Karachi data."""
import argparse
import csv
import hashlib
import json
import math
import platform
import random
import statistics as stats
import time
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ai_core import (DEFAULT_SEED, PROBLEM_LABEL, SearchStatus, eligible_hospital_goals,
                     path_cost, prepare_search, run_prepared, steepest_ascent_restarts)
from dsa_core import Availability, DirectedGraph, GraphSnapshot, Service, load_graph

BASE_DIR = Path(__file__).resolve().parent
DATA_PATH = BASE_DIR / "data" / "benchmark_fixture.json"
SIMULATION_TIME = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
ALGORITHMS = ("bfs", "dijkstra", "astar")
CATEGORIES = ("NORMAL", "HEAVY_CLOSURES", "CHANGING_AVAILABILITY", "EQUAL_COST", "UNREACHABLE")
REQUIRED_SERVICE = "TRAUMA_ICU"


@dataclass(frozen=True)
class BenchmarkSnapshot:
    case_id: int
    category: str
    phase: str
    graph: GraphSnapshot
    start: str
    goals: tuple
    description: str


@dataclass(frozen=True)
class Timing:
    preprocessing_ns: float
    search_ns: float


def load_fixture():
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def build_services(fixture):
    return tuple(Service(h["hospital_id"], h["service"], h["staffed_slots"],
                         SIMULATION_TIME, Availability.AVAILABLE, 1)
                 for h in fixture["hospitals"])


def generate_cases(seed=DEFAULT_SEED, cases=50):
    if type(seed) is not int or type(cases) is not int or cases <= 0 or cases % 5:
        raise ValueError("Use integer seed and positive multiple of five cases")
    rng = random.Random(seed)
    data = load_fixture()
    base = load_graph(DATA_PATH).snapshot()
    services = build_services(data)
    sites = {s.hospital_id: s for s in services}
    a, b = sites["ER_A"], sites["ER_B"]
    junctions = sorted(k for k, n in base.nodes.items() if n.er_gate is None)
    result = []
    count = cases // 5
    for group, category in enumerate(CATEGORIES):
        for i in range(count):
            ident = group * count + i + 1
            start = rng.choice(junctions)
            graph = DirectedGraph()
            for u in sorted(base.nodes):
                graph.add_node(u, *base.nodes[u])
            variants = [("single", services, SIMULATION_TIME)]
            description = "Normal synthetic traffic"
            if category == "EQUAL_COST":
                start, left, right = rng.sample(junctions, 3)
                x, y = rng.randint(6, 10), rng.randint(6, 10)
                for u, v, w in [(start,left,x),(left,"GA",y),(start,right,y),
                                (right,"GA",x),(start,"GA",x+y+5)]:
                    graph.add_edge(u, v, w)
                description = f"Two routes tie at {x+y} minutes"
                variants = [("single", (a,), SIMULATION_TIME)]
            else:
                blocked = set()
                multiplier = 1.0
                if category == "HEAVY_CLOSURES":
                    gate = ("GA", "GB")[i % 2]
                    blocked.add(gate)
                    multiplier = data["traffic_multiplier"] * data["wet_weather_multiplier"]
                    description = f"Heavy traffic, inbound {gate} closed"
                elif category == "UNREACHABLE":
                    blocked.update(("GA", "GB"))
                    description = "Both inbound gates blocked"
                elif category == "CHANGING_AVAILABILITY":
                    later = SIMULATION_TIME + timedelta(seconds=121)
                    variants = [
                        ("before", (a, replace(b, staffed_slots=0)), SIMULATION_TIME),
                        ("after", (replace(a, staffed_slots=0, version=2), replace(b, last_report_at=later, version=2)), later)]
                    description = "ER_A fills its last slot and ER_B releases one"
                for u in sorted(base.nodes):
                    for e in base.neighbors(u):
                        factor = rng.choice((1, 1.05, 1.10, 1.15, 1.20))
                        graph.add_edge(u, e.destination, round(e.minutes*factor*multiplier, 6),
                                       closed=e.destination in blocked)
            snapshot = graph.snapshot()
            for phase, reports, now in variants:
                goals = eligible_hospital_goals(snapshot, reports, REQUIRED_SERVICE, now)
                result.append(BenchmarkSnapshot(ident, category, phase, snapshot,
                                                start, tuple(sorted(goals)), description))
    return result


def snapshot_fingerprint(case):
    g = case.graph
    payload = [case.case_id, case.category, case.phase, case.start, case.goals,
               [(u, g.nodes[u], g.neighbors(u)) for u in sorted(g.nodes)]]
    return hashlib.sha256(json.dumps(payload, allow_nan=False).encode()).hexdigest()


def measure_search(case, algorithm, *, repeats=15, warmups=3):
    """Warm medians exclude fixture construction, eligibility filtering and I/O."""
    if repeats < 1 or warmups < 0:
        raise ValueError("Invalid repetition counts")
    prep, search = [], []
    previous = None
    for i in range(warmups + repeats):
        start = time.perf_counter_ns()
        problem = prepare_search(case.graph, case.start, case.goals, algorithm)
        middle = time.perf_counter_ns()
        result = run_prepared(problem)
        end = time.perf_counter_ns()
        if previous is not None and result != previous:
            raise RuntimeError("Non-deterministic route")
        previous = result
        if i >= warmups:
            prep.append(middle-start)
            search.append(end-middle)
    return previous, Timing(stats.median(prep), stats.median(search))


def weighted_results_agree(first, second):
    if first.status != second.status or first.status == SearchStatus.INVALID_INPUT:
        return False
    if first.status != SearchStatus.OPTIMAL:
        return first.cost_min is None and second.cost_min is None
    return (first.cost_min is not None and second.cost_min is not None
            and math.isclose(first.cost_min, second.cost_min, abs_tol=1e-9))


def validate_result(case, result):
    expected = "NO_ROUTE" if case.category == "UNREACHABLE" else "OPTIMAL"
    if result.status != expected:
        return [f"Expected {expected}, got {result.status}"]
    if expected == "NO_ROUTE":
        return [] if (result.goal, result.path, result.cost_min, result.hops) == (
            None, (), None, None) else ["Unexpected data on failed route"]
    route = result.path
    if not route or route[0] != case.start or route[-1] != result.goal or result.goal not in case.goals:
        return ["Incorrect route endpoints"]
    if len(route) != len(set(route)) or result.hops != len(route)-1:
        return ["Cycle or inconsistent hop count"]
    try:
        if not math.isclose(path_cost(case.graph, route), result.cost_min, abs_tol=1e-9):
            return ["Incorrect path cost"]
    except (ValueError, KeyError, TypeError, OverflowError):
        return ["Invalid directed path"]
    return []


def build_summary(rows):
    summary = {}
    for name in ALGORITHMS:
        data = [r for r in rows if r["algorithm"] == name]
        successes = [r for r in data if r["status"] == "OPTIMAL"]
        summary[name] = {
            "snapshots": len(data), "successful_routes": len(successes),
            "status_counts": dict(Counter(r["status"] for r in data)),
            "heuristic_modes": dict(Counter(r["heuristic_mode"] for r in data)),
            "mean_cost_min": stats.fmean(r["cost_min"] for r in successes) if successes else None,
            "mean_expanded": stats.fmean(r["expanded"] for r in data),
            "mean_peak_queue": stats.fmean(r["peak_queue"] for r in data),
            "maximum_peak_queue": max(r["peak_queue"] for r in data),
            "median_search_us": stats.median(r["median_search_us"] for r in data),
            "median_preprocessing_us": stats.median(r["preprocessing_ns"]/1000 for r in data),
            "valid_rows": sum(r["valid"] for r in data),
            "weighted_cost_matches": sum(r["same_weighted_cost"] for r in successes)}
    return summary


def run_fleet_experiment(seed):
    posts = ["J01","J03","J05","J08","J10","J12","J14","J17","J19"]
    demand = dict(zip(["J02"] + posts[1:], [12,18,8,21,10,15,9,17,11]))
    penalties = dict(fuel_litres_per_minute=0.08, fuel_minutes_per_litre=0.5,
                     staff_penalty_per_minute=0.05)
    result = steepest_ascent_restarts(load_graph(DATA_PATH), load_fixture()["crews"],
                                       posts, demand, seed=seed, **penalties)
    return dict(description="Synthetic demand and illustrative penalties",
                allowed_posts=posts, demand=demand, result=asdict(result), **penalties)


def run_benchmark(seed=DEFAULT_SEED, cases=50, repeats=15, warmups=3):
    snapshots = generate_cases(seed, cases)
    rows, failures = [], []
    mismatches = differences = 0
    for case in snapshots:
        offset = case.case_id % 3
        runs = {name: measure_search(case, name, repeats=repeats, warmups=warmups)
                for name in ALGORITHMS[offset:] + ALGORITHMS[:offset]}
        baseline = runs["dijkstra"][0]
        for name in ALGORITHMS:
            result, timing = runs[name]
            errors = validate_result(case, result)
            agrees = weighted_results_agree(result, baseline)
            if name == "astar" and not agrees:
                mismatches += 1
                errors.append("A* and Dijkstra disagree")
            if name == "bfs" and result.status == baseline.status == "OPTIMAL" and not agrees:
                differences += 1
            for error in errors:
                failures.append(dict(case_id=case.case_id, phase=case.phase,
                                     algorithm=name, error=error))
            row = asdict(result)
            row.update(status=result.status.value, path=list(result.path), case_id=case.case_id,
                       category=case.category, phase=case.phase, description=case.description,
                       snapshot_sha256=snapshot_fingerprint(case), algorithm=name,
                       objective="MINIMUM_HOPS" if name=="bfs" else "MINIMUM_TRAVEL_TIME",
                       start=case.start, eligible_goals=list(case.goals),
                       preprocessing_ns=timing.preprocessing_ns, median_search_ns=timing.search_ns,
                       median_search_us=timing.search_ns/1000, same_weighted_cost=agrees,
                       valid=not errors, errors=errors)
            rows.append(row)
    metadata = dict(project="RescuePulse Karachi", problem=PROBLEM_LABEL, seed=seed,
                    requested_cases=cases, case_count=cases, snapshot_count=len(snapshots),
                    row_count=len(rows), warmups=warmups, repeats=repeats,
                    python_version=platform.python_version(), platform=platform.platform(),
                    processor=platform.processor(), clock="time.perf_counter_ns",
                    simulation_time=SIMULATION_TIME.isoformat(), synthetic=True,
                    generated_at=datetime.now(timezone.utc).isoformat(),
                    fixture_sha256=hashlib.sha256(DATA_PATH.read_bytes()).hexdigest(),
                    search_includes_preprocessing=False,
                    expanded_definition="Examined nodes including goal",
                    peak_queue_definition="Maximum live frontier items")
    return dict(metadata=metadata, summary=build_summary(rows), rows=rows,
                weighted_mismatches=mismatches, bfs_cost_differences=differences,
                failures=failures, fleet=run_fleet_experiment(seed))


def write_csv(report, path):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(report["rows"][0]))
        writer.writeheader()
        for row in report["rows"]:
            writer.writerow({k: json.dumps(v) if isinstance(v, list) else v for k,v in row.items()})


def write_json(report, path):
    path.write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def write_markdown(report, path):
    m = report["metadata"]
    lines = ["# RescuePulse Karachi", "", PROBLEM_LABEL, "",
             f"Synthetic cases {m['case_count']} | Snapshots {m['snapshot_count']} | Seed {m['seed']}",
             f"Python {m['python_version']} | {m['platform']} | {m['generated_at']}",
             f"Warmups {m['warmups']} | Timed runs {m['repeats']}", "",
             "## Algorithm comparison", "",
             "|Method|Mean min|Mean expanded|Search µs|Prep µs|Mean peak|No route|",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for name, s in report["summary"].items():
        cost = s["mean_cost_min"]
        lines.append(f"|{name}|{round(cost,3) if cost is not None else '-'}|"
                     f"{s['mean_expanded']:.2f}|{s['median_search_us']:.3f}|"
                     f"{s['median_preprocessing_us']:.3f}|{s['mean_peak_queue']:.2f}|"
                     f"{s['status_counts'].get('NO_ROUTE', 0)}|")
    fleet = report["fleet"]["result"]
    lines += ["", "Cost averages cover successful routes. BFS minimizes hops. "
              "Search and preparation times are separate medians.",
              "", f"Weighted mismatches {report['weighted_mismatches']} | "
              f"BFS cost differences {report['bfs_cost_differences']}",
              "", "## Fleet standby optimization", "", "|Metric|Baseline|Optimized|", "|---|---:|---:|"]
    for key, value in fleet["baseline"].items():
        lines.append(f"|{key}|{value:.3f}|{fleet['optimized'][key]:.3f}|")
    lines += ["", f"Fixed posts {fleet['baseline_assignment']}", "",
              f"Best posts {fleet['best_assignment']}", "", "## Detailed case results", "",
              "|ID|Phase|Category|Method|Status|Gate|Minutes|Hops|Expanded|Peak|Search µs|",
              "|---:|---|---|---|---|---|---:|---:|---:|---:|---:|"]
    for r in report["rows"]:
        fields = ("case_id","phase","category","algorithm","status","goal","cost_min",
                  "hops","expanded","peak_queue","median_search_us")
        lines.append("|"+"|".join(str(r[k]) if r[k] is not None else "-" for k in fields)+"|")
    lines += ["", "## Validation failures", "", *[str(f) for f in report["failures"] or ["None"]]]
    path.write_text("\n".join(lines)+"\n", encoding="utf-8")


def write_reports(report, output_directory):
    out = Path(output_directory)
    out.mkdir(parents=True, exist_ok=True)
    write_csv(report, out/"benchmark.csv")
    write_json(report, out/"benchmark.json")
    write_markdown(report, out/"benchmark.md")


def main(argv=None):
    parser = argparse.ArgumentParser(description=PROBLEM_LABEL)
    parser.add_argument("--out", type=Path, default=BASE_DIR/"reports")
    for flag, default in [("seed", DEFAULT_SEED), ("cases", 50), ("repeats", 15), ("warmups", 3)]:
        parser.add_argument("--"+flag, type=int, default=default)
    args = parser.parse_args(argv)
    if args.cases <= 0 or args.cases % 5 or args.repeats < 1 or args.warmups < 0:
        parser.error("Use a positive multiple of five cases, positive repeats and nonnegative warmups")
    report = run_benchmark(args.seed, args.cases, args.repeats, args.warmups)
    write_reports(report, args.out)
    print(json.dumps(report["summary"], indent=2))
    print("Weighted mismatches:", report["weighted_mismatches"])
    print("Validation failures:", len(report["failures"]))
    print("Reports:", args.out.resolve())
    return int(bool(report["weighted_mismatches"] or report["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())

