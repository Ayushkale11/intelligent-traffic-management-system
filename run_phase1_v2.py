"""
Phase 1 reproducible benchmark runner (paper-revision-v2).

Writes all outputs to ./research_results_v2/ without modifying ./research_results/.
Run with Green Corridor venv to load real PPO v2 / v3 weights:
  "Green Corridor\\Vichaar2\\backend\\venv\\Scripts\\python.exe" run_phase1_v2.py
"""

import csv
import json
import math
import os
import sys

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
GC_BACKEND = os.path.join(ROOT_DIR, "Green Corridor", "Vichaar2", "backend")
if GC_BACKEND not in sys.path:
    sys.path.insert(0, GC_BACKEND)

import app as corridor_app  # noqa: E402
import benchmark_policies as bp  # noqa: E402

OUT_DIR = os.path.join(ROOT_DIR, "research_results_v2")
SEEDS = (11, 22, 33, 44, 55)
SCENARIOS = ("low", "rush_hour", "incident_blockage", "multi_ambulance")
STEPS = 180

# Exact two-sided 95% Student-t critical values from scipy.stats.t.ppf(0.975, df)
T_CRIT_95 = {
    1: 12.7062047362,
    2: 4.3026527297,
    3: 3.1824463053,
    4: 2.7764451052,
    5: 2.5705818356,
    6: 2.4469118511,
    9: 2.2621571628,
}


def _mean_sd(values):
    clean = [float(v) for v in values if v is not None]
    n = len(clean)
    if n == 0:
        return None, None
    mean = sum(clean) / n
    if n < 2:
        return mean, 0.0
    var = sum((x - mean) ** 2 for x in clean) / (n - 1)
    return mean, math.sqrt(var)


def _paired_stats(a_vals, b_vals):
    """Return paired difference stats for (a - b): mean, sd, ci95_low, ci95_high, n."""
    diffs = [float(a) - float(b) for a, b in zip(a_vals, b_vals)]
    n = len(diffs)
    mean, sd = _mean_sd(diffs)
    if n < 2:
        return {
            "n": n,
            "diff_mean": round(mean, 4) if mean is not None else None,
            "diff_sd": 0.0,
            "ci95_low": round(mean, 4) if mean is not None else None,
            "ci95_high": round(mean, 4) if mean is not None else None,
        }
    t_crit = T_CRIT_95[n - 1]
    half = t_crit * sd / math.sqrt(n)
    return {
        "n": n,
        "diff_mean": round(mean, 4),
        "diff_sd": round(sd, 4),
        "ci95_low": round(mean - half, 4),
        "ci95_high": round(mean + half, 4),
    }


def _write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def _write_json(path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)


