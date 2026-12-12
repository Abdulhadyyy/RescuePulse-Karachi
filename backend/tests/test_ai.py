"""RescuePulse routing, capacity, fleet and benchmark regression tests."""
import csv
import json
import math
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

from ai_core import (DEFAULT_SEED, astar, bfs, dijkstra, eligible_hospital_goals,
                     path_cost, prepare_search, route_to_eligible_hospital,
                     run_prepared, steepest_ascent_restarts)
from benchmark import (CATEGORIES, generate_cases, main, run_benchmark,
                       snapshot_fingerprint, validate_result, weighted_results_agree,
                       write_reports)
from dsa_core import Availability, DirectedGraph, Edge, Service, load_graph

DATA = Path(__file__).resolve().parents[1] / "data" / "benchmark_fixture.json"
NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
ALL = (astar, dijkstra, bfs)


def fixture(nodes, edges):
    g = DirectedGraph()
    for i, node in enumerate(nodes):
        g.add_node(node, 24.9, 67 + i*0.005)
    for row in edges:
        g.add_edge(*row)
    return g


def weighted_fixture():
    return fixture("SABG", [("S","G",12),("S","A",2),("A","B",2),("B","G",2)])


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.g = weighted_fixture()

    def test_weighted_shortest_path(self):
        for fn in (astar, dijkstra):
            r = fn(self.g, "S", {"G"})
            self.assertEqual((r.status, r.path, r.cost_min, r.hops), ("OPTIMAL", tuple("SABG"), 6, 3))

    def test_bfs_fewest_hops(self):
        r = bfs(self.g, "S", "G")
        self.assertEqual((r.path, r.cost_min, r.hops, r.heuristic_mode), (("S","G"),12,1,"BFS_HOPS"))

    def test_zero_baseline(self):
        self.assertEqual(dijkstra(self.g,"S","G").heuristic_mode, "ZERO_BASELINE")

    def test_start_is_goal(self):
        for fn in ALL:
            r = fn(self.g, "S", {"S","G"})
            self.assertEqual((r.path,r.cost_min,r.hops,r.expanded,r.peak_queue), (("S",),0,0,1,1))

    def test_empty_goals(self):
        for fn in ALL:
            r = fn(self.g, "S", [])
            self.assertEqual((r.status,r.cost_min,r.path,r.expanded), ("NO_ELIGIBLE_GOAL",None,(),0))

    def test_unreachable_and_directed(self):
        self.g.add_node("X",24,67)
        for fn in ALL:
            for start, goal in [("G","S"),("S","X")]:
                r = fn(self.g,start,goal)
                self.assertEqual(r.status,"NO_ROUTE")
                self.assertIsNone(r.cost_min)

    def test_invalid_endpoints(self):
        for fn in ALL:
            for start, goal in [("X","G"),("S","X"),("S",None)]:
                self.assertEqual(fn(self.g,start,goal).status,"INVALID_INPUT")
            self.assertEqual(fn(None,"S","G").status,"INVALID_INPUT")

    def test_negative_cost(self):
        g = self.g.snapshot()
        bad = replace(g, adjacency=MappingProxyType({**g.adjacency,"S":(Edge("G",-3),)}))
        for fn in ALL:
            self.assertEqual(fn(bad,"S","G").status,"INVALID_INPUT")

    def test_multi_goal(self):
        g = fixture(["S","M","GA","GB"], [("S","GA",10),("S","M",2),("M","GB",3)])
        for fn in (astar,dijkstra):
            r = fn(g,"S",{"GA","GB"})
            self.assertEqual((r.goal,r.cost_min), ("GB",5))

    def test_equal_paths(self):
        g = fixture("SABG", [("S","B",1),("S","A",1),("B","G",1),("A","G",1)])
        for fn in ALL:
            r = fn(g,"S","G")
            self.assertEqual(r,fn(g.snapshot(),"S","G"))
            self.assertEqual(r.path,tuple("SAG"))

    def test_decrease_key(self):
        g = fixture("SABG", [("S","A",10),("S","B",1),("B","A",1),("A","G",2),("B","G",20)])
        for fn in (astar,dijkstra):
            self.assertEqual(fn(g,"S","G").path,tuple("SBAG"))

    def test_zero_cycle(self):
        g = fixture("SAG", [("S","A",0),("A","S",0),("A","G",3),("S","G",5)])
        for fn in (astar,dijkstra):
            self.assertEqual(fn(g,"S","G").cost_min,3)

    def test_isolation(self):
        old = prepare_search(self.g,"S",{"G"},"astar")
        self.g.add_edge("A","B",2,closed=True)
        self.assertEqual(run_prepared(old).cost_min,6)
        self.assertEqual(astar(self.g,"S","G").cost_min,12)

    def test_path_cost(self):
        self.assertEqual(path_cost(self.g,"SABG"),6)
        for route in ("GS",()):
            with self.assertRaises(ValueError):
                path_cost(self.g,route)


