"""RescuePulse Karachi synthetic routing and fleet optimization, Python 3.11."""
import math
import random
from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from datetime import timedelta
from types import MappingProxyType
from dsa_core import (DirectedGraph, GraphSnapshot, IndexedMinHeap, Service,
                      Availability, haversine_km)

DEFAULT_SEED = 2540000
PROBLEM_LABEL = "Capacity-Constrained Single-Objective A* Search"
MAX_SPEED_KMH = 80.0
MINUTES_PER_KM = 60 / MAX_SPEED_KMH
GraphInput = DirectedGraph | GraphSnapshot


class SearchStatus(StrEnum):
    OPTIMAL = "OPTIMAL"
    NO_ROUTE = "NO_ROUTE"
    INVALID_INPUT = "INVALID_INPUT"
    NO_ELIGIBLE_GOAL = "NO_ELIGIBLE_GOAL"


class HeuristicMode(StrEnum):
    ZERO_BASELINE = "ZERO_BASELINE"
    FALLBACK_ZERO = "FALLBACK_ZERO"
    BFS_HOPS = "BFS_HOPS"
    ADMISSIBLE_80KMH = "ADMISSIBLE_80KMH"


@dataclass(frozen=True)
class SearchResult:
    status: SearchStatus
    goal: str | None
    path: tuple
    cost_min: float | None
    expanded: int
    peak_queue: int
    hops: int | None
    heuristic_mode: str


@dataclass(frozen=True)
class PreparedSearch:
    graph: GraphSnapshot
    start: str
    goals: frozenset
    heuristic: MappingProxyType
    heuristic_mode: str
    algorithm: str


def _snapshot(graph):
    if isinstance(graph, DirectedGraph):
        return graph.snapshot()
    if isinstance(graph, GraphSnapshot):
        return graph
    raise TypeError("Expected a graph")


def _valid(x):
    return type(x) in (float, int) and math.isfinite(x) and x >= 0


def _failure(status, mode, expanded=0, peak=0):
    return SearchResult(status, None, (), None, expanded, peak, None, mode)


def eligible_hospital_goals(graph, services, required_service, now):
    graph = _snapshot(graph)
    if now.utcoffset() != timedelta(0) or not required_service:
        raise ValueError("Supply UTC time and a required service")
    latest = {}
    for s in services:
        if not isinstance(s, Service):
            raise TypeError("Expected Service")
        if s.service != required_service:
            continue
        if type(s.version) is not int or s.version < 0:
            raise ValueError("Invalid version")
        old = latest.get(s.hospital_id)
        if old is None or s.version > old.version:
            latest[s.hospital_id] = s
        elif old.version == s.version and old != s:
            raise ValueError("Conflicting service reports")
    sites = {s.hospital_id for s in latest.values()
             if s.availability_at(now) == Availability.AVAILABLE and s.staffed_slots > 0}
    return frozenset(k for k, node in graph.nodes.items() if node.er_gate in sites)


def _heuristic(g, goals):
    """Triangle inequality gives h(u) <= .75*D(u,v)+h(v) for the goal
    minimizing h(v). The verified edge lower bound makes h consistent,
    and h(goal)=0 then implies admissibility for this fixed snapshot.
    """
    try:
        for u in g.nodes:
            lat, lon = g.get_coordinates(u)
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                return {}
        if not g.bound_80_verified():
            return {}
        coords = [g.get_coordinates(v) for v in sorted(goals)]
        h = {u: min(MINUTES_PER_KM * haversine_km(*g.get_coordinates(u), *p)
                    for p in coords) for u in g.nodes}
        if any(h[u] > e.minutes + h[e.destination]
               for u in g.nodes for e in g.neighbors(u)):
            return {}
        return h
    except (ValueError, TypeError, ArithmeticError, AttributeError, KeyError):
        return {}


