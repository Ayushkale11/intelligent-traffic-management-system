"""
Deterministic multi-junction benchmark comparing Fixed-Time, Fair Density, and PPO
under identical traffic arrivals and an ambulance corridor traversal.
"""

import argparse
import json
import random
from functools import lru_cache

import app as corridor_app


SCENARIO_RATES = [
    # (N, S, E, W) arrival probabilities per second per junction (asymmetric demand)
    {"N": 0.48, "S": 0.42, "E": 0.14, "W": 0.12},
    {"N": 0.15, "S": 0.18, "E": 0.50, "W": 0.44},
    {"N": 0.45, "S": 0.20, "E": 0.35, "W": 0.15},
    {"N": 0.22, "S": 0.46, "E": 0.18, "W": 0.38},
]

JUNCTION_DISTANCES_M = [220.0, 440.0, 660.0, 880.0]
CORRIDOR_LENGTH_M = 1000.0
AMBULANCE_FREE_SPEED_MPS = 14.0
DISCHARGE_RATE_PER_S = 1.8



def _jains_fairness(values):
    """Compute Jain's fairness index in [1/n, 1.0] (1.0 = perfectly equal wait across approaches)."""
    vals = [max(0.0, float(v)) for v in values]
    if not vals or sum(vals) == 0.0:
        return 1.0
    num = sum(vals) ** 2
    den = len(vals) * sum(v * v for v in vals)
    return num / den if den > 0.0 else 1.0


def _percentile(values, pct):
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return float(s[idx])


def _mean_std(values):
    clean = [float(v) for v in values if v is not None]
    if not clean:
        return None, None
    mean = sum(clean) / len(clean)
    if len(clean) < 2:
        return round(mean, 2), 0.0
    var = sum((x - mean) ** 2 for x in clean) / (len(clean) - 1)
    return round(mean, 2), round(var ** 0.5, 2)


SCENARIO_PROFILES = {
    "default": 1.0,
    "low": 0.55,
    "rush_hour": 1.35,
    "incident_blockage": 1.15,
    "multi_ambulance": 1.20,
}