class HeuristicTests(unittest.TestCase):
    def test_fast_edge(self):
        g = load_graph(DATA,"bound_violation").snapshot()
        self.assertFalse(g.bound_80_verified())
        r = astar(g,"J01","GA")
        self.assertEqual(r.heuristic_mode,"FALLBACK_ZERO")
        self.assertEqual(r.cost_min,dijkstra(g,"J01","GA").cost_min)

    def test_counterexample(self):
        g = DirectedGraph()
        for node, lon in [("S",67),("M",67.01),("H",67.07)]:
            g.add_node(node,24.9,lon)
        g.add_edge("S","H",7.5)
        g.add_edge("S","M",4)
        g.add_edge("M","H",3)
        r = astar(g,"S","H")
        self.assertEqual((r.heuristic_mode,r.cost_min),("FALLBACK_ZERO",7))

    def test_missing_geometry(self):
        g = weighted_fixture().snapshot()
        nodes = dict(g.nodes)
        nodes["A"] = nodes["A"]._replace(lat=math.nan)
        r = astar(replace(g,nodes=MappingProxyType(nodes)),"S","G")
        self.assertEqual((r.heuristic_mode,r.cost_min),("FALLBACK_ZERO",6))

    def test_admissible_and_consistent(self):
        g = load_graph(DATA).snapshot()
        p = prepare_search(g,"J01",{"GA","GB"},"astar")
        self.assertTrue(g.bound_80_verified())
        self.assertEqual(p.heuristic_mode,"ADMISSIBLE_80KMH")
        for goal in p.goals:
            self.assertEqual(p.heuristic[goal],0)
        for u in g.nodes:
            for e in g.neighbors(u):
                self.assertLessEqual(p.heuristic[u], e.minutes+p.heuristic[e.destination])

    def test_all_starts(self):
        g = load_graph(DATA).snapshot()
        for u in g.nodes:
            for goals in ({"GA"},{"GB"},{"GA","GB"}):
                self.assertTrue(weighted_results_agree(astar(g,u,goals),dijkstra(g,u,goals)))


class CapacityTests(unittest.TestCase):
    def setUp(self):
        self.g = load_graph(DATA)
        self.a = Service("ER_A","TRAUMA_ICU",1,NOW,Availability.AVAILABLE,1)
        self.b = replace(self.a,hospital_id="ER_B",staffed_slots=2)

    def goals(self, services, age=0):
        return eligible_hospital_goals(self.g,services,"TRAUMA_ICU",NOW+timedelta(seconds=age))

    def test_mapping_and_event_driven_capacity(self):
        self.assertEqual(self.goals([self.a,self.b]),{"GA","GB"})
        self.assertEqual(self.goals([self.a],120),{"GA"})
        self.assertEqual(self.goals([self.a],86400),{"GA"})
        self.assertFalse(self.goals([self.a],-1))

    def test_ineligible(self):
        for change in [dict(service="BURN"),dict(staffed_slots=0),dict(last_report_at=None),
                       dict(availability=Availability.UNKNOWN),dict(availability=Availability.UNAVAILABLE)]:
            self.assertFalse(self.goals([replace(self.a,**change)]))

    def test_version(self):
        self.assertFalse(self.goals([replace(self.a,version=2,staffed_slots=0),self.a]))
        with self.assertRaises(ValueError):
            self.goals([self.a,replace(self.a,staffed_slots=0)])

    def test_hospital_routing(self):
        def route(g, services):
            return route_to_eligible_hospital(g,"J01",services,"TRAUMA_ICU",NOW)
        self.assertEqual(route(self.g,[replace(self.a,staffed_slots=0),self.b]).goal,"GB")
        self.assertEqual(route(self.g,[]).status,"NO_ELIGIBLE_GOAL")
        self.assertEqual(route(load_graph(DATA,"blocked"),[self.a]).status,"NO_ROUTE")


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.posts = ("P1","P2","P3")
        self.g = fixture(self.posts,[("P1","P2",4),("P2","P1",4),("P2","P3",4),("P3","P2",4)])

    def solve(self,demand,initial="P1",**kwargs):
        return steepest_ascent_restarts(self.g,{"C":initial},self.posts,demand,**kwargs)

    def test_empty(self):
        for demand in ({},{"P2":0}):
            r = self.solve(demand)
            self.assertEqual(r.best_assignment,r.baseline_assignment)
            self.assertEqual((r.optimized.mean_eta,r.iterations),(0,0))

    def test_improvement(self):
        r = self.solve({"P3":100},fuel_litres_per_minute=0,staff_penalty_per_minute=0)
        self.assertEqual(r.best_assignment,{"C":"P3"})
        self.assertEqual((r.baseline.mean_eta,r.optimized.mean_eta,r.improvement_percent),(8,0,100))

    def test_tie(self):
        r = self.solve({"P1":1,"P3":1},"P2",fuel_litres_per_minute=0,staff_penalty_per_minute=0)
        self.assertEqual(r.best_assignment,{"C":"P2"})
        self.assertEqual(r.optimized.mean_eta,4)

    def test_penalty(self):
        self.assertEqual(self.solve({"P3":1},staff_penalty_per_minute=2).best_assignment,{"C":"P1"})

    def test_weighted_percentile(self):
        m = self.solve({"P1":90,"P3":10}).baseline
        self.assertAlmostEqual(m.mean_eta,0.8)
        self.assertEqual((m.p95_eta,m.worst_zone_eta),(8,8))

    def test_zone_limit(self):
        r = self.solve({"P1":1,"P3":100},"P2",max_zone_eta_min=4)
        self.assertEqual(r.best_assignment,{"C":"P2"})

    def test_determinism_and_constraints(self):
        def solve():
            return steepest_ascent_restarts(self.g,{"a":"P1","b":"P2"},self.posts,
                {"P1":10,"P3":70},seed=DEFAULT_SEED,
                feasibility_check=lambda m: len(set(m.values()))==2)
        r = solve()
        self.assertEqual(r,solve())
        self.assertEqual(len(set(r.best_assignment.values())),2)
        self.assertGreaterEqual(r.optimized.objective,r.baseline.objective)

    def test_invalid_demand(self):
        for value in (-1,math.nan,math.inf):
            with self.assertRaises(ValueError):
                self.solve({"P1":value})

    def test_unreachable_baseline(self):
        self.g.add_edge("P1","P2",4,closed=True)
        with self.assertRaises(ValueError):
            self.solve({"P2":1})


