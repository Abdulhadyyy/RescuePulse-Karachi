"""RescuePulse synthetic simulation. All times are UTC. All distances are km."""
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from itertools import count
from math import asin, cos, isfinite, radians, sin, sqrt
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple


def _number(x, low=0, high=float("inf")):
    if type(x) not in (float, int) or not isfinite(x) or not low <= x <= high:
        raise ValueError(f"Invalid number: {x!r}")
    return x


def _id(x):
    if not isinstance(x, str) or not x.strip():
        raise ValueError("Expected a nonempty string ID")
    return x


def _utc(t):
    if not isinstance(t, datetime) or t.utcoffset() != timedelta(0):
        raise ValueError("Expected an aware UTC datetime")
    return t


def _coords(lat, lon):
    return _number(lat, -90, 90), _number(lon, -180, 180)


def haversine_km(lat1, lon1, lat2, lon2):
    a, b = map(radians, _coords(lat1, lon1))
    c, d = map(radians, _coords(lat2, lon2))
    h = sin((c-a)/2)**2 + cos(a)*cos(c)*sin((d-b)/2)**2
    return 12742.0176 * asin(sqrt(min(1, max(0, h))))


class Node(NamedTuple):
    lat: float
    lon: float
    landmark: str
    road_direction: str
    er_gate: str | None


class Edge(NamedTuple):
    destination: str
    minutes: float


class Snap(NamedTuple):
    node_id: str
    distance_km: float
    landmark: str
    road_direction: str
    er_gate: str | None


@dataclass(frozen=True)
class GraphSnapshot:
    nodes: MappingProxyType
    adjacency: MappingProxyType

    def neighbors(self, node_id):
        return self.adjacency[node_id]

    def get_coordinates(self, node_id):
        return self.nodes[node_id][:2]

    def bound_80_verified(self):
        return all(e.minutes >= 0.75 * haversine_km(
            *self.get_coordinates(u), *self.get_coordinates(e.destination))
            for u in self.nodes for e in self.neighbors(u))


class DirectedGraph:
    def __init__(self):
        self.nodes = {}
        self._edges = {}

    def add_node(self, node_id, lat, lon, landmark="", road_direction="", er_gate=None):
        if _id(node_id) in self.nodes:
            raise ValueError("Duplicate node")
        if not isinstance(landmark, str) or not isinstance(road_direction, str):
            raise ValueError("Expected string node metadata")
        if er_gate is not None:
            _id(er_gate)
        self.nodes[node_id] = Node(*_coords(lat, lon), landmark, road_direction, er_gate)
        self._edges[node_id] = {}

    def add_edge(self, source, destination, minutes, closed=False):
        if source not in self.nodes or destination not in self.nodes:
            raise KeyError("Unknown endpoint")
        if type(closed) is not bool:
            raise ValueError("closed must be boolean")
        self._edges[source][destination] = (_number(minutes), closed)

    def neighbors(self, node_id):
        return tuple(Edge(v, m) for v, (m, closed) in
                     sorted(self._edges[node_id].items()) if not closed)

    def get_coordinates(self, node_id):
        return self.nodes[node_id][:2]

    def snapshot(self):
        return GraphSnapshot(MappingProxyType(self.nodes.copy()),
                             MappingProxyType({u: self.neighbors(u) for u in self.nodes}))


def load_graph(path, scenario=None):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    graph = DirectedGraph()
    for row in data["nodes"]:
        graph.add_node(*row)
    for row in data["edges"]:
        graph.add_edge(*row)
    if scenario is not None:
        for row in data["scenarios"][scenario]:
            graph.add_edge(*row)
    return graph


def snap_to_node(graph, lat, lon, max_km=None):
    _coords(lat, lon)
    if max_km is not None:
        _number(max_km)
    if not graph.nodes:
        raise ValueError("Empty graph")
    distance, key = min((haversine_km(lat, lon, n.lat, n.lon), k)
                        for k, n in graph.nodes.items())
    if max_km is not None and distance > max_km:
        return None
    return Snap(key, distance, *graph.nodes[key][2:])