def _simulate_policy(
    policy_mode,
    use_green_corridor=False,
    steps=180,
    seed=42,
    scenario="default",
    count_noise_pct=0.0,
    enable_recovery=True,
    enable_clearance=True,
    enable_spillback=True,
    camera_dropout_window=None,
    fallback_enabled=True,
    camera_ttl_s=0.0,
):
    """Run one deterministic simulation episode and return traffic, fairness, safety & ambulance metrics."""
    rng = random.Random(seed)
    noise_rng = random.Random(seed + 10007)
    demand_scale = SCENARIO_PROFILES.get(scenario, 1.0)
    cfg = corridor_app.resolve_signal_config({
        "recovery_duration_s": 12.0 if enable_recovery else 0.0,
        "spillback_threshold": 0.90 if enable_spillback else 1.0,
    })
    # Simulator-only ablation override (live HTTP API enforces enable_clearance=True).
    cfg["enable_clearance"] = bool(enable_clearance)
    controllers = {}

    num_junctions = len(JUNCTION_DISTANCES_M)
    queues = [{a: float(rng.randint(3, 8)) for a in corridor_app.APPROACHES} for _ in range(num_junctions)]
    waits = [{a: 0.0 for a in corridor_app.APPROACHES} for _ in range(num_junctions)]

    total_queue_samples = 0.0
    total_wait_samples = 0.0
    all_wait_samples = []
    approach_wait_totals = {a: 0.0 for a in corridor_app.APPROACHES}
    sample_count = 0
    max_wait_s = 0.0
    throughput = 0.0
    mmu_faults = 0
    spillback_holds = 0
    unsafe_direct_switches = 0
    overflow_ticks = 0
    failsafe_ticks = 0
    failsafe_latency_ticks = None
    stale_hold_ticks = 0
    last_known_j1_queue = None
    phase_switches = 0
    prev_greens = [set() for _ in range(num_junctions)]
    # Track last displayed non-empty green phase to detect zero-clearance conflicting switches
    last_active_green = [set() for _ in range(num_junctions)]
    clearance_seen = [False for _ in range(num_junctions)]

    # Ambulance departs at t=20s moving Northbound (incoming from "S") through J0..J3
    amb_start_t = 20
    amb_pos_m = 0.0
    amb_arrived_t = None
    amb_delay_s = 0.0

    # Optional opposing second ambulance in multi_ambulance scenario
    amb2_active = scenario == "multi_ambulance"
    amb2_pos_m = CORRIDOR_LENGTH_M
    amb2_arrived_t = None

    for t in range(steps):
        # 1. Generate identical deterministic arrivals for this second across all policies
        arrivals = []
        for ji in range(num_junctions):
            rates = SCENARIO_RATES[ji]
            if t >= steps // 2:
                rates = {"N": rates["E"], "S": rates["W"], "E": rates["N"], "W": rates["S"]}
            arr = {}
            for a in corridor_app.APPROACHES:
                rate = min(0.95, rates[a] * demand_scale)
                if scenario == "incident_blockage" and ji == 1 and a in ("N", "S") and 40 <= t < 110:
                    rate = min(0.95, rate * 1.45)
                arr[a] = 1.0 if rng.random() < rate else 0.0
            arrivals.append(arr)

        # Simulate optional camera dropout window on J1:
        # - Before TTL elapses (or when fallback_enabled=False), hold last-known J1 queue counts.
        # - Once fallback_enabled=True and (t - dropout_start) >= camera_ttl_s, activate FAILSAFE_LOCAL.
        dropout_active = bool(camera_dropout_window and camera_dropout_window[0] <= t < camera_dropout_window[1])
        dropout_age_s = (t - camera_dropout_window[0]) if dropout_active else None
        failsafe_active = bool(dropout_active and fallback_enabled and dropout_age_s >= float(camera_ttl_s))

        # Build observed queues (optionally corrupted with multiplicative count noise)
        obs_queues = []
        for ji in range(num_junctions):
            if count_noise_pct > 0.0:
                sigma = count_noise_pct / 100.0
                q_obs = {
                    a: max(0.0, queues[ji][a] * (1.0 + noise_rng.gauss(0.0, sigma)))
                    for a in corridor_app.APPROACHES
                }
            else:
                q_obs = queues[ji].copy()
            if ji == 1:
                if not dropout_active:
                    last_known_j1_queue = q_obs.copy()
                elif not failsafe_active and last_known_j1_queue is not None:
                    q_obs = last_known_j1_queue.copy()
                    stale_hold_ticks += 1
            obs_queues.append(q_obs)

        # 2. Evaluate signal decisions for all 4 junctions
        active_greens = [None] * num_junctions
        normal_batch = []
        overridden = set()
        for ji in range(num_junctions):
            dist_ahead = JUNCTION_DISTANCES_M[ji] - amb_pos_m
            eta_s = dist_ahead / AMBULANCE_FREE_SPEED_MPS if dist_ahead >= -20.0 else None
            amb1_here = (
                use_green_corridor
                and t >= amb_start_t
                and amb_arrived_t is None
                and eta_s is not None
                and -20.0 <= dist_ahead
                and eta_s <= corridor_app.PREEMPT_ETA_S
            )
            amb2_here = False
            if amb2_active and use_green_corridor and t >= amb_start_t and amb2_arrived_t is None:
                d2 = amb2_pos_m - JUNCTION_DISTANCES_M[ji]
                if -20.0 <= d2 and (d2 / AMBULANCE_FREE_SPEED_MPS) <= corridor_app.PREEMPT_ETA_S:
                    amb2_here = True
            amb_active_here = amb1_here or amb2_here

            # Incident blockage simulates downstream saturation on J1
            spillback_blocked = set()
            if enable_spillback and scenario == "incident_blockage" and ji == 0 and 45 <= t < 105:
                if queues[1]["S"] / 20.0 >= cfg["spillback_threshold"]:
                    spillback_blocked.add("S")

            if failsafe_active and ji == 1:
                failsafe_ticks += 1
                if failsafe_latency_ticks is None:
                    failsafe_latency_ticks = t - camera_dropout_window[0]
                overridden.add(ji)
                res = corridor_app.step_fixed_time_controller(
                    ji, obs_queues[ji], waits[ji], 1.0, cfg, stateful=True, controllers=controllers,
                    fixed_green_s=cfg["failsafe_fixed_green_s"],
                )
                active_greens[ji] = set(res["green_approaches"])
                continue

            if policy_mode == "ppo_v3":
                normal_batch.append((ji, obs_queues[ji], waits[ji]))
            if amb_active_here and not spillback_blocked:
                overridden.add(ji)
                green_apps = ["N", "S"]
                corridor_app.record_emergency_override(
                    ji, green_apps, 1.0, obs_queues[ji], waits[ji], cfg, controllers=controllers
                )
                active_greens[ji] = set(green_apps)
            elif amb_active_here and spillback_blocked:
                overridden.add(ji)
                spillback_holds += 1
                active_greens[ji] = set()
            elif policy_mode != "ppo_v3":
                downstream = queues[ji + 1] if ji + 1 < num_junctions else None
                res = corridor_app.step_active_policy(
                    policy_mode, ji, obs_queues[ji], waits[ji], 1.0, cfg,
                    stateful=True, controllers=controllers, downstream_queues=downstream,
                )
                if enable_spillback and ji == 0 and spillback_blocked:
                    kept = [a for a in res["green_approaches"] if a not in spillback_blocked]
                    if len(kept) < len(res["green_approaches"]):
                        spillback_holds += 1
                    active_greens[ji] = set(kept)
                else:
                    active_greens[ji] = set(res["green_approaches"])

        if policy_mode == "ppo_v3" and normal_batch:
            batch_out = corridor_app.step_ppo_v3_batch(normal_batch, 1.0, cfg, controllers=controllers, overridden=overridden)
            for ji, res in batch_out.items():
                if enable_spillback and scenario == "incident_blockage" and ji == 0 and 45 <= t < 105 and (queues[1]["S"] / 20.0 >= cfg["spillback_threshold"]):
                    kept = [a for a in res["green_approaches"] if a != "S"]
                    if len(kept) < len(res["green_approaches"]):
                        spillback_holds += 1
                    active_greens[ji] = set(kept)
                else:
                    active_greens[ji] = set(res["green_approaches"])

        for ji, requested in enumerate(active_greens):
            if ji not in controllers:
                controllers[ji] = corridor_app._new_junction_state()
            if enable_recovery:
                target = corridor_app.recovery_target(
                    controllers[ji]["safety"], 0 if ji in overridden else None,
                    queues[ji], waits[ji], (), 1.0, cfg
                )
                if target:
                    requested = [target]
            actual = corridor_app.apply_safety_interlock(
                ji, controllers[ji], requested, 1.0, cfg, audit=False
            )
            if not actual["mmu_ok"]:
                mmu_faults += 1
            new_set = set(actual["green_approaches"])
            if not new_set:
                clearance_seen[ji] = True
            else:
                if last_active_green[ji] and new_set != last_active_green[ji]:
                    phase_switches += 1
                    # Conflicting switch directly from one axis to another without an ALL_RED/YELLOW gap
                    if new_set.isdisjoint(last_active_green[ji]) and not clearance_seen[ji]:
                        unsafe_direct_switches += 1
                last_active_green[ji] = new_set
                clearance_seen[ji] = False
            prev_greens[ji] = new_set
            active_greens[ji] = new_set

        if scenario == "incident_blockage" and "S" in active_greens[0] and queues[1]["S"] >= 18.0:
            overflow_ticks += 1

        # 3. Advance ambulance physics (slowed/blocked by red lights & residual queues!)
        if t >= amb_start_t and amb_arrived_t is None:
            step_speed = AMBULANCE_FREE_SPEED_MPS
            for ji, j_pos in enumerate(JUNCTION_DISTANCES_M):
                dist_to_j = j_pos - amb_pos_m
                if 0.0 < dist_to_j <= 75.0:
                    incoming_green = "S" in active_greens[ji]
                    q_ahead = queues[ji]["S"]
                    if not incoming_green and dist_to_j <= 24.0:
                        step_speed = 0.0
                        break
                    if not incoming_green:
                        step_speed = min(step_speed, 5.0)
                    elif q_ahead > 4.0:
                        step_speed = min(step_speed, max(4.5, AMBULANCE_FREE_SPEED_MPS - q_ahead * 0.45))

            amb_delay_s += 1.0 - step_speed / AMBULANCE_FREE_SPEED_MPS
            amb_pos_m += step_speed
            if amb_pos_m >= CORRIDOR_LENGTH_M:
                amb_arrived_t = t + 1 - (amb_pos_m - CORRIDOR_LENGTH_M) / step_speed

        if amb2_active and t >= amb_start_t and amb2_arrived_t is None:
            s2 = AMBULANCE_FREE_SPEED_MPS
            for ji in range(num_junctions - 1, -1, -1):
                d2 = amb2_pos_m - JUNCTION_DISTANCES_M[ji]
                if 0.0 < d2 <= 75.0:
                    if "N" not in active_greens[ji] and d2 <= 24.0:
                        s2 = 0.0
                        break
                    if "N" not in active_greens[ji]:
                        s2 = min(s2, 5.0)
            amb2_pos_m -= s2
            if amb2_pos_m <= 0.0:
                amb2_arrived_t = t + 1

        # 4. Update queues & waits using saturation discharge
        discharge_factor = 1.0
        for ji in range(num_junctions):
            green_set = active_greens[ji]
            local_discharge = DISCHARGE_RATE_PER_S * (0.65 if (scenario == "incident_blockage" and ji == 1 and 40 <= t < 110) else discharge_factor)
            for a in corridor_app.APPROACHES:
                queues[ji][a] += arrivals[ji][a]
                if a in green_set:
                    served = min(queues[ji][a], local_discharge)
                    queues[ji][a] = max(0.0, queues[ji][a] - served)
                    throughput += served
                    waits[ji][a] = 0.0
                else:
                    if queues[ji][a] > 0.0:
                        waits[ji][a] += 1.0
                    else:
                        waits[ji][a] = 0.0

                total_queue_samples += queues[ji][a]
                total_wait_samples += waits[ji][a]
                approach_wait_totals[a] += waits[ji][a]
                all_wait_samples.append(waits[ji][a])
                sample_count += 1
                if waits[ji][a] > max_wait_s:
                    max_wait_s = waits[ji][a]

            controllers[ji]["wait_s"] = waits[ji].copy()

    amb_completed = amb_arrived_t is not None
    amb_trip_s = round(amb_arrived_t - amb_start_t, 1) if amb_completed else None
    amb_elapsed_limit_s = round(float(steps - amb_start_t), 1)
    amb_trip_censored_s = amb_trip_s if amb_completed else amb_elapsed_limit_s
    jains_fairness = _jains_fairness([approach_wait_totals[a] / max(1, num_junctions * steps) for a in corridor_app.APPROACHES])
    return {
        "policy_mode": policy_mode,
        "scenario": scenario,
        "seed": seed,
        "green_corridor": use_green_corridor,
        "avg_queue": round(total_queue_samples / max(1, sample_count), 2),
        "avg_wait_s": round(total_wait_samples / max(1, sample_count), 2),
        "p95_wait_s": round(_percentile(all_wait_samples, 95), 1),
        "max_wait_s": round(max_wait_s, 1),
        "jains_fairness": round(jains_fairness, 4),
        "throughput": round(throughput, 1),
        "amb_completed": amb_completed,
        "ambulance_trip_s": amb_trip_s,
        "ambulance_trip_censored_s": amb_trip_censored_s,
        "amb_horizon_steps": steps,
        "amb_elapsed_limit_s": amb_elapsed_limit_s,
        "ambulance_delay_s": round(amb_delay_s, 1),
        "phase_switches": phase_switches,
        "unsafe_direct_switches": unsafe_direct_switches,
        "overflow_ticks": overflow_ticks,
        "mmu_faults": mmu_faults,
        "spillback_holds": spillback_holds,
        "failsafe_ticks": failsafe_ticks,
        "stale_hold_ticks": stale_hold_ticks,
        "failsafe_latency_ticks": failsafe_latency_ticks,
    }


