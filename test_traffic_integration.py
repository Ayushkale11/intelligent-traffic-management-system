"""Local regression checks. No database writes, external requests or model downloads."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
import torch

ROOT = Path(__file__).resolve().parent
_TEST_AUDIT_DIR = tempfile.TemporaryDirectory(prefix="edi_audit_suite_")
os.environ["SIGNAL_AUDIT_DB_PATH"] = os.path.join(_TEST_AUDIT_DIR.name, "signal_audit.db")
sys.path[:0] = [str(ROOT / "Green Corridor/Vichaar2/backend"), str(ROOT / "TrafficVoilationMonitoring-main")]
import app
import detector


class CorridorTests(unittest.TestCase):
    def setUp(self):
        for cache in (app.CAMERA_DEMAND_STORE, app.LATEST_JUNCTION_SIGNALS, app.JUNCTION_CONTROLLERS,
                      app.NORMAL_CONTROLLERS, app.CORRIDOR_QUEUES, app.ROUTE_CACHE):
            cache.clear()
        app.SAFETY_EVENTS.clear()
        app.MMU_FAULT_COUNT = 0
        app.ACTIVE_POLICY_MODE = "density_fair"
        self.client = app.app.test_client()
        self.url = "/get-corridor-signals"
        self.feed = {"junction_id": "J0", "queues": {"N": 2}, "waits": {"N": 60}}

    def tick(self):
        response = self.client.post(self.url, json={"junctions": [{"id": 0, "n_queue": 0, "s_queue": 20}]})
        return response.get_json()["signals"][0]

    def test_signal_lookup_rejects_timestamp_before_retained_history(self):
        # Simulate a pruned chain with a genuinely signed entry (anchor_seq=8, not genesis).
        store = {"J0": {"anchor_hash": "a" * 64, "anchor_seq": 8, "next_seq": 8, "last_state_sig": None, "entries": []}}
        app.append_signal_audit("J0", "GREEN", ["N"], [], "density_fair", True, ts_ms=2000, audit_store=store)
        before = app.lookup_signal_at_time("J0", 1999, audit_store=store)
        self.assertEqual(before["signal_state"], "UNKNOWN")
        self.assertEqual(before["verification_status"], "UNKNOWN")
        self.assertEqual(before["reason"], "before_retained_history")
        self.assertIsNone(before["proof"])
        result = app.lookup_signal_at_time("J0", 2000, audit_store=store)
        self.assertIsNotNone(result)
        self.assertEqual(result["signal_state"], "GREEN")
        self.assertEqual(result["verification_status"], "VERIFIED")

    def test_feed_and_signal(self):
        self.client.post(self.url, json=self.feed)
        self.assertFalse(app.LATEST_JUNCTION_SIGNALS)
        decision = self.tick()
        self.assertEqual(decision["active_approach"], "N")
        self.assertEqual(decision["approach_queues"]["S"], 20)
        for approach, expected in (("N", "GREEN"), ("S", "RED")):
            state = self.client.get("/signal-state/J0?approach=" + approach).get_json()
            self.assertEqual(state["signal_state"], expected)
        app.LATEST_JUNCTION_SIGNALS["0"]["updated_at"] -= 10
        self.assertEqual(self.client.get("/signal-state/J0?approach=S").json["signal_state"], "UNKNOWN")

    def test_pause_expiry_and_invalid_data(self):
        self.client.post("/camera-demand", json=self.feed)
        self.client.post("/camera-demand/toggle", json={"enabled": False})
        self.client.post(self.url, json=self.feed)
        self.assertEqual(self.tick()["demand_source"], "simulated")
        app.CAMERA_DEMAND_STORE["0"]["updated_at"] -= 150
        self.client.post("/camera-demand/toggle", json={"enabled": True})
        self.assertEqual(self.tick()["demand_source"], "simulated")
        self.assertEqual(self.client.post(self.url, json={"queues": {"N": "nan"}}).status_code, 400)

    def test_emergency_priority(self):
        self.client.post(self.url, json=self.feed)
        result = self.client.post(self.url, json={
            "junctions": [{"id": 0, "lat": 1, "lng": 1}],
            "amb_active": True, "amb_lat": 1, "amb_lng": 1,
            "route_coordinates": [[1, 1], [1, 1.001]], "speed_mps": 10,
        }).json
        self.assertEqual(result["signals"][0]["mode"], "RULE_HARD_LOCK")

    def test_policy_modes_and_benchmark(self):
        self.assertEqual(self.client.post("/policy-mode", json={"policy_mode": "unknown"}).status_code, 400)
        self.assertEqual(self.client.post("/policy-mode", json={"policy_mode": "fixed_time"}).status_code, 200)
        r1 = self.client.post(self.url, json={
            "dt_s": 1.0,
            "junctions": [{"id": 0, "n_queue": 1, "s_queue": 1, "e_queue": 25, "w_queue": 25}],
        }).get_json()["signals"][0]
        self.assertEqual(r1["mode"], "FIXED_TIME")
        self.assertEqual(r1["green_approaches"], ["N", "S"])
        r2 = self.client.post(self.url, json={
            "dt_s": 15.0,
            "junctions": [{"id": 0, "n_queue": 1, "s_queue": 1, "e_queue": 25, "w_queue": 25}],
        }).get_json()["signals"][0]
        # Safe phase transition must pass through YELLOW -> ALL_RED -> GREEN
        self.assertEqual(r2["phase_color"], "YELLOW")
        self.assertEqual(r2["yellow_approaches"], ["N", "S"])
        self.assertEqual(r2["green_approaches"], [])
        self.assertEqual(self.client.get("/signal-state/J0?approach=N").get_json()["signal_state"], "YELLOW")

        r3_ar = self.client.post(self.url, json={
            "dt_s": 3.0,
            "junctions": [{"id": 0, "n_queue": 1, "s_queue": 1, "e_queue": 25, "w_queue": 25}],
        }).get_json()["signals"][0]
        self.assertEqual(r3_ar["phase_color"], "ALL_RED")
        self.assertEqual(r3_ar["green_approaches"], [])
        self.assertEqual(self.client.get("/signal-state/J0?approach=E").get_json()["signal_state"], "ALL_RED")

        r4 = self.client.post(self.url, json={
            "dt_s": 2.0,
            "junctions": [{"id": 0, "n_queue": 1, "s_queue": 1, "e_queue": 25, "w_queue": 25}],
        }).get_json()["signals"][0]
        self.assertEqual(r4["phase_color"], "GREEN")
        self.assertEqual(r4["green_approaches"], ["E", "W"])
        self.client.post("/policy-mode", json={"policy_mode": "density_fair"})

        bench = self.client.get("/benchmark-policies?steps=80&seed=42")
        self.assertEqual(bench.status_code, 200)
        results = bench.get_json()["results"]
        self.assertEqual(len(results), 12)
        self.assertTrue(all(x["ambulance_trip_s"] is None for x in results))
        self.assertTrue(all(x["trip_time_saved_vs_fixed_s"] is None for x in results))
        self.assertEqual(self.client.get("/benchmark-policies?steps=bad").status_code, 400)
        corridor = [x for x in results if x["green_corridor"]]
        self.assertTrue(all(x["ambulance_delay_s"] <= results[0]["ambulance_delay_s"] for x in corridor))

        self.assertEqual(self.client.post("/policy-mode", json={"policy_mode": "ppo_v3"}).status_code, 200)
        r3 = self.client.post(self.url, json={
            "dt_s": 1.0,
            "junctions": [{"id": i, "n_queue": 15, "s_queue": 15, "e_queue": 1, "w_queue": 1} for i in range(4)],
        }).get_json()["signals"]
        self.assertEqual(len(r3), 4)
        self.client.post("/policy-mode", json={"policy_mode": "density_fair"})

    def test_reservation_survives_eta_change_then_releases(self):
        ns = {"id": "ns", "lat": -0.0005, "lng": 0, "speed_mps": 10,
              "route_coordinates": [[-0.001, 0], [0.001, 0]]}
        ew = {"id": "ew", "lat": 0, "lng": -0.001, "speed_mps": 10,
              "route_coordinates": [[0, -0.001], [0, 0.001]]}

        def grant(*vehicles):
            data = self.client.post(self.url, json={
                "junctions": [{"id": 0, "lat": 0, "lng": 0}],
                "ambulances": list(vehicles),
            }).json
            return data["signals"][0]["granted_ambulance"]

        self.assertEqual(grant(ns, ew), "ns")
        ns["speed_mps"] = 0
        ew["lng"] = -0.0002
        self.assertEqual(grant(ew, ns), "ns")
        ns["lat"] = 0.00005
        self.assertEqual(grant(ns, ew), "ns")
        ns["lat"] = 0.0002
        self.assertEqual(grant(ns, ew), "ew")
        self.assertIsNone(grant())

    def test_shadow_controller_is_independent(self):
        payload = {"start_trip": True, "compare_trip": True, "policy_mode": "fixed_time",
                   "junctions": [{"id": 1, "lat": 0, "lng": 0}],
                   "amb_active": True, "amb_lng": -0.0004, "speed_mps": 10,
                   "route_coordinates": [[0, -0.0004], [0, 0.001]]}
        sig = self.client.post(self.url, json=payload).json["signals"][0]
        self.assertEqual(sig["green_approaches"], ["E", "W"])
        self.assertEqual(sig["normal"]["green_approaches"], ["N", "S"])
        self.assertFalse(app.NORMAL_CONTROLLERS[1]["was_emergency"])
        self.assertTrue(app.JUNCTION_CONTROLLERS[1]["was_emergency"])

    def test_ppo_observation_and_slot_mapping(self):
        q = dict(zip(app.APPROACHES, [3, 6, 9, 12]))
        w = dict.fromkeys(app.APPROACHES, 23)
        with patch.object(app, "get_ppo_model") as model:
            model.return_value.predict.return_value = (1, None)
            app.step_ppo_controller(0, q, w, 1, app.SIGNAL_CONFIG, stateful=False)
            obs = model.return_value.predict.call_args.args[0]
            np.testing.assert_allclose(obs[4:8], [.1, .2, .3, .4])
        with patch.object(app, "get_ppo_v3_model") as model:
            model.return_value.predict.return_value = ([0, 1, 0, 1], None)
            results = app.step_ppo_v3_batch([(i, q, w) for i in range(4)], 1,
                                            app.SIGNAL_CONFIG, stateful=False, overridden={0})
            self.assertNotIn(0, results)
            self.assertEqual(results[1]["green_approaches"], ["E", "W"])

    def test_multi_ambulance_conflict_resolution(self):
        result = self.client.post(self.url, json={
            "junctions": [{"id": 0, "lat": 33.75, "lng": -84.39}],
            "ambulances": [
                {
                    "id": "AMB-NS", "lat": 33.7495, "lng": -84.39, "heading": 0, "speed_mps": 10.0,
                    "route_coordinates": [[33.7495, -84.39], [33.7505, -84.39]],
                },
                {
                    "id": "AMB-EW", "lat": 33.75, "lng": -84.3910, "heading": 90, "speed_mps": 10.0,
                    "route_coordinates": [[33.75, -84.3910], [33.75, -84.3890]],
                },
            ],
        }).get_json()
        conflicts = result["corridor_summary"]["conflicts"]
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["winner_ambulance"], "AMB-NS")
        self.assertEqual(conflicts[0]["deferred_ambulance"], "AMB-EW")
        self.assertEqual(result["signals"][0]["green_approaches"], ["N", "S"])

    def test_mmu_conflict_monitor_forces_all_red(self):
        state = app._new_junction_state()
        res = app.apply_safety_interlock(0, state, ["N", "E"], 1.0, app.resolve_signal_config())
        self.assertFalse(res["mmu_ok"])
        self.assertEqual(res["phase_color"], "ALL_RED")
        self.assertEqual(res["green_approaches"], [])
        self.assertEqual(app.MMU_FAULT_COUNT, 1)
        status = self.client.get("/safety-status").get_json()
        self.assertEqual(status["mmu_fault_count"], 1)
        self.assertEqual(status["recent_events"][-1]["type"], "MMU_CONFLICT_FAULT")

    def test_failsafe_recovery_and_spillback(self):
        # 1. Expired camera feed triggers FAILSAFE_LOCAL mode
        self.client.post("/camera-demand", json=self.feed)
        app.CAMERA_DEMAND_STORE["0"]["updated_at"] -= 150
        sig = self.tick()
        self.assertEqual(sig["demand_source"], "simulated")
        self.assertEqual(sig["controller_health"], "FAILSAFE_LOCAL")
        self.assertEqual(sig["fallback_reason"], "camera_feed_expired")

        # 2. Emergency preemption release activates post-corridor recovery window
        app.CAMERA_DEMAND_STORE.clear()
        self.client.post(self.url, json={
            "junctions": [{"id": 5, "lat": 0, "lng": 0}],
            "amb_active": True, "amb_lat": 0, "amb_lng": 0,
            "route_coordinates": [[0, 0], [0.001, 0]], "speed_mps": 10,
        })
        released = self.client.post(self.url, json={
            "junctions": [{"id": 5, "lat": 0, "lng": 0, "n_queue": 4, "e_queue": 10}],
            "amb_active": False, "dt_s": 1.0,
        }).get_json()["signals"][0]
        self.assertTrue(released["recovery_active"])
        self.assertGreater(released["recovery_remaining_s"], 0.0)

        # 3. Anti-spillback gates downstream-blocked approaches red / holds ALL_RED
        held = self.client.post(self.url, json={
            "junctions": [{
                "id": 9, "n_queue": 10, "s_queue": 0, "e_queue": 0, "w_queue": 0,
                "downstream_occupancy": {"N": 0.96},
            }],
        }).get_json()["signals"][0]
        self.assertEqual(held["spillback_gated"], ["N"])
        self.assertEqual(held["mode"], "SPILLBACK_HOLD")
        self.assertEqual(held["phase_color"], "ALL_RED")

    def test_switch_keeps_clearance_and_green_clock(self):
        def tick(policy, dt, jid):
            return self.client.post(self.url, json={
                "junctions": [{"id": jid, "e_queue": 12, "n_queue": 1}],
                "config": {"enable_clearance": False, "yellow_s": 0, "all_red_s": 0},
                "policy_mode": policy, "dt_s": dt,
            }).json["signals"][0]
        self.assertEqual(tick("density_fair", 1, 1)["green_approaches"], ["E"])
        yellow = tick("fixed_time", 1, "J1")
        self.assertEqual(yellow["phase_color"], "YELLOW")
        self.assertEqual(yellow["clearance_remaining_s"], 3)
        self.assertGreater(yellow["approach_waits"]["N"], 0)
        self.assertEqual(tick("fixed_time", 3, 1)["phase_color"], "ALL_RED")
        green = tick("fixed_time", 2, 1)
        self.assertEqual(green["green_approaches"], ["N", "S"])
        self.assertEqual(green["remaining_green_s"], 15)

    def test_single_dispatch_and_invalid_inputs(self):
        with patch.object(app, "DISPATCH_AUTH_REQUIRED", True):
            self.assertEqual(self.client.post("/get-signal", json={"amb_active": True}).status_code, 401)
        for data in ({"ambulances": [None]}, {"junctions": [{"id": 1}, {"id": "J1"}]},
                     {"dt_s": "inf"}, {"junctions": [{"lat": "bad"}]}):
            self.assertEqual(self.client.post(self.url, json=data).status_code, 400)
        self.assertFalse(app.JUNCTION_CONTROLLERS)

    def test_emergency_spillback_and_recovery_priority(self):
        j = {"id": 0, "n_queue": 30, "w_queue": 2, "e_queue": 9, "w_wait": 40,
             "downstream_occupancy": {"S": 0.90}}
        payload = {"junctions": [j], "amb_active": True, "speed_mps": 8,
                   "route_coordinates": [[0, 0], [0.001, 0]], "policy_mode": "fixed_time"}
        held = self.client.post(self.url, json=payload).json["signals"][0]
        self.assertNotIn("S", held["green_approaches"])
        self.assertIsNone(held["granted_ambulance"])
        payload["amb_active"] = False
        for _ in range(6):
            result = self.client.post(self.url, json=payload).json["signals"][0]
        self.assertEqual(result["mode"], "CORRIDOR_RECOVERY")
        self.assertEqual(result["green_approaches"], ["W"])

    def test_expired_camera_skips_ppo_update(self):
        self.client.post("/camera-demand", json=self.feed)
        app.CAMERA_DEMAND_STORE["0"]["updated_at"] -= 150
        with patch.object(app, "get_ppo_v3_model", return_value=None):
            result = self.client.post(self.url, json={"policy_mode": "ppo_v3",
                "junctions": [{"id": 0, "e_queue": 2}]}).json["signals"][0]
        self.assertEqual(result["mode"], "FAILSAFE_LOCAL")
        self.assertEqual(result["remaining_green_s"], 15)
        self.assertEqual(result["approach_waits"]["E"], 1)

    def test_route_cache_and_linear_fallback(self):
        body = {"start": {"lat": 33.7495, "lng": -84.3895}, "end": {"lat": 33.7527, "lng": -84.3875}}
        with patch.object(app.requests, "get", side_effect=OSError("offline")):
            fb = self.client.post("/get-route", json=body).get_json()
        self.assertEqual(fb["route_source"], "fallback_linear")
        self.assertGreater(len(fb["routes"][0]["geometry"]["coordinates"]), 2)

        ok_resp = SimpleNamespace(status_code=200, json=lambda: {
            "code": "Ok", "routes": [{"geometry": {"type": "LineString", "coordinates": [[-84.3895, 33.7495], [-84.3875, 33.7527]]}}]
        })
        with patch.object(app.requests, "get", return_value=ok_resp):
            live = self.client.post("/get-route", json=body).get_json()
        self.assertEqual(live["route_source"], "osrm")
        with patch.object(app.requests, "get", side_effect=OSError("offline")):
            cached = self.client.post("/get-route", json=body).get_json()
        self.assertEqual(cached["route_source"], "cache")

    def test_driver_auth_and_dispatch_tokens(self):
        app.REVOKED_DISPATCH_TOKENS.clear()
        self.assertEqual(self.client.post("/auth/driver-login", json={"driver_id": "driver1", "password": "wrong"}).status_code, 401)
        login = self.client.post("/auth/driver-login", json={"driver_id": "driver1", "password": "1234"})
        self.assertEqual(login.status_code, 200)
        token = login.get_json()["dispatch_token"]
        self.assertEqual(self.client.get("/auth/driver-me", headers={"Authorization": f"Bearer {token}"}).status_code, 200)

        emerg_payload = {
            "junctions": [{"id": 0, "lat": 0, "lng": 0}],
            "amb_active": True, "amb_lat": 0, "amb_lng": 0,
            "route_coordinates": [[0, 0], [0.001, 0]], "speed_mps": 10,
        }
        # Bad token is always rejected
        self.assertEqual(
            self.client.post(self.url, json=emerg_payload, headers={"Authorization": "Bearer bad|sig"}).status_code,
            401,
        )
        # When DISPATCH_AUTH_REQUIRED is on, unsigned emergency preemption is rejected
        anon = app.app.test_client()
        with patch.object(app, "DISPATCH_AUTH_REQUIRED", True):
            self.assertEqual(anon.post(self.url, json=emerg_payload).status_code, 401)
            ok_cookie = self.client.post(self.url, json=emerg_payload)
            self.assertEqual(ok_cookie.status_code, 200)
            ok_bearer = anon.post(self.url, json=emerg_payload, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(ok_bearer.status_code, 200)
        # Logout revokes the token
        self.client.post("/auth/driver-logout", headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(anon.get("/auth/driver-me", headers={"Authorization": f"Bearer {token}"}).status_code, 401)
        self.assertEqual(self.client.get("/auth/driver-me").status_code, 401)

    def test_signal_audit_chain_and_skew_lookup(self):
        orig_db = app.SIGNAL_AUDIT_DB_PATH
        try:
            with tempfile.TemporaryDirectory() as tmp:
                app._reinit_signal_audit_store(os.path.join(tmp, "audit.db"), max_entries=5000)
                e0 = app.append_signal_audit("0", "GREEN", ["N", "S"], [], "DENSITY_FAIR", True, ts_ms=10000)
                e1 = app.append_signal_audit("0", "YELLOW", [], ["N", "S"], "DENSITY_FAIR", True, ts_ms=25000)
                self.assertEqual(e1["prev_hash"], e0["entry_hash"])
                # Duplicate identical state is deduplicated
                e1_dup = app.append_signal_audit("0", "YELLOW", [], ["N", "S"], "DENSITY_FAIR", True, ts_ms=25500)
                self.assertEqual(e1_dup["seq"], e1["seq"])
                app.append_signal_audit("0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=28000)

                ver = self.client.get("/signal-audit/J0/verify").get_json()
                self.assertTrue(ver["chain_valid"])
                self.assertEqual(ver["entry_count"], 3)

                # Unambiguous GREEN lookup well inside phase
                ok_lookup = self.client.get("/signal-state/J0?approach=N&at_ts_ms=15000&skew_ms=250").get_json()
                self.assertEqual(ok_lookup["signal_state"], "GREEN")
                self.assertFalse(ok_lookup["ambiguous_transition"])
                self.assertEqual(ok_lookup["signal_proof"]["entry_hash"], e0["entry_hash"])

                # Boundary lookup within ±250ms of transition flags AMBIGUOUS_TRANSITION
                amb_lookup = self.client.get("/signal-state/J0?approach=N&at_ts_ms=25100&skew_ms=250").get_json()
                self.assertEqual(amb_lookup["signal_state"], "AMBIGUOUS_TRANSITION")
                self.assertTrue(amb_lookup["ambiguous_transition"])

                # Verify-entry endpoint accepts valid entry and rejects tampered entry
                self.assertEqual(self.client.post("/signal-audit/verify-entry", json=e1).status_code, 200)
                bad = dict(e1)
                bad["phase_color"] = "GREEN"
                self.assertEqual(self.client.post("/signal-audit/verify-entry", json=bad).status_code, 409)

                # Tampering with stored chain breaks verification
                app.SIGNAL_AUDIT_LOGS["0"]["entries"][1]["ts_ms"] += 1
                broken = self.client.get("/signal-audit/J0/verify").get_json()
                self.assertFalse(broken["chain_valid"])
                self.assertEqual(broken["broken_seq"], 1)
        finally:
            app._reinit_signal_audit_store(orig_db)

    def test_actuated_max_pressure_and_fairness_benchmark(self):
        cfg = app.resolve_signal_config()
        q = {"N": 12.0, "S": 10.0, "E": 1.0, "W": 0.0}
        w = {"N": 0.0, "S": 0.0, "E": 0.0, "W": 0.0}
        act = app.step_active_policy("actuated", 0, q, w, 1.0, cfg, stateful=False)
        mp = app.step_active_policy("max_pressure", 0, q, w, 1.0, cfg, stateful=False)
        self.assertEqual(act["policy_tag"], "ACTUATED")
        self.assertEqual(mp["policy_tag"], "MAX_PRESSURE")
        self.assertEqual(set(mp["green_approaches"]), {"N", "S"})

        # Backpressure flips phase when downstream NS approaches are heavily saturated
        mp_sat = app.step_active_policy(
            "max_pressure", 0, {"N": 5.0, "S": 5.0, "E": 4.0, "W": 4.0}, w, 1.0, cfg,
            stateful=False, downstream_queues={"N": 20.0, "S": 20.0, "E": 0.0, "W": 0.0},
        )
        self.assertEqual(set(mp_sat["green_approaches"]), {"E", "W"})

        from benchmark_policies import run_policy_benchmark, _jains_fairness
        self.assertAlmostEqual(_jains_fairness([10, 10, 10, 10]), 1.0, places=4)
        self.assertLess(_jains_fairness([100, 0, 0, 0]), 0.3)
        res = run_policy_benchmark(steps=60, seed=7)
        modes = {r["policy_mode"] for r in res["results"]}
        self.assertTrue({"fixed_time", "actuated", "max_pressure", "density_fair"}.issubset(modes))

    def test_historical_audit_edge_cases_and_rotation(self):
        store = {}
        with patch.object(app, "SIGNAL_AUDIT_MAX_ENTRIES", 50):
            # Populate 55 alternating entries -> rotates oldest 5 and updates anchor_hash / anchor_seq
            for i in range(55):
                color = "GREEN" if i % 2 == 0 else "ALL_RED"
                greens = ["N", "S"] if i % 2 == 0 else []
                app.append_signal_audit("7", color, greens, [], "DENSITY_FAIR", True, ts_ms=10000 + i * 1000, audit_store=store)
            ver = app.verify_signal_chain("7", audit_store=store)
            self.assertTrue(ver["chain_valid"])
            self.assertEqual(ver["entry_count"], 50)
            self.assertEqual(ver["anchor_seq"], 5)

            # Before retained history fails closed with UNKNOWN
            before = app.lookup_signal_at_time("7", 12000, approach="N", skew_ms=100, audit_store=store)
            self.assertEqual(before["signal_state"], "UNKNOWN")
            self.assertEqual(before["verification_status"], "UNKNOWN")
            self.assertEqual(before["reason"], "before_retained_history")
            self.assertIsNone(before["proof"])

            # Stale timestamp after latest entry fails closed when max_stale_ms is enforced
            after = app.lookup_signal_at_time("7", 100000, approach="N", skew_ms=100, max_stale_ms=5000, audit_store=store)
            self.assertEqual(after["signal_state"], "UNKNOWN")
            self.assertEqual(after["reason"], "after_retained_history_stale")

            # Exact transition boundary triggers AMBIGUOUS_TRANSITION
            exact = app.lookup_signal_at_time("7", 20000, approach="N", skew_ms=250, audit_store=store)
            self.assertEqual(exact["signal_state"], "AMBIGUOUS_TRANSITION")
            self.assertEqual(exact["verification_status"], "AMBIGUOUS")

            # Unknown junction returns None
            self.assertIsNone(app.lookup_signal_at_time("999", 20000, approach="N", audit_store=store))

            # Missing entry (gap in seq) is detected by chain verification & lookup returns INVALID
            missing_store = {"7": {**store["7"], "entries": store["7"]["entries"][:5] + store["7"]["entries"][6:]}}
            bad_missing = app.lookup_signal_at_time("7", 25000, approach="N", audit_store=missing_store)
            self.assertEqual(bad_missing["verification_status"], "INVALID")
            self.assertEqual(bad_missing["signal_state"], "UNKNOWN")

            # Duplicate sequence number is detected
            dup_entries = list(store["7"]["entries"])
            dup_entries.insert(3, dict(dup_entries[2]))
            dup_store = {"7": {**store["7"], "entries": dup_entries}}
            self.assertFalse(app.verify_signal_chain("7", audit_store=dup_store)["chain_valid"])

            # Invalid HMAC signature fails closed
            bad_sig_entries = [dict(e) for e in store["7"]["entries"]]
            bad_sig_entries[2]["sig"] = "0" * 64
            bad_sig_store = {"7": {**store["7"], "entries": bad_sig_entries}}
            res_sig = app.lookup_signal_at_time("7", 25000, approach="N", audit_store=bad_sig_store)
            self.assertEqual(res_sig["verification_status"], "INVALID")
            self.assertIsNone(res_sig["proof"])

    def test_capture_time_signal_snapshot_rules(self):
        import forvideo
        # Manual overrides are NEVER cryptographically verified
        manual = forvideo._resolve_signal_snapshot("RED", "J0", "N", at_ts_ms=1700000000000)
        self.assertEqual(manual["signal_state"], "RED")
        self.assertFalse(manual["signal_verified"])
        self.assertEqual(manual["signal_verification_status"], "UNVERIFIED")
        self.assertIsNone(manual["signal_proof"])

        # AUTO without capture timestamp MUST fail closed to UNKNOWN (never live playback poll!)
        no_ts = forvideo._resolve_signal_snapshot("AUTO", "J0", "N", at_ts_ms=None)
        self.assertEqual(no_ts["signal_state"], "UNKNOWN")
        self.assertEqual(no_ts["signal_verification_status"], "UNKNOWN")
        self.assertEqual(no_ts["reason"], "missing_capture_timestamp")

    def test_camera_demand_roi_and_disconnect_validation(self):
        sys.path.insert(0, str(ROOT / "VD"))
        import camera_demand
        with self.assertRaises(ValueError):
            camera_demand.build_rois(640, 480, {"N": [(0.1, 0.1), (0.5, 0.5)]})
        with self.assertRaises(ValueError):
            camera_demand.build_rois(640, 480, {"N": [(1.5, 0.1), (0.5, 0.5), (0.2, 0.8)]})
        with self.assertRaises(FileNotFoundError):
            camera_demand.analyze_video_demand(str(ROOT / "does_not_exist.mp4"))


class PersistentSignalAuditTests(unittest.TestCase):
    def tearDown(self):
        # Always restore clean default test DB so other tests never see a corrupt store.
        app._reinit_signal_audit_store(os.path.join(_TEST_AUDIT_DIR.name, "signal_audit.db"))

    def test_restart_persistence_and_historical_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "signal_audit.db")
            app._reinit_signal_audit_store(db_path, max_entries=5000)
            e0 = app.append_signal_audit("0", "GREEN", ["N", "S"], [], "DENSITY_FAIR", True, ts_ms=10000)
            e1 = app.append_signal_audit("0", "YELLOW", [], ["N", "S"], "DENSITY_FAIR", True, ts_ms=20000)
            e2 = app.append_signal_audit("0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=23000)
            self.assertEqual(e1["prev_hash"], e0["entry_hash"])
            self.assertEqual(e2["prev_hash"], e1["entry_hash"])

            # Simulate full service restart (wipe in-memory cache and re-open SQLite file)
            app.SIGNAL_AUDIT_LOGS.clear()
            app._reinit_signal_audit_store(db_path, max_entries=5000)
            ver = app.verify_signal_chain("0")
            self.assertTrue(ver["chain_valid"])
            self.assertEqual(ver["entry_count"], 3)
            self.assertEqual(ver["anchor_seq"], 0)
            g = app.lookup_signal_at_time("0", 15000, approach="N", skew_ms=250)
            self.assertEqual(g["signal_state"], "GREEN")
            self.assertEqual(g["verification_status"], "VERIFIED")
            ar = app.lookup_signal_at_time("0", 24000, approach="N", skew_ms=250)
            self.assertEqual(ar["signal_state"], "ALL_RED")
            self.assertEqual(ar["verification_status"], "VERIFIED")
            e3 = app.append_signal_audit("0", "GREEN", ["E", "W"], [], "DENSITY_FAIR", True, ts_ms=25000)
            self.assertEqual(e3["seq"], 3)
            self.assertEqual(e3["prev_hash"], e2["entry_hash"])

    def test_append_only_trigger_blocks_update(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "signal_audit.db")
            app._reinit_signal_audit_store(db_path, max_entries=5000)
            app.append_signal_audit("0", "GREEN", ["N"], [], "DENSITY_FAIR", True, ts_ms=1000)
            conn = sqlite3.connect(db_path)
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE signal_audit_entries SET phase_color='ALL_RED' WHERE seq=0")
            finally:
                conn.close()

    def test_corrupted_db_fails_closed_without_resetting(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "corrupt.db")
            garbage = b"NOT-A-VALID-SQLITE-DATABASE-FILE" * 8
            with open(db_path, "wb") as f:
                f.write(garbage)
            store = app._reinit_signal_audit_store(db_path, max_entries=5000)
            self.assertTrue(store.corrupt)
            ver = app.verify_signal_chain("0")
            self.assertFalse(ver["chain_valid"])
            self.assertIn("storage_corrupted", ver["reason"])
            lk = app.lookup_signal_at_time("0", 15000, approach="N")
            self.assertEqual(lk["signal_state"], "UNKNOWN")
            self.assertEqual(lk["verification_status"], "INVALID")
            self.assertIsNone(lk["proof"])
            with open(db_path, "rb") as f:
                self.assertEqual(f.read(), garbage)
            with self.assertRaises(RuntimeError):
                app.append_signal_audit("0", "GREEN", ["N"], [], "DENSITY_FAIR", True, ts_ms=2000)

    def test_sqlite_missing_entry_and_tampered_hmac_fail_closed(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "tamper.db")
            app._reinit_signal_audit_store(db_path, max_entries=5000)
            for i in range(4):
                app.append_signal_audit("0", "GREEN" if i % 2 == 0 else "ALL_RED", ["N"] if i % 2 == 0 else [], [], "DENSITY_FAIR", True, ts_ms=1000 + i * 1000)

            conn = sqlite3.connect(db_path)
            conn.execute("DELETE FROM signal_audit_entries WHERE junction_id='0' AND seq=2")
            conn.commit()
            conn.close()
            ver = app.verify_signal_chain("0")
            self.assertFalse(ver["chain_valid"])
            lk = app.lookup_signal_at_time("0", 2500, approach="N")
            self.assertEqual(lk["verification_status"], "INVALID")
            self.assertIsNone(lk["proof"])

            db_hmac = os.path.join(tmp, "hmac_tamper.db")
            app._reinit_signal_audit_store(db_hmac, max_entries=5000)
            app.append_signal_audit("0", "GREEN", ["N"], [], "DENSITY_FAIR", True, ts_ms=1000)
            app.append_signal_audit("0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=2000)
            conn = sqlite3.connect(db_hmac)
            conn.execute("DROP TRIGGER trg_signal_audit_no_update")
            conn.execute("UPDATE signal_audit_entries SET sig=? WHERE junction_id='0' AND seq=1", ("f" * 64,))
            conn.commit()
            conn.close()
            app.SIGNAL_AUDIT_LOGS.clear()
            ver2 = app.verify_signal_chain("0")
            self.assertFalse(ver2["chain_valid"])
            self.assertIn("HMAC", ver2["reason"])
            lk2 = app.lookup_signal_at_time("0", 2500, approach="N")
            self.assertEqual(lk2["verification_status"], "INVALID")
            self.assertIsNone(lk2["proof"])

    def test_sqlite_log_rotation_preserves_anchor_and_continuity(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "rotate.db")
            with patch.object(app, "SIGNAL_AUDIT_MAX_ENTRIES", 50):
                app._reinit_signal_audit_store(db_path, max_entries=50)
                for i in range(60):
                    app.append_signal_audit("3", "GREEN" if i % 2 == 0 else "ALL_RED", ["N"] if i % 2 == 0 else [], [], "DENSITY_FAIR", True, ts_ms=1000 + i * 1000)
            app.SIGNAL_AUDIT_LOGS.clear()
            app._reinit_signal_audit_store(db_path, max_entries=50)
            ver = app.verify_signal_chain("3")
            self.assertTrue(ver["chain_valid"])
            self.assertEqual(ver["entry_count"], 50)
            self.assertEqual(ver["anchor_seq"], 10)
            old_lk = app.lookup_signal_at_time("3", 5000, approach="N")
            self.assertEqual(old_lk["signal_state"], "UNKNOWN")
            self.assertEqual(old_lk["reason"], "before_retained_history")
            ok_lk = app.lookup_signal_at_time("3", 15500, approach="N", skew_ms=100)
            self.assertEqual(ok_lk["verification_status"], "VERIFIED")

    def test_concurrent_appends_preserve_unique_seq_and_chain(self):
        import threading
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "concurrent.db")
            app._reinit_signal_audit_store(db_path, max_entries=5000)
            errors = []
            def worker(tid):
                try:
                    for k in range(15):
                        color = "GREEN" if (tid + k) % 2 == 0 else "ALL_RED"
                        greens = ["N"] if color == "GREEN" else []
                        app.append_signal_audit("5", color, greens, [], f"T{tid}_{k}", True)
                except Exception as exc:
                    errors.append(exc)
            threads = [threading.Thread(target=worker, args=(t,)) for t in range(8)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            self.assertEqual(errors, [])
            ver = app.verify_signal_chain("5")
            self.assertTrue(ver["chain_valid"], ver)
            self.assertEqual(ver["entry_count"], 120)
            seqs = [e["seq"] for e in app.SIGNAL_AUDIT_LOGS["5"]["entries"]]
            self.assertEqual(seqs, list(range(120)))


class CrossingTests(unittest.TestCase):
    def run_clip(self, signals, direction="down"):
        def tracked(y):
            boxes = SimpleNamespace(xyxy=torch.tensor([[10, 10, 60, y]]), cls=torch.tensor([2]),
                                    conf=torch.tensor([0.95]), id=torch.tensor([7]))
            return [SimpleNamespace(boxes=boxes)]

        with tempfile.TemporaryDirectory() as directory:
            src = directory + "/in.mp4"
            writer = cv2.VideoWriter(src, cv2.VideoWriter_fourcc(*"mp4v"), 10, (100, 100))
            for _ in signals:
                writer.write(np.zeros((100, 100, 3), np.uint8))
            writer.release()
            with patch.object(detector, "get_models", return_value={"mode": "custom"}), \
                 patch.object(detector, "YOLO") as yolo, \
                 patch.object(detector, "_run_frame_detectors", return_value=([], [], [], [], [])), \
                 patch.object(detector, "_transcode_to_h264", side_effect=OSError):
                yolo.return_value.track.side_effect = [tracked(y) for y in (40, 60, 40, 60)]
                return detector.process_video_file(
                    src, directory + "/out.mp4", frame_stride=1, stop_line_ratio=0.5,
                    direction=direction, signal_provider=iter(signals).__next__,
                )["violations"]

    def test_direction_dedup_and_unreadable_plate(self):
        events = self.run_clip(["RED"] * 4)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["frame"], 1)
        self.assertEqual(events[0]["plate_text"], "")
        self.assertEqual(self.run_clip(["RED"] * 4, "up")[0]["frame"], 2)

    def test_no_crossing_across_phase_change(self):
        for state in ("GREEN", "YELLOW", "UNKNOWN"):
            self.assertFalse(self.run_clip([state, "RED"]))
            self.assertFalse(self.run_clip([state, state]))

    def test_distinct_offenses(self):
        events = [{"plate_text": "AB1234", "violation_type": "Red Light Violation", "confidence": 0.8}]
        detector._record_unique_plate(events, dict(events[0], violation_type="Without Helmet"))
        self.assertEqual(len(events), 2)


class TestAuditSecurityPhase3(unittest.TestCase):
    """Phase 3 audit-log security tests (tail truncation, meta HMAC, rollback, replay)."""

    def setUp(self):
        self.orig_db = app.SIGNAL_AUDIT_DB_PATH
        self.orig_cp = app.SIGNAL_AUDIT_CHECKPOINT_PATH
        self.client = app.app.test_client()

    def tearDown(self):
        app.SIGNAL_AUDIT_LOGS.clear()
        app._reinit_signal_audit_store(self.orig_db, checkpoint_path=self.orig_cp)

    def test_tail_truncation_detected(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "tail.db")
            app._reinit_signal_audit_store(db_path, max_entries=5000)
            for i in range(5):
                app.append_signal_audit(
                    "9", "GREEN" if i % 2 == 0 else "ALL_RED",
                    ["N"] if i % 2 == 0 else [], [], "DENSITY_FAIR", True, ts_ms=1000 + i * 1000,
                )
            self.assertTrue(app.verify_signal_chain("9")["chain_valid"])
            # Delete the last k=2 rows directly from SQLite
            conn = sqlite3.connect(db_path)
            conn.execute("DELETE FROM signal_audit_entries WHERE junction_id='9' AND seq >= 3")
            conn.commit()
            conn.close()
            app.SIGNAL_AUDIT_LOGS.clear()
            ver = app.verify_signal_chain("9")
            self.assertFalse(ver["chain_valid"])
            self.assertIn("tail truncation", ver["reason"])
            lk = app.lookup_signal_at_time("9", 2500, approach="N")
            self.assertEqual(lk["verification_status"], "INVALID")
            self.assertEqual(lk["signal_state"], "UNKNOWN")

    def test_meta_next_seq_tampering_detected(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "meta.db")
            app._reinit_signal_audit_store(db_path, max_entries=5000)
            app.append_signal_audit("8", "GREEN", ["N"], [], "DENSITY_FAIR", True, ts_ms=1000)
            app.append_signal_audit("8", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=2000)
            self.assertTrue(app.verify_signal_chain("8")["chain_valid"])
            conn = sqlite3.connect(db_path)
            conn.execute("UPDATE signal_audit_meta SET next_seq = 99 WHERE junction_id='8'")
            conn.commit()
            conn.close()
            app.SIGNAL_AUDIT_LOGS.clear()
            ver = app.verify_signal_chain("8")
            self.assertFalse(ver["chain_valid"])
            # Tail check fires first (head_seq 1 != next_seq - 1 = 98)
            self.assertIn(ver["reason"], ("tail truncation detected", "meta signature mismatch"))

            # Also test deleting last row AND editing next_seq to match (bypasses tail check, caught by meta_sig!)
            conn = sqlite3.connect(db_path)
            conn.execute("DELETE FROM signal_audit_entries WHERE junction_id='8' AND seq=1")
            conn.execute("UPDATE signal_audit_meta SET next_seq = 1 WHERE junction_id='8'")
            conn.commit()
            conn.close()
            app.SIGNAL_AUDIT_LOGS.clear()
            ver2 = app.verify_signal_chain("8")
            self.assertFalse(ver2["chain_valid"])
            self.assertEqual(ver2["reason"], "meta signature mismatch")

    def test_rollback_undetected_without_checkpoint_and_detected_with_checkpoint(self):
        import shutil
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "rb.db")
            bak_path = os.path.join(tmp, "rb_old.db")
            cp_path = os.path.join(tmp, "checkpoint.json")
            # 1) Create DB at seq=0..1 with external checkpoint enabled
            app._reinit_signal_audit_store(db_path, max_entries=5000, checkpoint_path=cp_path)
            app.append_signal_audit("7", "GREEN", ["N"], [], "DENSITY_FAIR", True, ts_ms=1000)
            app.append_signal_audit("7", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=2000)
            # Snapshot consistent old DB copy (checkpoint WAL first via close/copy)
            shutil.copy2(db_path, bak_path)
            # 2) Advance live DB and checkpoint to seq=3
            app.append_signal_audit("7", "GREEN", ["E"], [], "DENSITY_FAIR", True, ts_ms=3000)
            app.append_signal_audit("7", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=4000)
            self.assertTrue(app.verify_signal_chain("7")["chain_valid"])

            # 3) Overwrite DB with old snapshot (remove WAL/SHM sidecars)
            for suffix in ("-wal", "-shm"):
                if os.path.exists(db_path + suffix):
                    os.remove(db_path + suffix)
            shutil.copy2(bak_path, db_path)

            # WITHOUT external checkpoint: rollback appears internally valid (documented limitation)
            app.SIGNAL_AUDIT_LOGS.clear()
            app._reinit_signal_audit_store(db_path, max_entries=5000, checkpoint_path=None)
            ver_no_cp = app.verify_signal_chain("7")
            self.assertTrue(ver_no_cp["chain_valid"])

            # WITH external checkpoint: rollback IS detected and fails closed
            app.SIGNAL_AUDIT_LOGS.clear()
            app._reinit_signal_audit_store(db_path, max_entries=5000, checkpoint_path=cp_path)
            ver_cp = app.verify_signal_chain("7")
            self.assertFalse(ver_cp["chain_valid"])
            self.assertIn("rollback detected", ver_cp["reason"])

    def test_replayed_dispatch_token_after_logout_rejected(self):
        app.REVOKED_DISPATCH_TOKENS.clear()
        login = self.client.post("/auth/driver-login", json={"driver_id": "driver1", "password": "1234"})
        self.assertEqual(login.status_code, 200)
        token = login.get_json()["dispatch_token"]
        self.client.post("/auth/driver-logout", headers={"Authorization": f"Bearer {token}"})
        emerg_payload = {
            "junctions": [{"id": 0, "lat": 0, "lng": 0}],
            "amb_active": True, "amb_lat": 0, "amb_lng": 0,
            "route_coordinates": [[0, 0], [0.001, 0]], "speed_mps": 10,
        }
        anon = app.app.test_client()
        with patch.object(app, "DISPATCH_AUTH_REQUIRED", True):
            resp = anon.post("/get-corridor-signals", json=emerg_payload, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(resp.status_code, 401)

    def test_replayed_emergency_request_within_token_ttl_observed_behavior(self):
        """
        Records actual server behavior when an identical signed emergency request
        is replayed within token TTL (stateless HMAC token has no per-request nonce).
        """
        app.REVOKED_DISPATCH_TOKENS.clear()
        login = self.client.post("/auth/driver-login", json={"driver_id": "driver1", "password": "1234"})
        token = login.get_json()["dispatch_token"]
        emerg_payload = {
            "junctions": [{"id": 0, "lat": 0, "lng": 0}],
            "amb_active": True, "amb_lat": 0, "amb_lng": 0,
            "route_coordinates": [[0, 0], [0.001, 0]], "speed_mps": 10,
        }
        anon = app.app.test_client()
        with patch.object(app, "DISPATCH_AUTH_REQUIRED", True):
            r1 = anon.post("/get-corridor-signals", json=emerg_payload, headers={"Authorization": f"Bearer {token}"})
            r2 = anon.post("/get-corridor-signals", json=emerg_payload, headers={"Authorization": f"Bearer {token}"})
        # Actual current behavior (without request_nonce): BOTH are accepted (200).
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 200)

    def test_replay_impact_and_nonce_mitigation(self):
        """
        Phase 3c: characterize replay impact on corridor queue / ETA, confirm
        default TTL is shortened to 900 s, and verify nonce+timestamp protection.
        """
        import time
        self.assertEqual(app.DISPATCH_TOKEN_TTL_S, 900)
        app.REVOKED_DISPATCH_TOKENS.clear()
        app.REPLAY_CACHE.clear()
        app.CORRIDOR_QUEUES.clear()
        login = self.client.post("/auth/driver-login", json={"driver_id": "driver1", "password": "1234"})
        token = login.get_json()["dispatch_token"]
        anon = app.app.test_client()
        now_ts = time.time()

        # First nonced emergency request -> accepted (200)
        p1 = {
            "junctions": [{"id": 0, "lat": 0.0005, "lng": 0}],
            "ambulances": [{"id": "AMB-1", "lat": 0, "lng": 0, "route_coordinates": [[0, 0], [0.002, 0]], "speed_mps": 10}],
            "amb_active": True,
            "request_nonce": "nonce-abc-123",
            "request_ts": now_ts,
        }
        with patch.object(app, "DISPATCH_AUTH_REQUIRED", True):
            first = anon.post("/get-corridor-signals", json=p1, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(first.status_code, 200)
            # Replaying the exact same nonce -> rejected (409)
            replay = anon.post("/get-corridor-signals", json=p1, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(replay.status_code, 409)
            # Stale timestamp outside REPLAY_WINDOW_S -> rejected (409)
            stale = dict(p1, request_nonce="nonce-stale-999", request_ts=now_ts - app.REPLAY_WINDOW_S - 10)
            stale_resp = anon.post("/get-corridor-signals", json=stale, headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(stale_resp.status_code, 409)

        # Un-nonced replay with modified speed/ETA for same amb_id: verify no duplicate ID in CORRIDOR_QUEUES
        # (sticky queue deduplicates amb_id), BUT spoofed ETA/route still updates live override when un-nonced.
        p_fast = {
            "junctions": [{"id": 0, "lat": 0.0005, "lng": 0}],
            "ambulances": [{"id": "AMB-1", "lat": 0, "lng": 0, "route_coordinates": [[0, 0], [0.002, 0]], "speed_mps": 25}],
            "amb_active": True,
        }
        with patch.object(app, "DISPATCH_AUTH_REQUIRED", True):
            spoof_resp = anon.post("/get-corridor-signals", json=p_fast, headers={"Authorization": f"Bearer {token}"})
        self.assertEqual(spoof_resp.status_code, 200)
        q_entries = app.CORRIDOR_QUEUES.get(0, app.CORRIDOR_QUEUES.get("0", []))
        self.assertEqual(q_entries.count("AMB-1"), 1)


class TestPhase3dCacheAndReplay(unittest.TestCase):
    """Phase 3d: cache invalidation under out-of-process tampering and strict replay tests."""

    def setUp(self):
        self.orig_db = app.SIGNAL_AUDIT_DB_PATH
        self.orig_cp = app.SIGNAL_AUDIT_CHECKPOINT_PATH
        self.client = app.app.test_client()

    def tearDown(self):
        app.SIGNAL_AUDIT_LOGS.clear()
        app._VERIFIED_CHAIN_CACHE.clear()
        app._reinit_signal_audit_store(self.orig_db, checkpoint_path=self.orig_cp)

    def _populate_and_warm(self, db_path, jid="12", n=6, checkpoint_path=None):
        app._reinit_signal_audit_store(db_path, max_entries=5000, checkpoint_path=checkpoint_path)
        for i in range(n):
            color = "GREEN" if i % 2 == 0 else "ALL_RED"
            greens = ["N", "S"] if color == "GREEN" else []
            app.append_signal_audit(jid, color, greens, [], "DENSITY_FAIR", True, ts_ms=1000 + i * 1000)
        lk = app.lookup_signal_at_time(jid, 1500, approach="N", skew_ms=100)
        self.assertEqual(lk["verification_status"], "VERIFIED")
        # Confirm cache is populated
        self.assertIn((os.path.abspath(db_path), jid), app._VERIFIED_CHAIN_CACHE)

    def test_cache_invalidates_on_tail_delete(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "c_tail.db")
            self._populate_and_warm(db_path, "12", n=6)
            conn = sqlite3.connect(db_path)
            conn.execute("DELETE FROM signal_audit_entries WHERE junction_id='12' AND seq >= 4")
            conn.commit()
            conn.close()
            lk = app.lookup_signal_at_time("12", 1500, approach="N", skew_ms=100)
            self.assertEqual(lk["verification_status"], "INVALID")
            self.assertEqual(lk["signal_state"], "UNKNOWN")

    def test_cache_invalidates_on_row_edit_meta_edit_and_rollback(self):
        import shutil, sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Direct row phase_color edit after cache warm
            db1 = os.path.join(tmp, "c_edit.db")
            self._populate_and_warm(db1, "12", n=6)
            conn = sqlite3.connect(db1)
            conn.execute("DROP TRIGGER trg_signal_audit_no_update")
            conn.execute("UPDATE signal_audit_entries SET phase_color='ALL_RED' WHERE junction_id='12' AND seq=2")
            conn.commit()
            conn.close()
            lk1 = app.lookup_signal_at_time("12", 1500, approach="N", skew_ms=100)
            self.assertEqual(lk1["verification_status"], "INVALID")
            self.assertEqual(lk1["signal_state"], "UNKNOWN")

            # 2) Direct meta.next_seq edit after cache warm
            db2 = os.path.join(tmp, "c_meta.db")
            self._populate_and_warm(db2, "12", n=6)
            conn = sqlite3.connect(db2)
            conn.execute("UPDATE signal_audit_meta SET next_seq=99 WHERE junction_id='12'")
            conn.commit()
            conn.close()
            lk2 = app.lookup_signal_at_time("12", 1500, approach="N", skew_ms=100)
            self.assertEqual(lk2["verification_status"], "INVALID")
            self.assertEqual(lk2["signal_state"], "UNKNOWN")

            # 3) DB snapshot rollback with external checkpoint after cache warm
            db3 = os.path.join(tmp, "c_rb.db")
            bak = os.path.join(tmp, "c_rb_old.db")
            cp3 = os.path.join(tmp, "cp3.json")
            app._reinit_signal_audit_store(db3, max_entries=5000, checkpoint_path=cp3)
            app.append_signal_audit("12", "GREEN", ["N"], [], "DENSITY_FAIR", True, ts_ms=1000)
            app.append_signal_audit("12", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=2000)
            shutil.copy2(db3, bak)
            app.append_signal_audit("12", "GREEN", ["E"], [], "DENSITY_FAIR", True, ts_ms=3000)
            app.append_signal_audit("12", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=4000)
            # Warm cache at head seq=3
            self.assertEqual(app.lookup_signal_at_time("12", 1500, approach="N", skew_ms=100)["verification_status"], "VERIFIED")
            for suf in ("-wal", "-shm"):
                if os.path.exists(db3 + suf):
                    os.remove(db3 + suf)
            shutil.copy2(bak, db3)
            lk3 = app.lookup_signal_at_time("12", 1500, approach="N", skew_ms=100)
            self.assertEqual(lk3["verification_status"], "INVALID")
            self.assertIn("rollback", lk3["reason"])

    def test_cache_updates_on_legitimate_append(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "c_append.db")
            self._populate_and_warm(db_path, "12", n=4)
            # Append a new GREEN entry at ts=5000 and look it up immediately
            app.append_signal_audit("12", "GREEN", ["N", "S"], [], "DENSITY_FAIR", True, ts_ms=5000)
            lk = app.lookup_signal_at_time("12", 5500, approach="N", skew_ms=100)
            self.assertEqual(lk["verification_status"], "VERIFIED")
            self.assertEqual(lk["signal_state"], "GREEN")
            self.assertEqual(lk["proof"]["seq"], 4)

    def test_strict_replay_nonce_and_ts_enforcement(self):
        import time
        app.REVOKED_DISPATCH_TOKENS.clear()
        app.REPLAY_CACHE.clear()
        login = self.client.post("/auth/driver-login", json={"driver_id": "driver1", "password": "1234"})
        token = login.get_json()["dispatch_token"]
        anon = app.app.test_client()
        now_ts = time.time()
        base = {
            "junctions": [{"id": 0, "lat": 0, "lng": 0}],
            "amb_active": True, "amb_lat": 0, "amb_lng": 0,
            "route_coordinates": [[0, 0], [0.001, 0]], "speed_mps": 10,
        }
        headers = {"Authorization": f"Bearer {token}"}
        with patch.object(app, "DISPATCH_AUTH_REQUIRED", True), patch.object(app, "REQUIRE_DISPATCH_NONCE", True):
            # Missing nonce -> 400
            self.assertEqual(anon.post("/get-corridor-signals", json=base, headers=headers).status_code, 400)
            # Nonce present, missing ts -> 400
            self.assertEqual(anon.post("/get-corridor-signals", json=dict(base, request_nonce="p3d-no-ts"), headers=headers).status_code, 400)
            # Stale ts -> 409
            self.assertEqual(anon.post("/get-corridor-signals", json=dict(base, request_nonce="p3d-stale", request_ts=now_ts - app.REPLAY_WINDOW_S - 5), headers=headers).status_code, 409)
            # Valid nonced request -> accepted once (200)
            good = dict(base, request_nonce="p3d-once", request_ts=now_ts)
            self.assertEqual(anon.post("/get-corridor-signals", json=good, headers=headers).status_code, 200)
            # Reused nonce -> rejected (409)
            self.assertEqual(anon.post("/get-corridor-signals", json=good, headers=headers).status_code, 409)

    def test_preserved_timestamp_tamper_detected(self):
        """
        Phase 3e: even when an out-of-process SQLite tamper restores exact
        original atime/mtime via os.utime(), read_change_token() (WAL header/tail
        SHA-256) and use_cache=False both reject the tampered chain.
        """
        import sqlite3
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "c_utime.db")
            self._populate_and_warm(db_path, "12", n=6)
            wal_path = db_path + "-wal"
            orig_db_stat = os.stat(db_path)
            orig_wal_stat = os.stat(wal_path) if os.path.exists(wal_path) else None

            conn = sqlite3.connect(db_path)
            conn.execute("DROP TRIGGER trg_signal_audit_no_update")
            conn.execute("UPDATE signal_audit_entries SET phase_color='ALL_RED' WHERE junction_id='12' AND seq=2")
            conn.commit()
            conn.close()

            # Restore exact original timestamps on DB and WAL files
            os.utime(db_path, ns=(orig_db_stat.st_atime_ns, orig_db_stat.st_mtime_ns))
            if orig_wal_stat is not None and os.path.exists(wal_path):
                os.utime(wal_path, ns=(orig_wal_stat.st_atime_ns, orig_wal_stat.st_mtime_ns))

            # Both cached path and strict uncached approval path must fail closed
            lk_cached = app.lookup_signal_at_time("12", 1500, approach="N", skew_ms=100, use_cache=True)
            self.assertEqual(lk_cached["verification_status"], "INVALID")
            self.assertEqual(lk_cached["signal_state"], "UNKNOWN")
            lk_strict = app.lookup_signal_at_time("12", 1500, approach="N", skew_ms=100, use_cache=False)
            self.assertEqual(lk_strict["verification_status"], "INVALID")
            self.assertEqual(lk_strict["signal_state"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