def _priority_shape(p):
    if isinstance(p, tuple):
        return tuple(_priority_shape(x) for x in p)
    if isinstance(p, datetime):
        _utc(p)
        return datetime
    if isinstance(p, str):
        return str
    _number(p, -float("inf"))
    return float


class IndexedMinHeap:
    """Use one comparable priority type per instance. Keys must be hashable."""
    def __init__(self):
        self._a = []
        self.key_to_index = {}
        self._seq = count()

    def __len__(self):
        return len(self._a)

    def _append(self, key, priority):
        if key in self.key_to_index:
            raise KeyError(key)
        shape = _priority_shape(priority)
        if self._a and shape != _priority_shape(self._a[0][0]):
            raise TypeError("Mixed priority shapes")
        self.key_to_index[key] = len(self)
        self._a.append((priority, next(self._seq), key))

    def _swap(self, i, j):
        a = self._a
        a[i], a[j] = a[j], a[i]
        self.key_to_index[a[i][2]] = i
        self.key_to_index[a[j][2]] = j

    def _up(self, i):
        while i and self._a[i] < self._a[(i-1)//2]:
            parent = (i-1)//2
            self._swap(i, parent)
            i = parent

    def _down(self, i):
        while 2*i+1 < len(self):
            j = 2*i+1
            if j+1 < len(self) and self._a[j+1] < self._a[j]:
                j += 1
            if self._a[i] <= self._a[j]:
                break
            self._swap(i, j)
            i = j

    def push(self, key, priority):
        self._append(key, priority)
        self._up(len(self)-1)

    def peek(self):
        priority, _, key = self._a[0]
        return key, priority

    def pop(self):
        return self.remove(self.peek()[0])

    def decrease_key(self, key, priority):
        i = self.key_to_index[key]
        old, seq, _ = self._a[i]
        if _priority_shape(priority) != _priority_shape(old):
            raise TypeError("Mixed priority shapes")
        if priority > old:
            raise ValueError("Cannot increase a priority")
        self._a[i] = (priority, seq, key)
        self._up(i)

    def remove(self, key):
        i = self.key_to_index.pop(key)
        priority = self._a[i][0]
        last = self._a.pop()
        if i < len(self):
            self._a[i] = last
            self.key_to_index[last[2]] = i
            if i and last < self._a[(i-1)//2]:
                self._up(i)
            else:
                self._down(i)
        return key, priority

    @classmethod
    def from_items(cls, items):
        heap = cls()
        for key, priority in items:
            heap._append(key, priority)
        for i in reversed(range(len(heap)//2)):
            heap._down(i)
        return heap


class Availability(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    UNKNOWN = "UNKNOWN"


class ReferralState(StrEnum):
    PENDING = "PENDING"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    EN_ROUTE_IMMINENT = "EN_ROUTE_IMMINENT"
    WITHDRAWN = "WITHDRAWN"


class Role(StrEnum):
    DISPATCHER = "DISPATCHER"
    DRIVER = "DRIVER"
    ER_STAFF = "ER_STAFF"
    HEAD_DOCTOR = "HEAD_DOCTOR"
    ADMIN = "ADMIN"


@dataclass(frozen=True)
class Service:
    hospital_id: str
    service: str
    staffed_slots: int
    last_report_at: datetime | None
    availability: Availability
    version: int

    def availability_at(self, now):
        _utc(now)
        if type(self.staffed_slots) is not int or self.staffed_slots < 0:
            raise ValueError("Invalid slot count")
        if self.last_report_at is None:
            return Availability.UNKNOWN
        age = (now - _utc(self.last_report_at)).total_seconds()
        if age < 0 or self.availability == Availability.UNKNOWN:
            return Availability.UNKNOWN
        if not self.staffed_slots:
            return Availability.UNAVAILABLE
        return Availability(self.availability)


@dataclass(frozen=True)
class Incident:
    id: str
    service: str
    pickup_node: str
    landmark: str
    assigned_crew_id: str
    active_gate_id: str
    version: int


@dataclass(frozen=True)
class Referral:
    id: str
    incident_id: str
    hospital_id: str
    state: ReferralState
    version: int
    expires_at: datetime | None
    eta_min: float | None = None
    distance_km: float | None = None


class AlertTransfer(NamedTuple):
    id: str
    incident_id: str
    current_gate_id: str
    backup_hospital_id: str | None
    type: str
    priority: int
    status: str


class Telemetry(NamedTuple):
    crew_id: str
    node_id: str
    lat: float
    lon: float
    accuracy_m: float
    observed_at: datetime
    sequence: int


@dataclass(frozen=True)
class Context:
    """Trusted server inputs. at_gate is independently verified by staff."""
    role: Role
    site: str | None
    now: datetime
    expected_version: int
    incident: Incident
    graph: GraphSnapshot
    telemetry: Telemetry | None = None
    eta_min: float | None = None
    at_gate: bool = False
    previous_sequence: int = -1
    service: Service | None = None
    backup: Service | None = None
    reason: str = ""


class Zone(NamedTuple):
    hard: bool
    late: bool


def evaluate_geofence(eta_min, distance_km, at_gate, telemetry_trusted):
    if type(at_gate) is not bool or type(telemetry_trusted) is not bool:
        raise ValueError("Expected boolean verification flags")
    if eta_min is not None:
        _number(eta_min)
    if distance_km is not None:
        _number(distance_km)
    eta = eta_min if telemetry_trusted else None
    near = telemetry_trusted and distance_km is not None and distance_km < 2
    return Zone(at_gate or near or (eta is not None and eta <= 5),
                at_gate or (eta is not None and eta <= 2))


def critical_transfer_priority(created_at, stable_id):
    return 0, _utc(created_at), _id(stable_id)


class Result(NamedTuple):
    referral: Referral
    audit: tuple[str, ...]
    alerts: tuple[AlertTransfer, ...]
    transfer: AlertTransfer | None
    priority: tuple | None


def _position(c):
    t = c.telemetry
    if c.eta_min is not None:
        _number(c.eta_min)
    if t is None:
        return None, None
    _coords(t.lat, t.lon)
    age = (c.now - _utc(t.observed_at)).total_seconds()
    if (t.crew_id != c.incident.assigned_crew_id or t.node_id not in c.graph.nodes
            or type(t.sequence) is not int or t.sequence < 0
            or t.sequence <= c.previous_sequence or not 0 <= age <= 30
            or _number(t.accuracy_m) > 100):
        return None, None
    gate = c.graph.get_coordinates(c.incident.active_gate_id)
    return c.eta_min, haversine_km(t.lat, t.lon, *gate)


def _eligible(service, incident, now):
    return (service is not None and service.service == incident.service
            and service.availability_at(now) == Availability.AVAILABLE)


def _reachable_gate(graph, start, hospital_id):
    seen, stack = {start}, [start]
    while stack:
        u = stack.pop()
        if graph.nodes[u].er_gate == hospital_id:
            return True
        for edge in graph.neighbors(u):
            if edge.destination not in seen:
                seen.add(edge.destination)
                stack.append(edge.destination)
    return False


def transition_referral(record, command, context):
    """Return an immutable decision. Server must authorise the actor and commit atomically."""
    r, c, state = record, context, ReferralState(record.state)
    now, role, inc = _utc(c.now), Role(c.role), c.incident
    for key in (r.id, r.incident_id, r.hospital_id, inc.active_gate_id, inc.assigned_crew_id):
        _id(key)
    if type(r.version) is not int or r.version < 0:
        raise ValueError("Invalid record version")
    if type(c.expected_version) is not int or c.expected_version != r.version:
        raise ValueError("Version conflict")
    if r.incident_id != inc.id or state == ReferralState.WITHDRAWN:
        raise ValueError("Wrong incident or terminal referral")
    gate = c.graph.nodes[inc.active_gate_id]
    if not gate.er_gate or gate.er_gate != r.hospital_id:
        raise ValueError("Gate and receiving site differ")
    if command not in {"acknowledge", "update", "withdraw", "override"}:
        raise ValueError("Unknown command")
    staff = role in (Role.ER_STAFF, Role.HEAD_DOCTOR)
    if staff and c.site != r.hospital_id:
        raise PermissionError("Wrong ER site")
    if not staff and (command != "update" or role not in (Role.DRIVER, Role.DISPATCHER)):
        raise PermissionError("Role cannot issue command")
    if role == Role.DRIVER and (c.telemetry is None or
                                c.telemetry.crew_id != inc.assigned_crew_id):
        raise PermissionError("Wrong crew")
    if command == "override" and (role != Role.HEAD_DOCTOR or not c.reason.strip()):
        raise PermissionError("Head Doctor and reason required")

    eta, km = _position(c)
    zone = evaluate_geofence(eta, km, c.at_gate, km is not None)
    audit = [f"{now.isoformat()} {role} {c.site} {command} {r.id} v{r.version}"]
    audit.append(f"gate={inc.active_gate_id} eta={eta} km={km} verified_gate={c.at_gate}")
    alerts = []
    transfer = priority = None
    prefix = f"{r.id}:{r.version+1}"

    def alert(kind, backup=None):
        alerts.append(AlertTransfer(f"{prefix}:alert:{len(alerts)}", inc.id,
                                    inc.active_gate_id, backup, kind, 0, "OPEN"))

    expired = r.expires_at is not None and _utc(r.expires_at) <= now
    if state == ReferralState.PENDING:
        if command != "acknowledge":
            raise ValueError("Pending referral requires acknowledgement")
        if expired or not _eligible(c.service, inc, now) or c.service.hospital_id != r.hospital_id:
            raise ValueError("Offer expired or capacity unavailable")
        if not zone.hard and (eta is None or km is None):
            raise ValueError("Confirm position before soft acknowledgement")
        state = ReferralState.ACKNOWLEDGED
        audit.append("CLAIM_SLOT")
    elif command == "acknowledge":
        raise ValueError("Already acknowledged")

    if zone.hard and state == ReferralState.ACKNOWLEDGED:
        state = ReferralState.EN_ROUTE_IMMINENT
        audit.append("BAY_PREP")
    hard = state == ReferralState.EN_ROUTE_IMMINENT
    if expired:
        alert("Deadline review")
    if eta is None and not c.at_gate:
        alert("Verify arrival with crew")
    if command in {"withdraw", "override"}:
        if hard and command != "override":
            audit.append("DENIED_HARD_LOCK")
        elif eta is None and not c.at_gate:
            audit.append("HELD_FOR_POSITION_REVIEW")
        else:
            state = ReferralState.WITHDRAWN
            audit.append("WITHDRAWN " + c.reason.strip())
            if zone.late:
                b = c.backup
                eligible = (_eligible(b, inc, now) and b.hospital_id != r.hospital_id
                            and _reachable_gate(c.graph, inc.active_gate_id, b.hospital_id))
                backup = b.hospital_id if eligible else None
                alert("Stabilization Handover Alert", backup)
                if backup:
                    transfer = AlertTransfer(prefix + ":transfer", inc.id,
                        inc.active_gate_id, backup, "Critical Transfer", 0, "PENDING")
                    priority = critical_transfer_priority(now, transfer.id)
                else:
                    alert("Unresolved critical referral")
            else:
                alert("Dispatcher destination review")
    audit.append(f"{r.state} -> {state}")
    updated = replace(r, state=state, version=r.version+1, eta_min=eta, distance_km=km)
    return Result(updated, tuple(audit), tuple(alerts), transfer, priority)


def enqueue_transfer(result, queues):
    """Project a committed intent into a per-site heap. Duplicate live keys are ignored."""
    item = result.transfer
    if item is None:
        return False
    site = item.backup_hospital_id
    if site not in queues:
        queues[site] = IndexedMinHeap()
    heap = queues[site]
    if item.id in heap.key_to_index:
        return False
    heap.push(item.id, result.priority)
    return True