def prepare_search(graph, start, goals, algorithm):
    modes = {"astar": "FALLBACK_ZERO", "dijkstra": "ZERO_BASELINE", "bfs": "BFS_HOPS"}
    mode = "INVALID_ALGORITHM"
    try:
        algorithm = algorithm.lower()
        mode = modes[algorithm]
        g = _snapshot(graph)
        targets = frozenset([goals] if isinstance(goals, str) else goals)
        if start not in g.nodes or not targets.issubset(g.nodes):
            raise ValueError("Unknown endpoint")
        if g.adjacency.keys() != g.nodes.keys():
            raise ValueError("Invalid adjacency")
        for u in g.nodes:
            seen = set()
            for e in g.neighbors(u):
                if e.destination in seen or e.destination not in g.nodes or not _valid(e.minutes):
                    raise ValueError("Invalid edge")
                seen.add(e.destination)
        if not targets:
            return _failure(SearchStatus.NO_ELIGIBLE_GOAL, mode)
        h = _heuristic(g, targets) if algorithm == "astar" else {}
        if h:
            mode = "ADMISSIBLE_80KMH"
        return PreparedSearch(g, start, targets, MappingProxyType(h), mode, algorithm)
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        return _failure(SearchStatus.INVALID_INPUT, mode)


def path_cost(graph, path):
    g = _snapshot(graph)
    path = tuple(path)
    if not path or any(u not in g.nodes for u in path):
        raise ValueError("Invalid path")
    weights = []
    for u, v in zip(path, path[1:]):
        for e in g.neighbors(u):
            if e.destination == v:
                weights.append(e.minutes)
                break
        else:
            raise ValueError("Missing directed edge")
    return math.fsum(weights)


def run_prepared(prepared):
    """Expanded includes the goal. BFS optimizes hops and reports actual minutes."""
    if isinstance(prepared, SearchResult):
        return prepared
    p = prepared
    hop = p.algorithm == "bfs"
    if hop:
        queue = deque([p.start])
    else:
        queue = IndexedMinHeap()
        queue.push(p.start, (p.heuristic.get(p.start, 0), p.start))
    parent = {p.start: None}
    dist = {p.start: 0.0}
    settled = set()
    peak = 1
    while queue:
        u = queue.popleft() if hop else queue.pop()[0]
        settled.add(u)
        if u in p.goals:
            route = []
            x = u
            while x is not None:
                route.append(x)
                x = parent[x]
            route.reverse()
            cost = path_cost(p.graph, route) if hop else dist[u]
            return SearchResult(SearchStatus.OPTIMAL, u, tuple(route), cost,
                                len(settled), peak, len(route)-1, p.heuristic_mode)
        for edge in p.graph.neighbors(u):
            v = edge.destination
            if v in settled or (hop and v in parent):
                continue
            candidate = dist[u] + edge.minutes
            if not math.isfinite(candidate + p.heuristic.get(v, 0)):
                return _failure(SearchStatus.INVALID_INPUT, p.heuristic_mode, len(settled), peak)
            # Equal-cost predecessors may be expanded in different orders by A*
            # and Dijkstra. Prefer the lower identifier while v is unsettled.
            if candidate == dist.get(v) and u < parent[v]:
                parent[v] = u
            if candidate >= dist.get(v, math.inf):
                continue
            dist[v], parent[v] = candidate, u
            if hop:
                queue.append(v)
            else:
                priority = (candidate + p.heuristic.get(v, 0), v)
                if v in queue.key_to_index:
                    queue.decrease_key(v, priority)
                else:
                    queue.push(v, priority)
            peak = max(peak, len(queue))
    return _failure(SearchStatus.NO_ROUTE, p.heuristic_mode, len(settled), peak)


def astar(graph, start, goals):
    return run_prepared(prepare_search(graph, start, goals, "astar"))


def dijkstra(graph, start, goals):
    return run_prepared(prepare_search(graph, start, goals, "dijkstra"))


def bfs(graph, start, goals):
    return run_prepared(prepare_search(graph, start, goals, "bfs"))


def route_to_eligible_hospital(graph, start, services, required_service, now, algorithm="astar"):
    try:
        g = _snapshot(graph)
        goals = eligible_hospital_goals(g, services, required_service, now)
        return run_prepared(prepare_search(g, start, goals, algorithm))
    except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
        return _failure(SearchStatus.INVALID_INPUT, "INVALID_SERVICE_CONTEXT")


@dataclass(frozen=True)
class FleetMetrics:
    mean_eta: float
    p95_eta: float
    worst_zone_eta: float
    relocation_penalty: float
    fuel_penalty: float
    staff_relocation_penalty: float
    objective: float


@dataclass(frozen=True)
class FleetOptimizationResult:
    baseline_assignment: dict
    best_assignment: dict
    baseline: FleetMetrics
    optimized: FleetMetrics
    seed: int
    restarts: int
    iterations: int
    evaluated_states: int
    improvement_min: float
    improvement_percent: float