def run_exp1():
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
    raw_by_key = {}
    raw_rows = []
    summary_rows = []

    for scenario in SCENARIOS:
        for mode, gc in policies:
            eps = [
                bp._simulate_policy(mode, use_green_corridor=gc, steps=STEPS, seed=s, scenario=scenario)
                for s in SEEDS
            ]
            raw_by_key[(scenario, mode, gc)] = eps
            raw_rows.extend(eps)

            avg_q_m, avg_q_s = _mean_sd([r["avg_queue"] for r in eps])
            avg_w_m, avg_w_s = _mean_sd([r["avg_wait_s"] for r in eps])
            p95_m, p95_s = _mean_sd([r["p95_wait_s"] for r in eps])
            max_w_m, max_w_s = _mean_sd([r["max_wait_s"] for r in eps])
            fair_m, fair_s = _mean_sd([r["jains_fairness"] for r in eps])
            tp_m, tp_s = _mean_sd([r["throughput"] for r in eps])
            trip_m, trip_s = _mean_sd([r["ambulance_trip_s"] for r in eps])
            trip_cens_m, trip_cens_s = _mean_sd([r["ambulance_trip_censored_s"] for r in eps])
            completed_n = sum(1 for r in eps if r["amb_completed"])

            summary_rows.append({
                "scenario": scenario,
                "policy_mode": mode,
                "green_corridor": gc,
                "n_seeds": len(SEEDS),
                "avg_queue_mean": round(avg_q_m, 2),
                "avg_queue_sd": round(avg_q_s, 2),
                "avg_wait_mean_s": round(avg_w_m, 2),
                "avg_wait_sd_s": round(avg_w_s, 2),
                "p95_wait_mean_s": round(p95_m, 2),
                "p95_wait_sd_s": round(p95_s, 2),
                "max_wait_mean_s": round(max_w_m, 2),
                "max_wait_sd_s": round(max_w_s, 2),
                "jains_fairness_mean": round(fair_m, 4),
                "jains_fairness_sd": round(fair_s, 4),
                "throughput_mean": round(tp_m, 1),
                "throughput_sd": round(tp_s, 1),
                "ambulance_completed_n": completed_n,
                "ambulance_total_n": len(eps),
                "ambulance_trip_completed_mean_s": round(trip_m, 2) if trip_m is not None else None,
                "ambulance_trip_completed_sd_s": round(trip_s, 2) if trip_s is not None else None,
                "ambulance_trip_censored_mean_s": round(trip_cens_m, 2),
                "ambulance_trip_censored_sd_s": round(trip_cens_s, 2),
                "amb_horizon_steps": STEPS,
                "amb_elapsed_limit_s": 160.0,
                "total_mmu_faults": sum(r["mmu_faults"] for r in eps),
                "total_spillback_holds": sum(r["spillback_holds"] for r in eps),
            })

    # Paired preemption cost: (policy + GC) - (policy without GC)
    paired_rows = []
    for scenario in SCENARIOS:
        for mode in ("fixed_time", "actuated", "max_pressure", "density_fair", "ppo_v3"):
            with_gc = raw_by_key[(scenario, mode, True)]
            no_gc = raw_by_key[(scenario, mode, False)]
            for metric in ("avg_wait_s", "p95_wait_s", "jains_fairness", "ambulance_trip_censored_s"):
                st = _paired_stats([r[metric] for r in with_gc], [r[metric] for r in no_gc])
                paired_rows.append({
                    "scenario": scenario,
                    "policy_mode": mode,
                    "comparison": "GC_minus_noGC",
                    "metric": metric,
                    "gc_mean": round(_mean_sd([r[metric] for r in with_gc])[0], 4),
                    "nogc_mean": round(_mean_sd([r[metric] for r in no_gc])[0], 4),
                    **st,
                    "t_crit_95_df4": T_CRIT_95[4],
                })

    _write_csv(os.path.join(OUT_DIR, "exp1_raw_episodes.csv"), raw_rows)
    _write_csv(os.path.join(OUT_DIR, "exp1_multiseed_policies.csv"), summary_rows)
    _write_csv(os.path.join(OUT_DIR, "exp1_preemption_cost_paired.csv"), paired_rows)
    _write_json(os.path.join(OUT_DIR, "exp1_multiseed_policies.json"), {
        "seeds": list(SEEDS),
        "scenarios": list(SCENARIOS),
        "steps": STEPS,
        "amb_start_t": 20,
        "amb_elapsed_limit_s": 160.0,
        "censoring_note": "Unfinished trips at t=180s are right-censored at elapsed=160.0s (steps - amb_start_t).",
        "ppo_v2_loaded": corridor_app.get_ppo_model() is not None,
        "ppo_v3_loaded": corridor_app.get_ppo_v3_model() is not None,
        "t_crit_95_df4": T_CRIT_95[4],
        "summary": summary_rows,
        "paired_preemption_cost": paired_rows,
    })
    return summary_rows, paired_rows


