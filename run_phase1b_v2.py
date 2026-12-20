"""
Phase 1b reproducible benchmark runner (paper-revision-v2):
  1. 30-seed (11..40) safety ablation (exp2) and preemption-cost comparison (exp1).
  2. 400-step uncensored ambulance horizon on rush_hour and incident_blockage.

Writes all outputs to ./research_results_v2/.
Run with Green Corridor venv to load real PPO v2 / v3 weights:
  "Green Corridor\\Vichaar2\\backend\\venv\\Scripts\\python.exe" run_phase1b_v2.py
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
SEEDS_30 = tuple(range(11, 41))
SEEDS_5 = (11, 22, 33, 44, 55)
SCENARIOS = ("low", "rush_hour", "incident_blockage", "multi_ambulance")

# Exact two-sided 95% Student-t critical values from scipy.stats.t.ppf(0.975, df)
T_CRIT_95 = {
    4: 2.7764451052,
    29: 2.0452296421,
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
    diffs = [float(a) - float(b) for a, b in zip(a_vals, b_vals)]
    n = len(diffs)
    mean, sd = _mean_sd(diffs)
    t_crit = T_CRIT_95[n - 1]
    half = t_crit * sd / math.sqrt(n) if n > 1 else 0.0
    lo, hi = mean - half, mean + half
    return {
        "n": n,
        "diff_mean": round(mean, 4),
        "diff_sd": round(sd, 4),
        "ci95_low": round(lo, 4),
        "ci95_high": round(hi, 4),
        "significant_95": bool(lo > 0.0 or hi < 0.0),
        "t_crit_95": t_crit,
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


def run_ablation_30():
    variants = [
        ("Full Safety Stack", True, True, True),
        ("No Post-Corridor Recovery", False, True, True),
        ("No Spillback Gating", True, True, False),
        ("No Clearance Interlock (Unsafe)", True, False, True),
    ]
    by_variant = {}
    per_seed_rows = []
    summary_rows = []
    for label, recovery, clearance, spillback in variants:
        eps = [
            bp._simulate_policy(
                "density_fair",
                use_green_corridor=True,
                steps=180,
                seed=s,
                scenario="incident_blockage",
                enable_recovery=recovery,
                enable_clearance=clearance,
                enable_spillback=spillback,
            )
            for s in SEEDS_30
        ]
        by_variant[label] = eps
        for r in eps:
            per_seed_rows.append({"variant": label, **r})
        aw_m, aw_s = _mean_sd([r["avg_wait_s"] for r in eps])
        mw_m, mw_s = _mean_sd([r["max_wait_s"] for r in eps])
        p95_m, p95_s = _mean_sd([r["p95_wait_s"] for r in eps])
        us_m, us_s = _mean_sd([r["unsafe_direct_switches"] for r in eps])
        ov_m, ov_s = _mean_sd([r["overflow_ticks"] for r in eps])
        sh_m, sh_s = _mean_sd([r["spillback_holds"] for r in eps])
        tc_m, tc_s = _mean_sd([r["ambulance_trip_censored_s"] for r in eps])
        summary_rows.append({
            "variant": label,
            "n_seeds": len(SEEDS_30),
            "avg_wait_mean_s": round(aw_m, 3), "avg_wait_sd_s": round(aw_s, 3),
            "p95_wait_mean_s": round(p95_m, 3), "p95_wait_sd_s": round(p95_s, 3),
            "max_wait_mean_s": round(mw_m, 3), "max_wait_sd_s": round(mw_s, 3),
            "unsafe_switches_mean": round(us_m, 3), "unsafe_switches_sd": round(us_s, 3),
            "unsafe_switches_total": sum(r["unsafe_direct_switches"] for r in eps),
            "overflow_ticks_mean": round(ov_m, 3), "overflow_ticks_sd": round(ov_s, 3),
            "overflow_ticks_total": sum(r["overflow_ticks"] for r in eps),
            "spillback_holds_mean": round(sh_m, 3), "spillback_holds_sd": round(sh_s, 3),
            "ambulance_completed_n": sum(1 for r in eps if r["amb_completed"]),
            "ambulance_trip_censored_mean_s": round(tc_m, 3), "ambulance_trip_censored_sd_s": round(tc_s, 3),
            "mmu_faults_total": sum(r["mmu_faults"] for r in eps),
        })

    base = by_variant["Full Safety Stack"]
    paired_rows = []
    for label, *_ in variants:
        if label == "Full Safety Stack":
            continue
        eps = by_variant[label]
        for metric in ("unsafe_direct_switches", "overflow_ticks", "avg_wait_s", "p95_wait_s", "ambulance_trip_censored_s"):
            st = _paired_stats([r[metric] for r in eps], [r[metric] for r in base])
            paired_rows.append({
                "variant": label,
                "comparison": "variant_minus_FullSafetyStack",
                "metric": metric,
                "variant_mean": round(_mean_sd([r[metric] for r in eps])[0], 4),
                "full_stack_mean": round(_mean_sd([r[metric] for r in base])[0], 4),
                **st,
            })

    _write_csv(os.path.join(OUT_DIR, "exp2_ablation_30seeds_per_seed.csv"), per_seed_rows)
    _write_csv(os.path.join(OUT_DIR, "exp2_ablation_30seeds.csv"), summary_rows)
    _write_csv(os.path.join(OUT_DIR, "exp2_ablation_30seeds_paired_ci.csv"), paired_rows)
    _write_json(os.path.join(OUT_DIR, "exp2_ablation_30seeds.json"), {
        "seeds": list(SEEDS_30),
        "steps": 180,
        "scenario": "incident_blockage",
        "policy_mode": "density_fair",
        "summary": summary_rows,
        "paired_ci_vs_full_stack": paired_rows,
    })
    return summary_rows, paired_rows


def run_preemption_30():
    modes = ("fixed_time", "actuated", "max_pressure", "density_fair", "ppo_v3")
    raw = {}
    summary_rows = []
    paired_rows = []

    for scenario in SCENARIOS:
        for mode in modes:
            for gc in (False, True):
                eps = [
                    bp._simulate_policy(mode, use_green_corridor=gc, steps=180, seed=s, scenario=scenario)
                    for s in SEEDS_30
                ]
                raw[(scenario, mode, gc)] = eps
                aw_m, aw_s = _mean_sd([r["avg_wait_s"] for r in eps])
                p95_m, p95_s = _mean_sd([r["p95_wait_s"] for r in eps])
                jf_m, jf_s = _mean_sd([r["jains_fairness"] for r in eps])
                tc_m, tc_s = _mean_sd([r["ambulance_trip_censored_s"] for r in eps])
                summary_rows.append({
                    "scenario": scenario,
                    "policy_mode": mode,
                    "green_corridor": gc,
                    "n_seeds": len(SEEDS_30),
                    "avg_wait_mean_s": round(aw_m, 3), "avg_wait_sd_s": round(aw_s, 3),
                    "p95_wait_mean_s": round(p95_m, 3), "p95_wait_sd_s": round(p95_s, 3),
                    "jains_fairness_mean": round(jf_m, 4), "jains_fairness_sd": round(jf_s, 4),
                    "ambulance_completed_n": sum(1 for r in eps if r["amb_completed"]),
                    "ambulance_total_n": len(eps),
                    "ambulance_trip_censored_mean_s": round(tc_m, 3),
                    "ambulance_trip_censored_sd_s": round(tc_s, 3),
                })

            with_gc = raw[(scenario, mode, True)]
            no_gc = raw[(scenario, mode, False)]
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
                })

    _write_csv(os.path.join(OUT_DIR, "exp1_preemption_30seeds_summary.csv"), summary_rows)
    _write_csv(os.path.join(OUT_DIR, "exp1_preemption_30seeds_paired_ci.csv"), paired_rows)
    _write_json(os.path.join(OUT_DIR, "exp1_preemption_30seeds.json"), {
        "seeds": list(SEEDS_30),
        "steps": 180,
        "amb_elapsed_limit_s": 160.0,
        "ppo_v3_loaded": corridor_app.get_ppo_v3_model() is not None,
        "summary": summary_rows,
        "paired_preemption_cost": paired_rows,
    })
    return summary_rows, paired_rows


def run_horizon_400():
    scenarios_h = ("rush_hour", "incident_blockage")
    modes_h = ("fixed_time", "actuated", "max_pressure")
    summary_rows = []
    paired_rows = []
    raw = {}

    for scenario in scenarios_h:
        for mode in modes_h:
            for gc in (False, True):
                eps = [
                    bp._simulate_policy(mode, use_green_corridor=gc, steps=400, seed=s, scenario=scenario)
                    for s in SEEDS_30
                ]
                raw[(scenario, mode, gc)] = eps
                completed_n = sum(1 for r in eps if r["amb_completed"])
                tm, ts = _mean_sd([r["ambulance_trip_s"] for r in eps])
                aw_m, aw_s = _mean_sd([r["avg_wait_s"] for r in eps])
                p95_m, p95_s = _mean_sd([r["p95_wait_s"] for r in eps])
                jf_m, jf_s = _mean_sd([r["jains_fairness"] for r in eps])
                # Also record 5-seed subset (11,22,33,44,55)
                eps5 = [r for r in eps if r["seed"] in SEEDS_5]
                tm5, ts5 = _mean_sd([r["ambulance_trip_s"] for r in eps5])
                summary_rows.append({
                    "scenario": scenario,
                    "policy_mode": mode,
                    "green_corridor": gc,
                    "steps": 400,
                    "n_seeds": len(SEEDS_30),
                    "completed_n": completed_n,
                    "total_n": len(eps),
                    "trip_mean_s": round(tm, 3) if tm is not None else None,
                    "trip_sd_s": round(ts, 3) if ts is not None else None,
                    "trip_mean_5seeds_s": round(tm5, 3) if tm5 is not None else None,
                    "trip_sd_5seeds_s": round(ts5, 3) if ts5 is not None else None,
                    "completed_5seeds_n": sum(1 for r in eps5 if r["amb_completed"]),
                    "avg_wait_mean_s": round(aw_m, 3), "avg_wait_sd_s": round(aw_s, 3),
                    "p95_wait_mean_s": round(p95_m, 3), "p95_wait_sd_s": round(p95_s, 3),
                    "jains_fairness_mean": round(jf_m, 4), "jains_fairness_sd": round(jf_s, 4),
                })

            with_gc = raw[(scenario, mode, True)]
            no_gc = raw[(scenario, mode, False)]
            for metric in ("ambulance_trip_censored_s", "avg_wait_s", "p95_wait_s", "jains_fairness"):
                st = _paired_stats([r[metric] for r in with_gc], [r[metric] for r in no_gc])
                nogc_m = _mean_sd([r[metric] for r in no_gc])[0]
                pct = round(100.0 * st["diff_mean"] / nogc_m, 2) if (nogc_m and metric == "ambulance_trip_censored_s") else None
                paired_rows.append({
                    "scenario": scenario,
                    "policy_mode": mode,
                    "steps": 400,
                    "metric": metric,
                    "gc_mean": round(_mean_sd([r[metric] for r in with_gc])[0], 4),
                    "nogc_mean": round(nogc_m, 4),
                    "pct_change": pct,
                    **st,
                })

    _write_csv(os.path.join(OUT_DIR, "exp1_horizon400_summary.csv"), summary_rows)
    _write_csv(os.path.join(OUT_DIR, "exp1_horizon400_paired_ci.csv"), paired_rows)
    _write_json(os.path.join(OUT_DIR, "exp1_horizon400.json"), {
        "seeds_30": list(SEEDS_30),
        "seeds_5_subset": list(SEEDS_5),
        "steps": 400,
        "summary": summary_rows,
        "paired_ci": paired_rows,
    })
    return summary_rows, paired_rows


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print(f"[phase1b] PPO v3 loaded: {corridor_app.get_ppo_v3_model() is not None}")
    print("[phase1b] 1) Running 30-seed safety ablation (exp2)...")
    run_ablation_30()
    print("[phase1b] 2) Running 30-seed preemption-cost comparison (exp1)...")
    run_preemption_30()
    print("[phase1b] 3) Running 400-step uncensored ambulance horizon...")
    run_horizon_400()
    print(f"[phase1b] Done -> {OUT_DIR}")


if __name__ == "__main__":
    main()