def steepest_ascent_restarts(graph, fixed_posts, allowed_posts, demand, *,
                             seed=DEFAULT_SEED, restarts=20, max_iterations=100,
                             fuel_litres_per_minute=0.08, fuel_minutes_per_litre=0.5,
                             staff_penalty_per_minute=0.05, max_zone_eta_min=None,
                             feasibility_check=None):
    """Maximize negative weighted pickup minutes minus relocation costs
    in equivalent minutes from fixed posts. Multiple crews may share a post.
    An optional callback checks additional constraints on crew-to-post maps.
    """
    g = _snapshot(graph)
    if type(seed) is not int or any(type(n) is not int or n < 0 for n in (restarts, max_iterations)):
        raise ValueError("Invalid seed or search limits")
    if not all(map(_valid, (fuel_litres_per_minute, fuel_minutes_per_litre,
                            staff_penalty_per_minute, *demand.values()))):
        raise ValueError("Invalid demand or penalty")
    if max_zone_eta_min is not None and not _valid(max_zone_eta_min):
        raise ValueError("Invalid coverage limit")
    crews = sorted(fixed_posts)
    posts = sorted(set([allowed_posts] if isinstance(allowed_posts, str) else allowed_posts))
    base = tuple(fixed_posts[c] for c in crews)
    if not crews or not set(base).issubset(posts) or not (set(posts) | set(demand)) <= g.nodes.keys():
        raise ValueError("Invalid deployment")
    zones = sorted(k for k in demand if demand[k])
    total = math.fsum(demand.values())
    rng = random.Random(seed)
    travel = {}
    for u in posts:
        for v in sorted(set(posts) | set(zones)):
            t = dijkstra(g, u, {v}).cost_min
            travel[u, v] = math.inf if t is None else t

    def mapping(state):
        return dict(zip(crews, state))

    def score(state):
        if feasibility_check and not feasibility_check(MappingProxyType(mapping(state))):
            return None
        move = math.fsum(travel[pair] for pair in zip(base, state))
        times = sorted((min(travel[p, z] for p in state), demand[z]) for z in zones)
        worst = times[-1][0] if times else 0.0
        if not math.isfinite(move + worst):
            return None
        if max_zone_eta_min is not None and worst > max_zone_eta_min:
            return None
        mean = math.fsum(t*w for t, w in times) / total if total else 0.0
        cumulative, p95 = 0.0, worst
        for t, w in times:
            cumulative += w
            if cumulative >= 0.95 * total:
                p95 = t
                break
        fuel = move * fuel_litres_per_minute * fuel_minutes_per_litre
        staff = move * staff_penalty_per_minute
        return FleetMetrics(mean, p95, worst, fuel+staff, fuel, staff, -mean-fuel-staff)

    cache = {}

    def evaluate(state):
        if state not in cache:
            cache[state] = score(state)
        return cache[state]

    def neighbors(state):
        for i, old in enumerate(state):
            for p in posts:
                if old != p:
                    yield state[:i] + (p,) + state[i+1:]

    def restart():
        for _ in range(64):
            state = tuple(rng.choice(posts) for _ in crews)
            if evaluate(state) is not None:
                return state
        state = base
        for _ in crews:
            candidates = [n for n in neighbors(state) if evaluate(n) is not None]
            if candidates:
                state = rng.choice(candidates)
        return state

    baseline = evaluate(base)
    if baseline is None:
        raise ValueError("Infeasible baseline")
    best, iterations = base, 0
    for run in range(restarts+1 if total else 0):
        current = restart() if run else base
        for _ in range(max_iterations):
            iterations += 1
            winner = current
            for n in neighbors(current):
                metrics = evaluate(n)
                if metrics is not None and metrics.objective > evaluate(winner).objective:
                    winner = n
            if winner == current:
                break
            current = winner
        if evaluate(current).objective > evaluate(best).objective:
            best = current
    optimized = evaluate(best)
    improvement = baseline.mean_eta - optimized.mean_eta
    return FleetOptimizationResult(mapping(base), mapping(best), baseline, optimized,
        seed, restarts if total else 0, iterations, len(cache), improvement,
        100*improvement/baseline.mean_eta if baseline.mean_eta else 0.0)