def run_exp2():
    variants = [
        ("Full Safety Stack", True, True, True),
        ("No Post-Corridor Recovery", False, True, True),
        ("No Spillback Gating", True, True, False),
        ("No Clearance Interlock (Unsafe)", True, False, True),
    ]
    per_seed_rows = []
    by_variant = {}
    summary_rows = []

    for label, recovery, clearance, spillback in variants:
        eps = [
            bp._simulate_policy(
                "density_fair",
                use_green_corridor=True,
                steps=STEPS,
                seed=s,
                scenario="incident_blockage",
                enable_recovery=recovery,
                enable_clearance=clearance,
                enable_spillback=spillback,
            )
            for s in SEEDS
        ]
        by_variant[label] = eps
        for r in eps:
            per_seed_rows.append({
                "variant": label,
                "enable_recovery": recovery,
                "enable_clearance": clearance,
                "enable_spillback": spillback,
                **r,
            })

        aw_m, aw_s = _mean_sd([r["avg_wait_s"] for r in eps])
        mw_m, mw_s = _mean_sd([r["max_wait_s"] for r in eps])
        p95_m, p95_s = _mean_sd([r["p95_wait_s"] for r in eps])
        jf_m, jf_s = _mean_sd([r["jains_fairness"] for r in eps])
        us_m, us_s = _mean_sd([r["unsafe_direct_switches"] for r in eps])
        ov_m, ov_s = _mean_sd([r["overflow_ticks"] for r in eps])
        sh_m, sh_s = _mean_sd([r["spillback_holds"] for r in eps])
        tc_m, tc_s = _mean_sd([r["ambulance_trip_censored_s"] for r in eps])

        summary_rows.append({
            "variant": label,
            "enable_recovery": recovery,
            "enable_clearance": clearance,
            "enable_spillback": spillback,
            "n_seeds": len(SEEDS),
            "avg_wait_mean_s": round(aw_m, 2),
            "avg_wait_sd_s": round(aw_s, 2),
            "p95_wait_mean_s": round(p95_m, 2),
            "p95_wait_sd_s": round(p95_s, 2),
            "max_wait_mean_s": round(mw_m, 2),
            "max_wait_sd_s": round(mw_s, 2),
            "jains_fairness_mean": round(jf_m, 4),
            "jains_fairness_sd": round(jf_s, 4),
            "unsafe_switches_mean": round(us_m, 2),
            "unsafe_switches_sd": round(us_s, 2),
            "unsafe_switches_total": sum(r["unsafe_direct_switches"] for r in eps),
            "overflow_ticks_mean": round(ov_m, 2),
            "overflow_ticks_sd": round(ov_s, 2),
            "overflow_ticks_total": sum(r["overflow_ticks"] for r in eps),
            "spillback_holds_mean": round(sh_m, 2),
            "spillback_holds_sd": round(sh_s, 2),
            "spillback_holds_total": sum(r["spillback_holds"] for r in eps),
            "ambulance_completed_n": sum(1 for r in eps if r["amb_completed"]),
            "ambulance_trip_censored_mean_s": round(tc_m, 2),
            "ambulance_trip_censored_sd_s": round(tc_s, 2),
            "mmu_faults_total": sum(r["mmu_faults"] for r in eps),
        })

    base = by_variant["Full Safety Stack"]
    paired_ci_rows = []
    for label, *_ in variants:
        if label == "Full Safety Stack":
            continue
        eps = by_variant[label]
        for metric in ("unsafe_direct_switches", "overflow_ticks", "avg_wait_s", "p95_wait_s", "ambulance_trip_censored_s"):
            st = _paired_stats([r[metric] for r in eps], [r[metric] for r in base])
            paired_ci_rows.append({
                "variant": label,
                "comparison": "variant_minus_FullSafetyStack",
                "metric": metric,
                "variant_mean": round(_mean_sd([r[metric] for r in eps])[0], 4),
                "full_stack_mean": round(_mean_sd([r[metric] for r in base])[0], 4),
                **st,
                "t_crit_95_df4": T_CRIT_95[4],
            })

    _write_csv(os.path.join(OUT_DIR, "exp2_ablation_per_seed.csv"), per_seed_rows)
    _write_csv(os.path.join(OUT_DIR, "exp2_ablation.csv"), summary_rows)
    _write_csv(os.path.join(OUT_DIR, "exp2_ablation_paired_ci.csv"), paired_ci_rows)
    _write_json(os.path.join(OUT_DIR, "exp2_ablation.json"), {
        "scenario": "incident_blockage",
        "policy_mode": "density_fair",
        "green_corridor": True,
        "seeds": list(SEEDS),
        "steps": STEPS,
        "definitions": {
            "unsafe_direct_switch": "A phase transition to a disjoint green set without an intervening all-red/yellow clearance tick (`if new_set.isdisjoint(last_active_green[ji]) and not clearance_seen[ji]: unsafe_direct_switches += 1`).",
            "overflow_tick": "A simulation tick during incident_blockage where J0 grants green to outbound approach S while downstream J1 S queue is >= 18.0 vehicles (90% of 20-vehicle capacity) (`if scenario == \"incident_blockage\" and \"S\" in active_greens[0] and queues[1][\"S\"] >= 18.0: overflow_ticks += 1`).",
        },
        "summary": summary_rows,
        "paired_ci_vs_full_stack": paired_ci_rows,
    })
    return summary_rows, paired_ci_rows


