import random
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dsa_core import (
    Availability, Context, DirectedGraph, Incident, IndexedMinHeap, Referral,
    ReferralState as State, Role, Service, Telemetry, critical_transfer_priority,
    enqueue_transfer, evaluate_geofence, haversine_km, load_graph,
    snap_to_node, transition_referral,
)

DATA = Path(__file__).resolve().parents[1] / "data" / "benchmark_fixture.json"
NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)


class HeapTests(unittest.TestCase):
    def test_fifo_and_remove(self):
        h = IndexedMinHeap.from_items([("a", 5), ("b", 3), ("c", 3), ("x", 1)])
        self.assertEqual(h.peek(), ("x", 1))
        self.assertEqual(h.remove("x"), ("x", 1))
        h.decrease_key("a", 3)
        self.assertEqual([h.pop() for _ in range(3)], [("a", 3), ("b", 3), ("c", 3)])

    def test_errors(self):
        h = IndexedMinHeap()
        for op in (h.pop, h.peek):
            with self.assertRaises(IndexError):
                op()
        with self.assertRaises(KeyError):
            h.remove("absent")
        with self.assertRaises(KeyError):
            h.decrease_key("absent", 0)
        h.push("k", 4)
        with self.assertRaises(KeyError):
            h.push("k", 1)
        with self.assertRaises(KeyError):
            h.from_items([("a", 1), ("a", 2)])
        with self.assertRaises(ValueError):
            h.decrease_key("k", 5)
        with self.assertRaises(ValueError):
            h.push("bad", float("nan"))
        self.assertEqual(h.pop(), ("k", 4))

    def test_seeded_operations(self):
        h, model, rng = IndexedMinHeap(), {}, random.Random(2540000)
        for i in range(2000):
            action = rng.randrange(4) if model else 0
            if action == 0:
                model[i] = rng.randrange(20)
                h.push(i, model[i])
            elif action == 1:
                k = rng.choice(list(model))
                model[k] -= rng.randrange(6)
                h.decrease_key(k, model[k])
            else:
                k = min(model, key=model.get) if action == 2 else rng.choice(list(model))
                self.assertEqual(h.pop() if action == 2 else h.remove(k), (k, model.pop(k)))
            self.assertEqual(len(model), len(h))
            self.assertEqual(h.key_to_index, {v[2]: j for j, v in enumerate(h._a)})
            for j in range(1, len(h)):
                self.assertLessEqual(h._a[(j-1)//2], h._a[j])
            if model:
                k = min(model, key=model.get)
                self.assertEqual(h.peek(), (k, model[k]))


class GraphTests(unittest.TestCase):
    def test_snapshot_and_scenarios(self):
        graph = load_graph(DATA)
        base = graph.snapshot()
        self.assertGreaterEqual(len(base.nodes), 22)
        self.assertTrue(base.bound_80_verified())
        self.assertFalse(load_graph(DATA, "bound_violation").snapshot().bound_80_verified())
        closed = load_graph(DATA, "blocked").snapshot()
        self.assertFalse(any(e.destination == "GA" for e in closed.neighbors("J03")))
        self.assertTrue(closed.neighbors("GA"))
        graph.add_edge("J03", "GA", 0.5, closed=True)
        self.assertNotEqual(base.neighbors("J03"), graph.neighbors("J03"))
        with self.assertRaises(TypeError):
            base.nodes["x"] = base.nodes["GA"]

    def test_snap_and_metadata(self):
        g = load_graph(DATA).snapshot()
        hit = snap_to_node(g, *g.get_coordinates("GA"))
        self.assertEqual((hit.node_id, hit.distance_km, hit.er_gate), ("GA", 0, "ER_A"))
        self.assertTrue(hit.landmark and hit.road_direction)
        self.assertIsNone(snap_to_node(g, 0, 0, max_km=1))
        d = DirectedGraph()
        for k in ("z", "a"):
            d.add_node(k, 1, 1)
        self.assertEqual(snap_to_node(d, 1, 1).node_id, "a")
        self.assertAlmostEqual(haversine_km(0, 0, 0, 1), 111.195, places=3)

    def test_invalid_inputs(self):
        for x, y in [(91, 0), (0, -181), (float("nan"), 0), (0, float("inf"))]:
            with self.assertRaises(ValueError):
                haversine_km(x, y, 0, 0)
        g = load_graph(DATA)
        for cost in (-1, float("inf"), float("nan"), True):
            with self.assertRaises(ValueError):
                g.add_edge("GA", "GB", cost)
        with self.assertRaises(ValueError):
            snap_to_node(g, 0, 0, -1)


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        g = load_graph(DATA).snapshot()
        self.inc = Incident("i", "TRAUMA_ICU", "J01", "NIPA", "CREW_1", "GA", 1)
        self.s = Service("ER_A", self.inc.service, 1, NOW, Availability.AVAILABLE, 1)
        self.t = Telemetry("CREW_1", "J01", *g.get_coordinates("J01"), 100, NOW, 1)
        self.r = Referral("r", "i", "ER_A", State.ACKNOWLEDGED, 3,
                          NOW + timedelta(minutes=15))
        self.c = Context(Role.ER_STAFF, "ER_A", NOW, 3, self.inc, g, self.t, 8,
                         service=self.s, backup=replace(self.s, hospital_id="ER_B"))
        self.head = replace(self.c, role=Role.HEAD_DOCTOR, reason="Walk-in", eta_min=2)

    def test_capacity_durable_until_event(self):
        self.assertEqual(self.s.availability_at(NOW + timedelta(seconds=120)),
                         Availability.AVAILABLE)
        for age in (121, 300, 86400):
            self.assertEqual(self.s.availability_at(NOW + timedelta(seconds=age)), Availability.AVAILABLE)
        for age in (-1,):
            self.assertEqual(self.s.availability_at(NOW + timedelta(seconds=age)),
                             Availability.UNKNOWN)
        self.assertEqual(replace(self.s, staffed_slots=0).availability_at(NOW),
                         Availability.UNAVAILABLE)
        self.assertEqual(replace(self.s, last_report_at=None).availability_at(NOW),
                         Availability.UNKNOWN)

    def test_acknowledgement(self):
        pending = replace(self.r, state=State.PENDING)
        out = transition_referral(pending, "acknowledge", self.c)
        self.assertEqual(out.referral.state, State.ACKNOWLEDGED)
        self.assertGreater(out.referral.distance_km, 2)
        self.assertEqual(out.referral.version, 4)
        self.assertEqual(pending.state, State.PENDING)
        for svc in (None, self.c.backup, replace(self.s, staffed_slots=0),
                    replace(self.s, availability=Availability.UNKNOWN)):
            with self.assertRaises(ValueError):
                transition_referral(pending, "acknowledge", replace(self.c, service=svc))

    def test_boundaries(self):
        for eta, km, gate, trust, expected in [
            (5, 3, False, True, (True, False)),
            (6, 2, False, True, (False, False)),
            (6, 1.999, False, True, (True, False)),
            (2, 3, False, True, (True, True)),
            (None, 1.9, False, True, (True, False)),
            (None, None, False, False, (False, False)),
            (1, 1, False, False, (False, False)),
            (None, None, True, False, (True, True)),
        ]:
            self.assertEqual(evaluate_geofence(eta, km, gate, trust), expected)

    def test_untrusted_and_missing(self):
        for t in (None, self.t._replace(accuracy_m=101),
                  self.t._replace(observed_at=NOW-timedelta(seconds=31)),
                  self.t._replace(observed_at=NOW+timedelta(seconds=1)),
                  self.t._replace(crew_id="CREW_2"), self.t._replace(sequence=0)):
            ctx = replace(self.head, telemetry=t, previous_sequence=0)
            out = transition_referral(self.r, "override", ctx)
            self.assertEqual(out.referral.state, State.ACKNOWLEDGED)
            self.assertTrue(out.alerts)
            self.assertIsNone(out.transfer)
        out = transition_referral(self.r, "withdraw", replace(self.c, eta_min=None))
        self.assertIn("HELD_FOR_POSITION_REVIEW", out.audit)

    def test_gate_distance_and_jitter(self):
        near = self.t._replace(lat=24.900, lon=67.101, observed_at=NOW-timedelta(seconds=30))
        out = transition_referral(self.r, "update", replace(self.c, telemetry=near))
        self.assertEqual(out.referral.distance_km, 0)
        self.assertEqual(out.referral.state, State.EN_ROUTE_IMMINENT)
        jitter = replace(self.c, expected_version=4, telemetry=self.t._replace(sequence=2))
        out = transition_referral(out.referral, "update", jitter)
        self.assertEqual(out.referral.state, State.EN_ROUTE_IMMINENT)

    def test_access(self):
        for ctx in (replace(self.c, role=Role.DRIVER), replace(self.c, site="ER_B"),
                    replace(self.c, role=Role.ADMIN), replace(self.c, role=Role.DISPATCHER)):
            with self.assertRaises(PermissionError):
                transition_referral(self.r, "withdraw", ctx)
        for ctx in (self.c, replace(self.head, reason=""), replace(self.head, site="ER_B")):
            with self.assertRaises(PermissionError):
                transition_referral(self.r, "override", ctx)
        with self.assertRaises(ValueError):
            transition_referral(self.r, "update", replace(self.c, expected_version=2))

    def test_same_update_and_early_withdrawal(self):
        out = transition_referral(self.r, "withdraw", replace(self.c, eta_min=5))
        self.assertEqual(out.referral.state, State.EN_ROUTE_IMMINENT)
        self.assertIn("DENIED_HARD_LOCK", out.audit)
        for cmd, ctx in [("withdraw", self.c), ("override", replace(self.head, eta_min=3))]:
            out = transition_referral(self.r, cmd, ctx)
            self.assertEqual(out.referral.state, State.WITHDRAWN)
            self.assertIsNone(out.transfer)
            self.assertEqual(out.alerts[0].type, "Dispatcher destination review")

    def test_late_override(self):
        for ctx in (self.head, replace(self.head, telemetry=None, eta_min=None, at_gate=True)):
            out = transition_referral(self.r, "override", ctx)
            self.assertEqual(out.referral.state, State.WITHDRAWN)
            self.assertEqual(out.alerts[0].type, "Stabilization Handover Alert")
            self.assertEqual(out.alerts[0].current_gate_id, "GA")
            self.assertEqual(out.transfer.type, "Critical Transfer")
            self.assertEqual(out.transfer.status, "PENDING")
            self.assertEqual(out.transfer.current_gate_id, self.inc.active_gate_id)
            self.assertEqual(out.priority, critical_transfer_priority(NOW, out.transfer.id))
            self.assertIs(type(out.priority[0]), int)
            self.assertEqual(out.priority[0], 0)
            queues = {"ER_B": IndexedMinHeap.from_items([("routine", (2, NOW, "x"))])}
            route, expiry = IndexedMinHeap(), IndexedMinHeap()
            self.assertTrue(enqueue_transfer(out, queues))
            self.assertFalse(enqueue_transfer(out, queues))
            self.assertEqual(queues["ER_B"].pop(), (out.transfer.id, out.priority))
            self.assertEqual(len(queues["ER_B"]), 1)
            self.assertFalse(route or expiry)

    def test_replay_and_blocked_backup(self):
        first = transition_referral(self.r, "override", self.head)
        replay = transition_referral(self.r, "override", self.head)
        self.assertEqual(first, replay)
        queues = {}
        self.assertTrue(enqueue_transfer(first, queues))
        self.assertFalse(enqueue_transfer(replay, queues))
        self.assertEqual(len(queues["ER_B"]), 1)
        graph = load_graph(DATA)
        graph.add_edge("J17", "GB", 0.5, closed=True)
        ctx = replace(self.head, graph=graph.snapshot())
        result = transition_referral(self.r, "override", ctx)
        self.assertIsNone(result.transfer)
        self.assertEqual(result.alerts[-1].type, "Unresolved critical referral")

    def test_expiry_and_utc(self):
        expired = replace(self.r, expires_at=NOW, state=State.EN_ROUTE_IMMINENT)
        out = transition_referral(expired, "update", self.c)
        self.assertEqual(out.referral.state, State.EN_ROUTE_IMMINENT)
        self.assertEqual(out.alerts[0].type, "Deadline review")
        with self.assertRaises(ValueError):
            critical_transfer_priority(NOW.replace(tzinfo=None), "k")
        with self.assertRaises(ValueError):
            transition_referral(replace(expired, state=State.PENDING), "acknowledge", self.c)

    def test_driver_and_dispatcher(self):
        for role in (Role.DRIVER, Role.DISPATCHER):
            valid = replace(self.c, role=role, site=None, eta_min=5)
            out = transition_referral(self.r, "update", valid)
            self.assertEqual(out.referral.state, State.EN_ROUTE_IMMINENT)
        wrong = replace(self.c, role=Role.DRIVER, telemetry=self.t._replace(crew_id="CREW_3"))
        with self.assertRaises(PermissionError):
            transition_referral(self.r, "update", wrong)

    def test_no_backup(self):
        for b in (None, self.s, replace(self.c.backup, staffed_slots=0),
                  replace(self.c.backup, service="OTHER")):
            out = transition_referral(self.r, "override", replace(self.head, backup=b))
            self.assertIsNone(out.transfer)
            self.assertEqual([a.type for a in out.alerts],
                             ["Stabilization Handover Alert", "Unresolved critical referral"])
            self.assertFalse(enqueue_transfer(out, {}))


if __name__ == "__main__":
    unittest.main()
