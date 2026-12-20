"""
Reproducible Track B research experiment suite (CPU-only, deterministic):
  1. Multi-seed, multi-scenario corridor benchmark (Fixed-Time, Actuated, Max-Pressure,
     Fair Density, PPO v2, PPO v3 + Green Corridor preemption) with Jain's fairness index.
  2. Safety-stack ablation study (clearance interlock, post-corridor recovery, spillback gating).
  3. Perception uncertainty & camera dropout fault-injection test.
  4. Clock-skew & YELLOW-preservation false-citation rate experiment.
  5. Hash-chained signal audit-log tamper detection & scalability benchmark.

Outputs CSV, JSON, and a Markdown summary table under ./research_results/.
Run with the Green Corridor venv to include real PPO v2/v3 weights:
  "Green Corridor\\Vichaar2\\backend\\venv\\Scripts\\python.exe" research_benchmarks.py
"""

import csv
import json
import math
import os
import random
import sys
import time
import zlib

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
GC_BACKEND = os.path.join(ROOT_DIR, "Green Corridor", "Vichaar2", "backend")
if GC_BACKEND not in sys.path:
    sys.path.insert(0, GC_BACKEND)

import app as corridor_app  # noqa: E402
import benchmark_policies as bp  # noqa: E402

OUT_DIR = os.path.join(ROOT_DIR, "research_results")


def _write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def exp1_multiseed_policies(seeds=(11, 22, 33, 44, 55), steps=180):
    return bp.run_multiseed_benchmark(
        seeds=seeds,
        scenarios=("low", "rush_hour", "incident_blockage", "multi_ambulance"),
        steps=steps,
    )


def exp2_ablation_study(seeds=(11, 22, 33, 44, 55), steps=180):
    variants = [
        ("Full Safety Stack", True, True, True),
        ("No Post-Corridor Recovery", False, True, True),
        ("No Spillback Gating", True, True, False),
        ("No Clearance Interlock (Unsafe)", True, False, True),
    ]
    rows = []
    for label, recovery, clearance, spillback in variants:
        eps = [
            bp._simulate_policy(
                "density_fair",
                use_green_corridor=True,
                steps=steps,
                seed=s,
                scenario="incident_blockage",
                enable_recovery=recovery,
                enable_clearance=clearance,
                enable_spillback=spillback,
            )
            for s in seeds
        ]
        aw_m, aw_s = bp._mean_std([r["avg_wait_s"] for r in eps])
        mw_m, mw_s = bp._mean_std([r["max_wait_s"] for r in eps])
        p95_m, p95_s = bp._mean_std([r["p95_wait_s"] for r in eps])
        jf_m, jf_s = bp._mean_std([r["jains_fairness"] for r in eps])
        trip_m, trip_s = bp._mean_std([r["ambulance_trip_s"] for r in eps])
        sw_m, _ = bp._mean_std([r["phase_switches"] for r in eps])
        rows.append({
            "variant": label,
            "enable_recovery": recovery,
            "enable_clearance": clearance,
            "enable_spillback": spillback,
            "avg_wait_mean_s": aw_m, "avg_wait_std_s": aw_s,
            "p95_wait_mean_s": p95_m, "p95_wait_std_s": p95_s,
            "max_wait_mean_s": mw_m, "max_wait_std_s": mw_s,
            "jains_fairness_mean": jf_m, "jains_fairness_std": jf_s,
            "ambulance_trip_mean_s": trip_m, "ambulance_trip_std_s": trip_s,
            "phase_switches_mean": sw_m,
            "unsafe_direct_switches_total": sum(r["unsafe_direct_switches"] for r in eps),
            "overflow_ticks_total": sum(r["overflow_ticks"] for r in eps),
            "spillback_holds_total": sum(r["spillback_holds"] for r in eps),
            "mmu_faults_total": sum(r["mmu_faults"] for r in eps),
        })
    return rows


def exp3_uncertainty_and_dropout(seeds=(11, 22, 33, 44, 55), steps=180):
    noise_levels = [0.0, 10.0, 25.0, 50.0]
    dropout_configs = [
        ("No Dropout", None),
        ("J1 Dropout 15s (t=60..75)", (60, 75)),
    ]
    rows = []
    for drop_label, drop_window in dropout_configs:
        for noise_pct in noise_levels:
            eps = [
                bp._simulate_policy(
                    "density_fair",
                    use_green_corridor=True,
                    steps=steps,
                    seed=s,
                    scenario="rush_hour",
                    count_noise_pct=noise_pct,
                    camera_dropout_window=drop_window,
                )
                for s in seeds
            ]
            aw_m, aw_s = bp._mean_std([r["avg_wait_s"] for r in eps])
            aq_m, aq_s = bp._mean_std([r["avg_queue"] for r in eps])
            trip_m, trip_s = bp._mean_std([r["ambulance_trip_s"] for r in eps])
            latencies = [r["failsafe_latency_ticks"] for r in eps if r["failsafe_latency_ticks"] is not None]
            rows.append({
                "dropout": drop_label,
                "count_noise_pct": noise_pct,
                "avg_queue_mean": aq_m, "avg_queue_std": aq_s,
                "avg_wait_mean_s": aw_m, "avg_wait_std_s": aw_s,
                "ambulance_trip_mean_s": trip_m, "ambulance_trip_std_s": trip_s,
                "failsafe_ticks_avg": round(sum(r["failsafe_ticks"] for r in eps) / len(eps), 1),
                "failsafe_latency_ticks": max(latencies) if latencies else 0,
                "mmu_faults_total": sum(r["mmu_faults"] for r in eps),
            })
    return rows