def run_exp3():
    # Part A: Noise sweep across 3 core arms (no dropout, dropout 60-75s with FAILSAFE_LOCAL, dropout 60-75s NO fallback)
    noise_levels = (0.0, 10.0, 25.0, 50.0)
    arms = [
        ("No Dropout", None, True, 0.0),
        ("J1 Dropout 15s (60-75s) FAILSAFE_LOCAL (TTL=0s)", (60, 75), True, 0.0),
        ("J1 Dropout 15s (60-75s) NO Fallback (hold last)", (60, 75), False, 0.0),
    ]
    noise_rows = []
    for label, win, fb, ttl in arms:
        for noise_pct in noise_levels:
            eps = [
                bp._simulate_policy(
                    "density_fair",
                    use_green_corridor=True,
                    steps=STEPS,
                    seed=s,
                    scenario="rush_hour",
                    count_noise_pct=noise_pct,
                    camera_dropout_window=win,
                    fallback_enabled=fb,
                    camera_ttl_s=ttl,
                )
                for s in SEEDS
            ]
            aq_m, aq_s = _mean_sd([r["avg_queue"] for r in eps])
            aw_m, aw_s = _mean_sd([r["avg_wait_s"] for r in eps])
            tc_m, tc_s = _mean_sd([r["ambulance_trip_censored_s"] for r in eps])
            lats = [r["failsafe_latency_ticks"] for r in eps if r["failsafe_latency_ticks"] is not None]
            noise_rows.append({
                "arm": label,
                "fallback_enabled": fb,
                "camera_ttl_s": ttl,
                "count_noise_pct": noise_pct,
                "avg_queue_mean": round(aq_m, 2),
                "avg_queue_sd": round(aq_s, 2),
                "avg_wait_mean_s": round(aw_m, 2),
                "avg_wait_sd_s": round(aw_s, 2),
                "ambulance_completed_n": sum(1 for r in eps if r["amb_completed"]),
                "ambulance_trip_censored_mean_s": round(tc_m, 2),
                "ambulance_trip_censored_sd_s": round(tc_s, 2),
                "failsafe_ticks_mean": round(_mean_sd([r["failsafe_ticks"] for r in eps])[0], 1),
                "stale_hold_ticks_mean": round(_mean_sd([r["stale_hold_ticks"] for r in eps])[0], 1),
                "failsafe_latency_ticks": max(lats) if lats else None,
                "mmu_faults_total": sum(r["mmu_faults"] for r in eps),
            })

    # Part B: Dropout duration (15, 30, 60 s) x fallback / TTL (0, 5, 15, 120 s)
    ttl_rows = []
    for dur in (15, 30, 60):
        win = (60, 60 + dur)
        configs = [
            (False, None, f"NO Fallback (hold last)"),
            (True, 0.0, "FAILSAFE_LOCAL TTL=0s"),
            (True, 5.0, "FAILSAFE_LOCAL TTL=5s"),
            (True, 15.0, "FAILSAFE_LOCAL TTL=15s"),
            (True, 120.0, "FAILSAFE_LOCAL TTL=120s (live app.py:40)"),
        ]
        for fb, ttl, label in configs:
            eps = [
                bp._simulate_policy(
                    "density_fair",
                    use_green_corridor=True,
                    steps=STEPS,
                    seed=s,
                    scenario="rush_hour",
                    count_noise_pct=0.0,
                    camera_dropout_window=win,
                    fallback_enabled=fb,
                    camera_ttl_s=0.0 if ttl is None else ttl,
                )
                for s in SEEDS
            ]
            aq_m, aq_s = _mean_sd([r["avg_queue"] for r in eps])
            aw_m, aw_s = _mean_sd([r["avg_wait_s"] for r in eps])
            tc_m, tc_s = _mean_sd([r["ambulance_trip_censored_s"] for r in eps])
            lats = [r["failsafe_latency_ticks"] for r in eps if r["failsafe_latency_ticks"] is not None]
            ttl_rows.append({
                "dropout_duration_s": dur,
                "dropout_window": f"{win[0]}-{win[1]}",
                "mode_label": label,
                "fallback_enabled": fb,
                "camera_ttl_s": ttl,
                "avg_queue_mean": round(aq_m, 2),
                "avg_queue_sd": round(aq_s, 2),
                "avg_wait_mean_s": round(aw_m, 2),
                "avg_wait_sd_s": round(aw_s, 2),
                "ambulance_completed_n": sum(1 for r in eps if r["amb_completed"]),
                "ambulance_trip_censored_mean_s": round(tc_m, 2),
                "ambulance_trip_censored_sd_s": round(tc_s, 2),
                "failsafe_ticks_mean": round(_mean_sd([r["failsafe_ticks"] for r in eps])[0], 1),
                "stale_hold_ticks_mean": round(_mean_sd([r["stale_hold_ticks"] for r in eps])[0], 1),
                "failsafe_latency_ticks": max(lats) if lats else None,
                "mmu_faults_total": sum(r["mmu_faults"] for r in eps),
            })

    _write_csv(os.path.join(OUT_DIR, "exp3_uncertainty_dropout.csv"), noise_rows)
    _write_csv(os.path.join(OUT_DIR, "exp3_dropout_durations_ttl.csv"), ttl_rows)
    _write_json(os.path.join(OUT_DIR, "exp3_uncertainty_dropout.json"), {
        "scenario": "rush_hour",
        "policy_mode": "density_fair",
        "green_corridor": True,
        "live_server_camera_demand_ttl_s": corridor_app.CAMERA_DEMAND_TTL_S,
        "seeds": list(SEEDS),
        "steps": STEPS,
        "noise_arms": noise_rows,
        "duration_ttl_sweep": ttl_rows,
    })
    return noise_rows, ttl_rows


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print(f"[phase1] PPO v2 loaded: {corridor_app.get_ppo_model() is not None}")
    print(f"[phase1] PPO v3 loaded: {corridor_app.get_ppo_v3_model() is not None}")
    print("[phase1] Running exp1 (multi-seed policies + GC arms + paired preemption cost)...")
    s1, p1 = run_exp1()
    print(f"[phase1] exp1 done: {len(s1)} summary rows, {len(p1)} paired rows")
    print("[phase1] Running exp2 (safety ablation + per-seed + paired 95% CI)...")
    s2, p2 = run_exp2()
    print(f"[phase1] exp2 done: {len(s2)} variants, {len(p2)} paired CI rows")
    print("[phase1] Running exp3 (noise + dropout durations + fallback vs no-fallback + TTL)...")
    n3, t3 = run_exp3()
    print(f"[phase1] exp3 done: {len(n3)} noise rows, {len(t3)} duration/TTL rows")
    print(f"[phase1] Saved all Phase 1 CSV/JSON outputs to {OUT_DIR}")


if __name__ == "__main__":
    main()