@lru_cache(maxsize=16)
def run_policy_benchmark(steps=180, seed=42):
    """Benchmark Fixed-Time, Actuated, Max-Pressure, Fair Density, PPO v2, and SUMO PPO v3."""
    ppo_available = corridor_app.get_ppo_model() is not None
    ppo_v3_available = corridor_app.get_ppo_v3_model() is not None
    runs = [
        ("Fixed-Time (15s)", "fixed_time", False),
        ("Actuated (Gap-Out)", "actuated", False),
        ("Max-Pressure (Backpressure)", "max_pressure", False),
        ("Fair Density (4-Phase)", "density_fair", False),
        ("PPO v2 (Single-Junction)" if ppo_available else "PPO v2 (Fallback->Density)", "ppo", False),
        ("PPO v3 (Multi-Junction)" if ppo_v3_available else "PPO v3 (Fallback->Density)", "ppo_v3", False),
        ("Fixed-Time + Green Corridor", "fixed_time", True),
        ("Actuated + Green Corridor", "actuated", True),
        ("Fair Density + Green Corridor", "density_fair", True),
        ("Max-Pressure + Green Corridor", "max_pressure", True),
        ("PPO v2 + Green Corridor" if ppo_available else "PPO v2 Fallback + Green Corridor", "ppo", True),
        ("PPO v3 + Green Corridor" if ppo_v3_available else "PPO v3 Fallback + Green Corridor", "ppo_v3", True),
    ]
    results = []
    for label, mode, corridor in runs:
        metrics = _simulate_policy(mode, use_green_corridor=corridor, steps=steps, seed=seed)
        metrics["label"] = label
        results.append(metrics)

    baseline_trip = results[0]["ambulance_trip_s"]
    for item in results:
        trip = item["ambulance_trip_s"]
        item["trip_time_saved_vs_fixed_s"] = (
            round(baseline_trip - trip, 1) if baseline_trip is not None and trip is not None else None
        )

    return {
        "steps": steps,
        "seed": seed,
        "ppo_available": ppo_available,
        "ppo_v3_available": ppo_v3_available,
        "results": results,
    }