def exp4_clock_skew_enforcement(seed=42, samples=2000):
    """
    Simulate vehicle stop-line crossings near GREEN -> YELLOW (3s) -> ALL_RED (2s) -> RED transitions
    under NTP clock skew ±skew_ms. Compare:
      - Naive live-poll (maps YELLOW and ALL_RED -> RED)
      - Yellow-preserving (does not cite YELLOW, ignores clock skew)
      - Signed audit-chain skew-aware (flags AMBIGUOUS_TRANSITION within ±skew_ms)
    """
    audit_store = {}
    base_ms = 1_700_000_000_000
    # Cycle: 0-15s GREEN(N), 15-18s YELLOW(N), 18-20s ALL_RED, 20-35s RED(N)
    # Generate 10 full 35s cycles in the signed audit log
    t_ms = base_ms
    for _ in range(10):
        corridor_app.append_signal_audit("J0", "GREEN", ["N", "S"], [], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 15000
        corridor_app.append_signal_audit("J0", "YELLOW", [], ["N", "S"], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 3000
        corridor_app.append_signal_audit("J0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 2000
        corridor_app.append_signal_audit("J0", "GREEN", ["E", "W"], [], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 15000

    total_span = 10 * 35000
    def true_phase(ts):
        off = (ts - base_ms) % 35000
        if off < 15000:
            return "GREEN"
        if off < 18000:
            return "YELLOW"
        if off < 20000:
            return "ALL_RED"
        return "RED"

    rows = []
    for skew_ms in (0, 100, 250, 500, 1000):
        rng = random.Random(seed + skew_ms)
        naive_fp = 0
        yellow_fp = 0
        skew_aware_fp = 0
        legit_red = 0
        skew_aware_abstained = 0
        non_red_total = 0

        for _ in range(samples):
            # Focus sampling across the whole cycle (including transition boundaries)
            if rng.random() < 0.45:
                cycle = rng.randint(0, 9)
                boundary = rng.choice([15000, 18000, 20000])
                true_ts = base_ms + cycle * 35000 + boundary + rng.randint(-1500, 1500)
            else:
                true_ts = base_ms + rng.randint(500, total_span - 500)
            true_ts = max(base_ms, min(base_ms + total_span - 1, true_ts))

            actual = true_phase(true_ts)
            is_actually_red = actual in ("RED", "ALL_RED")
            if is_actually_red:
                legit_red += 1
            else:
                non_red_total += 1

            observed_ts = max(base_ms, min(base_ms + total_span - 1, true_ts + rng.randint(-skew_ms, skew_ms)))
            res_no_skew = corridor_app.lookup_signal_at_time("J0", observed_ts, approach="N", skew_ms=0, audit_store=audit_store)
            res_skew = corridor_app.lookup_signal_at_time("J0", observed_ts, approach="N", skew_ms=skew_ms, audit_store=audit_store)

            # Policy 1: Naive (treats YELLOW & ALL_RED as RED, no skew check)
            naive_cite = res_no_skew["raw_signal_state"] in ("YELLOW", "ALL_RED", "RED")
            # Policy 2: Yellow-preserving (only cites ALL_RED/RED)
            yellow_cite = res_no_skew["raw_signal_state"] in ("ALL_RED", "RED")
            # Policy 3: Signed audit-chain skew-aware (abstains on AMBIGUOUS_TRANSITION)
            if res_skew["ambiguous_transition"]:
                skew_aware_abstained += 1
                skew_cite = False
            else:
                skew_cite = res_skew["signal_state"] in ("ALL_RED", "RED")

            if not is_actually_red:
                if naive_cite:
                    naive_fp += 1
                if yellow_cite:
                    yellow_fp += 1
                if skew_cite:
                    skew_aware_fp += 1

        rows.append({
            "clock_skew_ms": skew_ms,
            "samples": samples,
            "non_red_samples": non_red_total,
            "red_samples": legit_red,
            "naive_false_citation_pct": round(100.0 * naive_fp / max(1, non_red_total), 2),
            "yellow_aware_false_citation_pct": round(100.0 * yellow_fp / max(1, non_red_total), 2),
            "skew_aware_false_citation_pct": round(100.0 * skew_aware_fp / max(1, non_red_total), 2),
            "skew_aware_abstained_pct": round(100.0 * skew_aware_abstained / samples, 2),
        })
    return rows


def _wilson_ci_95(k, n):
    """Two-sided 95% Wilson score CI for binomial proportion k/n."""
    if n <= 0:
        return None, None
    z = 1.959963984540054
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def _clopper_pearson_upper_95_zero(n):
    """Exact one-sided 95% Clopper-Pearson upper bound when k = 0 out of n."""
    if n <= 0:
        return None
    return 1.0 - (0.05 ** (1.0 / n))


def _rate_ci_fields(k, n, prefix):
    rate = (100.0 * k / n) if n > 0 else 0.0
    if k == 0:
        hi = _clopper_pearson_upper_95_zero(n)
        return {
            f"{prefix}_pct": round(rate, 4),
            f"{prefix}_ci_type": "clopper_pearson_one_sided_95_upper",
            f"{prefix}_ci95_low_pct": 0.0,
            f"{prefix}_ci95_high_pct": round(100.0 * hi, 4) if hi is not None else None,
        }
    lo, hi = _wilson_ci_95(k, n)
    return {
        f"{prefix}_pct": round(rate, 4),
        f"{prefix}_ci_type": "wilson_95",
        f"{prefix}_ci95_low_pct": round(100.0 * lo, 4) if lo is not None else None,
        f"{prefix}_ci95_high_pct": round(100.0 * hi, 4) if hi is not None else None,
    }


def _fast_verified_lookup(entries, ts_list, target_ms, approach, skew_ms):
    """Exact equivalent of lookup_signal_at_time() on an already-verified chain."""
    import bisect
    if target_ms < ts_list[0]:
        return "UNKNOWN", "UNKNOWN", False
    idx = bisect.bisect_right(ts_list, target_ms) - 1
    active = entries[idx]
    raw_color = corridor_app._signal_color_for_approach(active, approach)
    colors = {raw_color}
    lo = bisect.bisect_left(ts_list, target_ms - skew_ms)
    hi = bisect.bisect_right(ts_list, target_ms + skew_ms)
    for i in range(lo, hi):
        colors.add(corridor_app._signal_color_for_approach(entries[i], approach))
        if i > 0:
            colors.add(corridor_app._signal_color_for_approach(entries[i - 1], approach))
    amb = len(colors) > 1
    return raw_color, ("AMBIGUOUS_TRANSITION" if amb else raw_color), amb


def exp4_v2_clock_skew_enforcement(
    seeds=(11, 22, 33, 44, 55),
    samples_per_seed=2000,
    gaussian_sigmas_ms=(10, 50, 100, 250, 500),
    uniform_bounds_ms=(0, 100, 250, 500, 1000),
    windows_ms=(100, 250, 500),
    baseline_latencies_ms=(0, 100, 300, 600),
):
    """
    Phase 2 clock-skew & latency enforcement benchmark (exp4_v2).

    Modeling assumptions:
    - Signal cycle: 10 x 35 s cycles (GREEN 15 s -> YELLOW 3 s -> ALL_RED 2 s -> RED 15 s).
    - Capture-to-decision latencies L in {0, 100, 300, 600} ms are ASSUMED values
      representing baseline signal polling at (capture_time + L + clock_offset),
      spanning local LAN polling (0-100 ms) to congested HTTP/cloud polling (300-600 ms).
    - Uncertainty window W in {100, 250, 500} ms is fixed independently of the true
      offset distribution (explicitly including cases where W < offset bound).
    - Zero-count false citations report the exact one-sided 95% Clopper-Pearson upper
      bound; non-zero counts report two-sided 95% Wilson score intervals.
    """
    audit_store = {}
    base_ms = 1_700_000_000_000
    t_ms = base_ms
    for _ in range(10):
        corridor_app.append_signal_audit("J0", "GREEN", ["N", "S"], [], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 15000
        corridor_app.append_signal_audit("J0", "YELLOW", [], ["N", "S"], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 3000
        corridor_app.append_signal_audit("J0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 2000
        corridor_app.append_signal_audit("J0", "GREEN", ["E", "W"], [], "DENSITY_FAIR", True, ts_ms=t_ms, audit_store=audit_store)
        t_ms += 15000

    ver = corridor_app.verify_signal_chain("J0", audit_store=audit_store)
    assert ver["chain_valid"], f"Audit chain invalid: {ver}"
    entries = audit_store["J0"]["entries"]
    ts_list = [int(e["ts_ms"]) for e in entries]
    total_span = 10 * 35000

    # Assert exact equivalence between _fast_verified_lookup and lookup_signal_at_time
    eq_rng = random.Random(12345)
    for _ in range(200):
        test_ts = base_ms + eq_rng.randint(0, total_span - 1)
        test_w = eq_rng.choice(windows_ms)
        ref = corridor_app.lookup_signal_at_time("J0", test_ts, approach="N", skew_ms=test_w, audit_store=audit_store)
        raw_c, sig_c, amb_c = _fast_verified_lookup(entries, ts_list, test_ts, "N", test_w)
        assert (raw_c, sig_c, amb_c) == (ref["raw_signal_state"], ref["signal_state"], ref["ambiguous_transition"])

    def true_phase(ts):
        off = (ts - base_ms) % 35000
        if off < 15000:
            return "GREEN"
        if off < 18000:
            return "YELLOW"
        if off < 20000:
            return "ALL_RED"
        return "RED"

    def _sample_events(rng, sampling_mode):
        events = []
        for _ in range(samples_per_seed):
            if sampling_mode == "stress_near_transition" and rng.random() < 0.45:
                cycle = rng.randint(0, 9)
                boundary = rng.choice([15000, 18000, 20000])
                true_ts = base_ms + cycle * 35000 + boundary + rng.randint(-1500, 1500)
            else:
                true_ts = base_ms + rng.randint(500, total_span - 500)
            true_ts = max(base_ms, min(base_ms + total_span - 1, true_ts))
            events.append((true_ts, true_phase(true_ts) in ("RED", "ALL_RED")))
        return events

    def _offset(rng, dist, param):
        if dist == "gaussian":
            return int(round(rng.gauss(0.0, float(param))))
        return rng.randint(-int(param), int(param)) if param > 0 else 0

    def _summarize(meta, counts):
        total = counts["red"] + counts["non_red"]
        abstained_total = counts["abs_red"] + counts["abs_non_red"]
        row = {
            **meta,
            "n_seeds": len(seeds),
            "total_events": total,
            "red_events": counts["red"],
            "non_red_events": counts["non_red"],
            "false_citations": counts["fp"],
            "correct_citations": counts["tp"],
            "abstained_red": counts["abs_red"],
            "abstained_non_red": counts["abs_non_red"],
            "abstained_total": abstained_total,
            **_rate_ci_fields(counts["fp"], counts["non_red"], "false_citation"),
            **_rate_ci_fields(counts["tp"], counts["red"], "correct_citation"),
            "abstention_rate_red_pct": round(100.0 * counts["abs_red"] / max(1, counts["red"]), 4),
            "abstention_rate_non_red_pct": round(100.0 * counts["abs_non_red"] / max(1, counts["non_red"]), 4),
            "abstention_rate_overall_pct": round(100.0 * abstained_total / max(1, total), 4),
            "referrals_per_1000": round(1000.0 * abstained_total / max(1, total), 2),
        }
        return row

    baseline_rows = []
    skew_aware_rows = []
    offset_specs = [("gaussian", s) for s in gaussian_sigmas_ms] + [("uniform", b) for b in uniform_bounds_ms]

    for sampling_mode in ("uniform_full_cycle", "stress_near_transition"):
        for dist, param in offset_specs:
            # Generate identical events + offsets per seed across all policies/latencies/windows
            seed_data = []
            for seed in seeds:
                rng = random.Random(seed * 100003 + zlib.crc32(f"{sampling_mode}|{dist}|{param}".encode()) % 99991)
                evs = _sample_events(rng, sampling_mode)
                offs = [_offset(rng, dist, param) for _ in range(len(evs))]
                seed_data.append((evs, offs))

            # 1) Baselines: cite_on_yellow & cite_on_red_only with capture-to-decision latency L
            for latency_ms in baseline_latencies_ms:
                c_yellow = {"red": 0, "non_red": 0, "fp": 0, "tp": 0, "abs_red": 0, "abs_non_red": 0}
                c_red = {"red": 0, "non_red": 0, "fp": 0, "tp": 0, "abs_red": 0, "abs_non_red": 0}
                for evs, offs in seed_data:
                    for (true_ts, is_red), off in zip(evs, offs):
                        obs_ts = max(base_ms, min(base_ms + total_span - 1, true_ts + off + latency_ms))
                        raw_c, _, _ = _fast_verified_lookup(entries, ts_list, obs_ts, "N", 0)
                        cite_y = raw_c in ("YELLOW", "ALL_RED", "RED")
                        cite_r = raw_c in ("ALL_RED", "RED")
                        for bucket, cited in ((c_yellow, cite_y), (c_red, cite_r)):
                            if is_red:
                                bucket["red"] += 1
                                if cited:
                                    bucket["tp"] += 1
                            else:
                                bucket["non_red"] += 1
                                if cited:
                                    bucket["fp"] += 1
                baseline_rows.append(_summarize({
                    "sampling_mode": sampling_mode,
                    "offset_dist": dist,
                    "offset_param_ms": param,
                    "policy": "cite_on_yellow",
                    "uncertainty_window_ms": 0,
                    "baseline_latency_ms": latency_ms,
                }, c_yellow))
                baseline_rows.append(_summarize({
                    "sampling_mode": sampling_mode,
                    "offset_dist": dist,
                    "offset_param_ms": param,
                    "policy": "cite_on_red_only",
                    "uncertainty_window_ms": 0,
                    "baseline_latency_ms": latency_ms,
                }, c_red))

            # 2) Proposed skew_aware_audit with fixed independent window W in {100, 250, 500} ms
            for window_ms in windows_ms:
                c_skew = {"red": 0, "non_red": 0, "fp": 0, "tp": 0, "abs_red": 0, "abs_non_red": 0}
                for evs, offs in seed_data:
                    for (true_ts, is_red), off in zip(evs, offs):
                        obs_ts = max(base_ms, min(base_ms + total_span - 1, true_ts + off))
                        _, sig_c, amb = _fast_verified_lookup(entries, ts_list, obs_ts, "N", window_ms)
                        if is_red:
                            c_skew["red"] += 1
                            if amb:
                                c_skew["abs_red"] += 1
                            elif sig_c in ("ALL_RED", "RED"):
                                c_skew["tp"] += 1
                        else:
                            c_skew["non_red"] += 1
                            if amb:
                                c_skew["abs_non_red"] += 1
                            elif sig_c in ("ALL_RED", "RED"):
                                c_skew["fp"] += 1
                skew_aware_rows.append(_summarize({
                    "sampling_mode": sampling_mode,
                    "offset_dist": dist,
                    "offset_param_ms": param,
                    "policy": "skew_aware_audit",
                    "uncertainty_window_ms": window_ms,
                    "baseline_latency_ms": 0,
                }, c_skew))

    return {
        "assumptions": {
            "cycle_ms": 35000,
            "phases": "GREEN 15s -> YELLOW 3s -> ALL_RED 2s -> RED 15s",
            "baseline_latencies_ms": list(baseline_latencies_ms),
            "baseline_latency_note": "Assumed capture-to-decision polling delays L added to baseline lookup timestamp (capture_ts + offset + L).",
            "windows_ms": list(windows_ms),
            "seeds": list(seeds),
            "samples_per_seed": samples_per_seed,
        },
        "baselines": baseline_rows,
        "skew_aware": skew_aware_rows,
    }


def exp5_audit_tamper_and_scalability():
    # Part A: Single-field tamper detection over 120 mutations
    fields = ("ts_ms", "phase_color", "green_approaches", "prev_hash", "entry_hash", "sig")
    rng = random.Random(99)
    detected = 0
    trials = 120
    for i in range(trials):
        store = {}
        e0 = corridor_app.append_signal_audit("J0", "GREEN", ["N", "S"], [], "DENSITY_FAIR", True, ts_ms=1000, audit_store=store)
        e1 = corridor_app.append_signal_audit("J0", "YELLOW", [], ["N", "S"], "DENSITY_FAIR", True, ts_ms=2000, audit_store=store)
        corridor_app.append_signal_audit("J0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=3000, audit_store=store)
        field = fields[i % len(fields)]
        if field == "ts_ms":
            e1["ts_ms"] += 1
        elif field == "phase_color":
            e1["phase_color"] = "GREEN"
        elif field == "green_approaches":
            e1["green_approaches"] = ["E"]
        elif field == "prev_hash":
            e1["prev_hash"] = "f" * 64
        elif field == "entry_hash":
            e1["entry_hash"] = ("0" if e1["entry_hash"][0] != "0" else "1") + e1["entry_hash"][1:]
        elif field == "sig":
            e1["sig"] = ("0" if e1["sig"][0] != "0" else "1") + e1["sig"][1:]
        check = corridor_app.verify_signal_chain("J0", audit_store=store)
        if not check["chain_valid"]:
            detected += 1

    # Part B: Chain append & full-verify latency
    chain_perf = []
    for n in (100, 1000, 5000):
        store = {}
        t0 = time.perf_counter()
        for idx in range(n):
            color = "GREEN" if idx % 2 == 0 else "ALL_RED"
            greens = ["N", "S"] if idx % 2 == 0 else []
            corridor_app.append_signal_audit("J0", color, greens, [], "DENSITY_FAIR", True, ts_ms=1000 + idx * 1000, audit_store=store)
        append_ms = (time.perf_counter() - t0) * 1000.0

        t1 = time.perf_counter()
        ver = corridor_app.verify_signal_chain("J0", audit_store=store)
        verify_ms = (time.perf_counter() - t1) * 1000.0
        chain_perf.append({
            "entries": n,
            "append_total_ms": round(append_ms, 2),
            "append_per_entry_us": round((append_ms * 1000.0) / n, 1),
            "verify_total_ms": round(verify_ms, 2),
            "chain_valid": ver["chain_valid"],
        })

    # Part C: Controller tick scalability (4 -> 32 junctions)
    tick_scaling = []
    cfg = corridor_app.resolve_signal_config()
    for nj in (4, 8, 16, 32):
        controllers = {}
        queues = {ji: {"N": 8.0, "S": 6.0, "E": 5.0, "W": 4.0} for ji in range(nj)}
        waits = {ji: {"N": 5.0, "S": 4.0, "E": 12.0, "W": 10.0} for ji in range(nj)}
        t0 = time.perf_counter()
        ticks = 100
        for _ in range(ticks):
            for ji in range(nj):
                res = corridor_app.step_active_policy("density_fair", ji, queues[ji], waits[ji], 1.0, cfg, True, controllers)
                corridor_app.apply_safety_interlock(ji, controllers[ji], res["green_approaches"], 1.0, cfg, audit=False)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        tick_scaling.append({
            "junctions": nj,
            "ticks": ticks,
            "avg_tick_ms": round(elapsed_ms / ticks, 3),
            "per_junction_us": round((elapsed_ms * 1000.0) / (ticks * nj), 1),
        })

    return {
        "tamper_trials": trials,
        "tamper_detected": detected,
        "tamper_detection_rate_pct": round(100.0 * detected / trials, 2),
        "chain_perf": chain_perf,
        "tick_scaling": tick_scaling,
    }


def _percentile_sorted(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil((p / 100.0) * len(s))) - 1))
    return s[idx]


def exp6_sqlite_latency(chain_lengths=(100, 1000, 5000), thread_counts=(1, 2, 4, 8), ops_per_thread=50):
    """
    Persistent SQLiteSignalAuditStore benchmark (WAL + synchronous=FULL + meta HMAC).

    Measures:
    - Single-thread append latency (p50/p95/p99 ms) at chain lengths 100, 1000, 5000.
    - Full-chain verify latency (ms) and DB file size (bytes) at each length.
    - Concurrent append throughput & latency with 1, 2, 4, 8 threads.
    - Logs CPU, disk type (Windows PowerShell lookup when available), and OS.
    """
    import platform
    import subprocess
    import tempfile
    import threading
    from signal_audit_store import SQLiteSignalAuditStore

    disk_type = "UNKNOWN"
    try:
        ps = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-PhysicalDisk | Select-Object -First 1 -ExpandProperty MediaType"],
            capture_output=True, text=True, timeout=5,
        )
        if ps.returncode == 0 and ps.stdout.strip():
            disk_type = ps.stdout.strip()
    except Exception:
        pass

    env_info = {
        "os": platform.platform(),
        "processor": platform.processor(),
        "cpu_count": os.cpu_count(),
        "python": platform.python_version(),
        "disk_media_type": disk_type,
        "sqlite_journal_mode": "WAL",
        "sqlite_synchronous": "FULL",
    }

    length_rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for n in chain_lengths:
            db_path = os.path.join(tmp, f"audit_{n}.db")
            store = SQLiteSignalAuditStore(
                db_path, max_entries=max(5000, n), sign_meta_fn=corridor_app._sign_audit_meta
            )
            latencies_ms = []
            t_total_start = time.perf_counter()
            for idx in range(n):
                color = "GREEN" if idx % 2 == 0 else "ALL_RED"
                greens = ["N", "S"] if idx % 2 == 0 else []
                state_sig = (color, tuple(greens), (), "DENSITY_FAIR", True)

                def _build(seq, prev_hash, last_ts_ms=None, _idx=idx, _color=color, _greens=greens):
                    ts = 1000 + _idx * 1000
                    payload = {
                        "junction_id": "J0",
                        "seq": seq,
                        "ts_ms": ts,
                        "phase_color": _color,
                        "green_approaches": _greens,
                        "yellow_approaches": [],
                        "mode": "DENSITY_FAIR",
                        "mmu_ok": True,
                        "prev_hash": prev_hash,
                    }
                    eh = corridor_app.hashlib.sha256(corridor_app._canonical_audit_bytes(payload)).hexdigest()
                    return {**payload, "entry_hash": eh, "sig": corridor_app._sign_audit_hash(eh)}

                t0 = time.perf_counter()
                store.append_atomic("J0", state_sig, _build, max_entries=max(5000, n))
                latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            total_append_ms = (time.perf_counter() - t_total_start) * 1000.0

            # Full read + verify via verify_signal_chain on a temporary app store swap
            orig_store = corridor_app.SIGNAL_AUDIT_STORE
            orig_logs = corridor_app.SIGNAL_AUDIT_LOGS
            try:
                corridor_app.SIGNAL_AUDIT_STORE = store
                corridor_app.SIGNAL_AUDIT_LOGS = {}
                tv0 = time.perf_counter()
                ver = corridor_app.verify_signal_chain("J0")
                verify_ms = (time.perf_counter() - tv0) * 1000.0
            finally:
                corridor_app.SIGNAL_AUDIT_STORE = orig_store
                corridor_app.SIGNAL_AUDIT_LOGS = orig_logs

            db_bytes = sum(
                os.path.getsize(db_path + suf)
                for suf in ("", "-wal", "-shm")
                if os.path.exists(db_path + suf)
            )
            length_rows.append({
                "chain_length": n,
                "append_total_ms": round(total_append_ms, 2),
                "append_p50_ms": round(_percentile_sorted(latencies_ms, 50), 3),
                "append_p95_ms": round(_percentile_sorted(latencies_ms, 95), 3),
                "append_p99_ms": round(_percentile_sorted(latencies_ms, 99), 3),
                "append_mean_ms": round(sum(latencies_ms) / len(latencies_ms), 3),
                "verify_total_ms": round(verify_ms, 2),
                "chain_valid": ver["chain_valid"],
                "db_total_bytes": db_bytes,
                "db_total_kb": round(db_bytes / 1024.0, 2),
            })

    conc_rows = []
    with tempfile.TemporaryDirectory() as tmp:
        for nth in thread_counts:
            db_path = os.path.join(tmp, f"conc_{nth}.db")
            store = SQLiteSignalAuditStore(
                db_path, max_entries=5000, sign_meta_fn=corridor_app._sign_audit_meta
            )
            all_lats = []
            lat_lock = threading.Lock()
            errors = []

            def worker(tid):
                local_lats = []
                try:
                    for k in range(ops_per_thread):
                        color = "GREEN" if (tid + k) % 2 == 0 else "ALL_RED"
                        greens = ["N", "S"] if color == "GREEN" else []
                        mode = f"T{tid}_{k}"
                        state_sig = (color, tuple(greens), (), mode, True)

                        def _build(seq, prev_hash, last_ts_ms=None, _color=color, _greens=greens, _mode=mode):
                            ts = int(time.time() * 1000)
                            if last_ts_ms is not None and ts < int(last_ts_ms):
                                ts = int(last_ts_ms)
                            payload = {
                                "junction_id": "J0",
                                "seq": seq,
                                "ts_ms": ts,
                                "phase_color": _color,
                                "green_approaches": _greens,
                                "yellow_approaches": [],
                                "mode": _mode,
                                "mmu_ok": True,
                                "prev_hash": prev_hash,
                            }
                            eh = corridor_app.hashlib.sha256(corridor_app._canonical_audit_bytes(payload)).hexdigest()
                            return {**payload, "entry_hash": eh, "sig": corridor_app._sign_audit_hash(eh)}

                        t0 = time.perf_counter()
                        store.append_atomic("J0", state_sig, _build, max_entries=5000)
                        local_lats.append((time.perf_counter() - t0) * 1000.0)
                except Exception as exc:
                    errors.append(str(exc))
                with lat_lock:
                    all_lats.extend(local_lats)

            t_wall0 = time.perf_counter()
            threads = [threading.Thread(target=worker, args=(i,)) for i in range(nth)]
            for th in threads:
                th.start()
            for th in threads:
                th.join()
            wall_s = time.perf_counter() - t_wall0
            total_ops = nth * ops_per_thread

            orig_store = corridor_app.SIGNAL_AUDIT_STORE
            orig_logs = corridor_app.SIGNAL_AUDIT_LOGS
            try:
                corridor_app.SIGNAL_AUDIT_STORE = store
                corridor_app.SIGNAL_AUDIT_LOGS = {}
                ver = corridor_app.verify_signal_chain("J0")
            finally:
                corridor_app.SIGNAL_AUDIT_STORE = orig_store
                corridor_app.SIGNAL_AUDIT_LOGS = orig_logs

            db_bytes = sum(
                os.path.getsize(db_path + suf)
                for suf in ("", "-wal", "-shm")
                if os.path.exists(db_path + suf)
            )
            conc_rows.append({
                "threads": nth,
                "ops_per_thread": ops_per_thread,
                "total_ops": total_ops,
                "errors": len(errors),
                "wall_s": round(wall_s, 3),
                "throughput_ops_s": round(total_ops / max(1e-6, wall_s), 2),
                "p50_ms": round(_percentile_sorted(all_lats, 50), 3),
                "p95_ms": round(_percentile_sorted(all_lats, 95), 3),
                "p99_ms": round(_percentile_sorted(all_lats, 99), 3),
                "chain_valid": ver["chain_valid"],
                "db_total_kb": round(db_bytes / 1024.0, 2),
            })

    return {
        "environment": env_info,
        "chain_length_perf": length_rows,
        "concurrency_perf": conc_rows,
    }


def _render_markdown(exp1, exp2, exp3, exp4, exp5):
    lines = [
        "# Track B Experimental Results Summary",
        "",
        f"Generated with `research_benchmarks.py` | PPO v2 loaded: `{exp1['ppo_available']}` | PPO v3 loaded: `{exp1['ppo_v3_available']}` | Seeds: `{exp1['seeds']}` | Steps: `{exp1['steps']}`",
        "",
        "## 1. Multi-Seed Corridor Policy Benchmark (Mean ± Std across 5 seeds)",
        "",
        "| Scenario | Policy | GC | Avg Wait (s) | p95 Wait (s) | Jain's Fairness | Ambulance Trip (s) | MMU Faults |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in exp1["summary"]:
        lines.append(
            f"| {r['scenario']} | `{r['policy_mode']}` | {'Yes' if r['green_corridor'] else 'No'} "
            f"| {r['avg_wait_mean_s']} ± {r['avg_wait_std_s']} "
            f"| {r['p95_wait_mean_s']} ± {r['p95_wait_std_s']} "
            f"| {r['jains_fairness_mean']:.4f} ± {r['jains_fairness_std']:.4f} "
            f"| {r['ambulance_trip_mean_s']} ± {r['ambulance_trip_std_s']} "
            f"| {r['total_mmu_faults']} |"
        )

    lines += [
        "",
        "## 2. Safety-Stack Ablation Study (`incident_blockage`, 5 seeds)",
        "",
        "| Variant | Avg Wait (s) | Max Wait (s) | Jain's Fairness | Unsafe Direct Switches | Spillback Holds | Downstream Overflow Ticks | MMU Faults |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in exp2:
        lines.append(
            f"| {r['variant']} | {r['avg_wait_mean_s']} ± {r['avg_wait_std_s']} "
            f"| {r['max_wait_mean_s']} ± {r['max_wait_std_s']} "
            f"| {r['jains_fairness_mean']:.4f} | {r['unsafe_direct_switches_total']} "
            f"| {r['spillback_holds_total']} | {r['overflow_ticks_total']} | {r['mmu_faults_total']} |"
        )

    lines += [
        "",
        "## 3. Perception Uncertainty & Camera Dropout Stress Test (`rush_hour`, 5 seeds)",
        "",
        "| Dropout | Count Noise (%) | Avg Queue | Avg Wait (s) | Ambulance Trip (s) | Failsafe Latency (ticks) | MMU Faults |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in exp3:
        lines.append(
            f"| {r['dropout']} | {r['count_noise_pct']} "
            f"| {r['avg_queue_mean']} ± {r['avg_queue_std']} "
            f"| {r['avg_wait_mean_s']} ± {r['avg_wait_std_s']} "
            f"| {r['ambulance_trip_mean_s']} ± {r['ambulance_trip_std_s']} "
            f"| {r['failsafe_latency_ticks']} | {r['mmu_faults_total']} |"
        )

    lines += [
        "",
        "## 4. Enforcement Clock-Skew & Yellow-Preservation False-Citation Study (n=2000 crossings)",
        "",
        "| NTP Skew (±ms) | Naive False Citation (%) | Yellow-Aware False Citation (%) | Skew-Aware False Citation (%) | Skew-Aware Abstained (%) |",
        "|---:|---:|---:|---:|---:|",
    ]
    for r in exp4:
        lines.append(
            f"| ±{r['clock_skew_ms']} | {r['naive_false_citation_pct']} | {r['yellow_aware_false_citation_pct']} "
            f"| {r['skew_aware_false_citation_pct']} | {r['skew_aware_abstained_pct']} |"
        )

    lines += [
        "",
        "## 5. Cryptographic Audit-Chain Tamper Detection & Scalability",
        "",
        f"- **Single-field tamper detection:** **{exp5['tamper_detected']}/{exp5['tamper_trials']} ({exp5['tamper_detection_rate_pct']}%)**",
        "",
        "| Chain Entries | Append Total (ms) | Append / Entry (µs) | Full Verify (ms) | Valid |",
        "|---:|---:|---:|---:|---|",
    ]
    for r in exp5["chain_perf"]:
        lines.append(f"| {r['entries']} | {r['append_total_ms']} | {r['append_per_entry_us']} | {r['verify_total_ms']} | {r['chain_valid']} |")

    lines += [
        "",
        "| Junctions | Avg Tick Time (ms) | Per Junction (µs) |",
        "|---:|---:|---:|",
    ]
    for r in exp5["tick_scaling"]:
        lines.append(f"| {r['junctions']} | {r['avg_tick_ms']} | {r['per_junction_us']} |")

    return "\n".join(lines) + "\n"


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("[research] Running Experiment 1: Multi-seed policy benchmark...")
    exp1 = exp1_multiseed_policies()
    print("[research] Running Experiment 2: Safety-stack ablation study...")
    exp2 = exp2_ablation_study()
    print("[research] Running Experiment 3: Uncertainty & camera dropout stress test...")
    exp3 = exp3_uncertainty_and_dropout()
    print("[research] Running Experiment 4: Clock-skew false-citation study...")
    exp4 = exp4_clock_skew_enforcement()
    print("[research] Running Experiment 5: Audit-chain tamper & scalability benchmark...")
    exp5 = exp5_audit_tamper_and_scalability()

    _write_csv(os.path.join(OUT_DIR, "exp1_multiseed_policies.csv"), exp1["summary"])
    _write_csv(os.path.join(OUT_DIR, "exp2_ablation.csv"), exp2)
    _write_csv(os.path.join(OUT_DIR, "exp3_uncertainty_dropout.csv"), exp3)
    _write_csv(os.path.join(OUT_DIR, "exp4_clock_skew_enforcement.csv"), exp4)
    _write_csv(os.path.join(OUT_DIR, "exp5_chain_perf.csv"), exp5["chain_perf"])
    _write_csv(os.path.join(OUT_DIR, "exp5_tick_scaling.csv"), exp5["tick_scaling"])

    full_json = {
        "exp1_multiseed_policies": exp1,
        "exp2_ablation": exp2,
        "exp3_uncertainty_dropout": exp3,
        "exp4_clock_skew_enforcement": exp4,
        "exp5_audit_tamper_and_scalability": exp5,
    }
    with open(os.path.join(OUT_DIR, "results.json"), "w", encoding="utf-8") as f:
        json.dump(full_json, f, indent=2)

    md = _render_markdown(exp1, exp2, exp3, exp4, exp5)
    with open(os.path.join(OUT_DIR, "SUMMARY.md"), "w", encoding="utf-8") as f:
        f.write(md)

    print(f"[research] Done. Results saved to {OUT_DIR}")


if __name__ == "__main__":
    main()