class BenchmarkTests(unittest.TestCase):
    def test_distribution(self):
        cases = generate_cases()
        self.assertEqual(len(cases),60)
        groups = {c.case_id:c.category for c in cases}
        self.assertEqual(Counter(groups.values()),{k:10 for k in CATEGORIES})

    def test_seeds(self):
        def fingerprints(seed):
            return [snapshot_fingerprint(c) for c in generate_cases(seed)]
        self.assertEqual(fingerprints(42),fingerprints(42))
        self.assertNotEqual(fingerprints(42),fingerprints(43))

    def test_availability_change(self):
        changes = [c for c in generate_cases() if c.category=="CHANGING_AVAILABILITY"]
        self.assertEqual(len(changes),20)
        for a,b in zip(changes[::2],changes[1::2]):
            self.assertEqual((a.goals,b.goals),(("GA",),("GB",)))
            self.assertEqual((a.case_id,a.start,a.graph),(b.case_id,b.start,b.graph))

    def test_equal_and_unreachable(self):
        for c in generate_cases():
            if c.category=="EQUAL_COST":
                a,b = [fn(c.graph,c.start,c.goals) for fn in (astar,bfs)]
                self.assertEqual((a.hops,b.hops),(2,1))
                self.assertEqual(a.cost_min+5,b.cost_min)
            if c.category=="UNREACHABLE":
                self.assertTrue(c.goals)
                for fn in ALL:
                    self.assertEqual(fn(c.graph,c.start,c.goals).status,"NO_ROUTE")

    def test_full_suite(self):
        report = run_benchmark(repeats=1,warmups=0)
        self.assertEqual(len(report["rows"]),180)
        self.assertEqual(report["weighted_mismatches"],0)
        self.assertFalse(report["failures"])
        self.assertGreaterEqual(report["bfs_cost_differences"],10)
        for r in report["rows"]:
            self.assertGreaterEqual(min(r["preprocessing_ns"],r["median_search_ns"]),0)

    def test_repeatability(self):
        def stable():
            data = run_benchmark(cases=5,repeats=1,warmups=0)
            for row in data["rows"]:
                for k in ("median_search_ns","median_search_us","preprocessing_ns"):
                    del row[k]
            return data["rows"], data["fleet"]
        self.assertEqual(stable(),stable())

    def test_outputs(self):
        with tempfile.TemporaryDirectory() as folder:
            d = Path(folder)
            write_reports(run_benchmark(cases=5,repeats=1,warmups=0),d)
            data = json.loads((d/"benchmark.json").read_text(encoding="utf-8"))
            self.assertEqual(len(data["rows"]),18)
            with (d/"benchmark.csv").open(encoding="utf-8",newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))),18)
            md = (d/"benchmark.md").read_text(encoding="utf-8")
            self.assertIn("Algorithm comparison",md)
            self.assertIn("Fleet standby optimization",md)

    def test_wrong_cost(self):
        c = generate_cases(cases=5)[0]
        r = dijkstra(c.graph,c.start,c.goals)
        bad = replace(r,cost_min=r.cost_min+1)
        self.assertFalse(weighted_results_agree(r,bad))
        self.assertTrue(validate_result(c,bad))

    def test_nonzero_exit(self):
        data = run_benchmark(cases=5,repeats=1,warmups=0)
        data["weighted_mismatches"] = 1
        with tempfile.TemporaryDirectory() as folder, patch("benchmark.run_benchmark",return_value=data):
            self.assertEqual(main(["--cases","5","--out",folder]),1)

    def test_invalid_counts(self):
        for count in (0,-5,7,51):
            with self.assertRaises(ValueError):
                generate_cases(cases=count)


if __name__ == "__main__":
    unittest.main()