def run_multiseed_benchmark(seeds=(11, 22, 33, 44, 55), scenarios=("low", "rush_hour", "incident_blockage", "multi_ambulance"), steps=180):
    """Run multi-seed, multi-scenario evaluation with mean ± std statistics for publication tables."""
    policies = [
        ("fixed_time", False),
        ("actuated", False),
        ("max_pressure", False),
        ("density_fair", False),
        ("ppo", False),
        ("ppo_v3", False),
        ("fixed_time", True),
        ("actuated", True),
        ("density_fair", True),
        ("max_pressure", True),
        ("ppo_v3", True),
    ]
    summary = []
    raw = []
    for scenario in scenarios:
        for mode, gc in policies:
            ep_results = [
                _simulate_policy(mode, use_green_corridor=gc, steps=steps, seed=s, scenario=scenario)
                for s in seeds
            ]
            raw.extend(ep_results)
            avg_q_m, avg_q_s = _mean_std([r["avg_queue"] for r in ep_results])
            avg_w_m, avg_w_s = _mean_std([r["avg_wait_s"] for r in ep_results])
            p95_m, p95_s = _mean_std([r["p95_wait_s"] for r in ep_results])
            max_w_m, max_w_s = _mean_std([r["max_wait_s"] for r in ep_results])
            fair_m, fair_s = _mean_std([r["jains_fairness"] for r in ep_results])
            tp_m, tp_s = _mean_std([r["throughput"] for r in ep_results])
            trip_m, trip_s = _mean_std([r["ambulance_trip_s"] for r in ep_results])
            trip_cens_m, trip_cens_s = _mean_std([r["ambulance_trip_censored_s"] for r in ep_results])
            completed_n = sum(1 for r in ep_results if r["amb_completed"])
            summary.append({
                "scenario": scenario,
                "policy_mode": mode,
                "green_corridor": gc,
                "seeds": list(seeds),
                "avg_queue_mean": avg_q_m, "avg_queue_std": avg_q_s,
                "avg_wait_mean_s": avg_w_m, "avg_wait_std_s": avg_w_s,
                "p95_wait_mean_s": p95_m, "p95_wait_std_s": p95_s,
                "max_wait_mean_s": max_w_m, "max_wait_std_s": max_w_s,
                "jains_fairness_mean": fair_m, "jains_fairness_std": fair_s,
                "throughput_mean": tp_m, "throughput_std": tp_s,
                "ambulance_completed_n": completed_n,
                "ambulance_total_n": len(ep_results),
                "ambulance_trip_mean_s": trip_m, "ambulance_trip_std_s": trip_s,
                "ambulance_trip_censored_mean_s": trip_cens_m,
                "ambulance_trip_censored_std_s": trip_cens_s,
                "amb_horizon_steps": steps,
                "total_mmu_faults": sum(r["mmu_faults"] for r in ep_results),
                "total_spillback_holds": sum(r["spillback_holds"] for r in ep_results),
            })
    return {
        "steps": steps,
        "seeds": list(seeds),
        "scenarios": list(scenarios),
        "ppo_available": corridor_app.get_ppo_model() is not None,
        "ppo_v3_available": corridor_app.get_ppo_v3_model() is not None,
        "summary": summary,
        "raw_count": len(raw),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Benchmark traffic signal policies.")
    parser.add_argument("--steps", type=int, default=180)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    print(json.dumps(run_policy_benchmark(steps=args.steps, seed=args.seed), indent=2))
