"""
Phase 6 IEEE-style vector PDF figure generator reading strictly from
./research_results_v2/ (and ./research_results/cv_eval_metrics.json for vision profile).

Saves PDF (vector) and 300-DPI PNG previews under ./research_results_v2/figures/.
Does NOT touch ./research_results/figures/.
"""

import csv
import json
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
RES_V2 = os.path.join(ROOT_DIR, "research_results_v2")
RES_OLD = os.path.join(ROOT_DIR, "research_results")
FIG_DIR = os.path.join(RES_V2, "figures")

# Okabe-Ito color-blind-safe palette
C_BLUE = "#0072B2"
C_ORANGE = "#E69F00"
C_GREEN = "#009E73"
C_VERM = "#D55E00"
C_PURPLE = "#CC79A7"
C_SKY = "#56B4E9"
C_GRAY = "#595959"

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Times New Roman", "DejaVu Serif", "Times"],
    "font.size": 8.0,
    "axes.titlesize": 8.5,
    "axes.labelsize": 8.0,
    "xtick.labelsize": 7.5,
    "ytick.labelsize": 7.5,
    "legend.fontsize": 7.0,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linestyle": "--",
    "pdf.fonttype": 42,
    "ps.fonttype": 42,
})


def _read_csv(path):
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _save(fig, name):
    os.makedirs(FIG_DIR, exist_ok=True)
    for ext in ("pdf", "png"):
        out = os.path.join(FIG_DIR, f"{name}.{ext}")
        fig.savefig(out, bbox_inches="tight", dpi=300 if ext == "png" else None)
    plt.close(fig)
    print(f"[plots-v2] Saved {name}.pdf/.png")


def fig1_ambulance_and_cost():
    rows = _read_csv(os.path.join(RES_V2, "exp1_horizon400_summary.csv"))
    paired_400 = _read_csv(os.path.join(RES_V2, "exp1_horizon400_paired_ci.csv"))
    paired_180 = _read_csv(os.path.join(RES_V2, "exp1_preemption_30seeds_paired_ci.csv"))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.16, 2.75))

    # (a) 400-step uncensored ambulance trip time (rush_hour, n=30, SD)
    rh = [r for r in rows if r["scenario"] == "rush_hour"]
    policies = ["fixed_time", "actuated", "max_pressure"]
    labels = ["Fixed-Time", "Actuated", "Max-Pressure"]
    x = np.arange(len(policies))
    w = 0.34

    nogc_m = [float(next(r["trip_mean_s"] for r in rh if r["policy_mode"] == p and r["green_corridor"] == "False")) for p in policies]
    nogc_s = [float(next(r["trip_sd_s"] for r in rh if r["policy_mode"] == p and r["green_corridor"] == "False")) for p in policies]
    gc_m = [float(next(r["trip_mean_s"] for r in rh if r["policy_mode"] == p and r["green_corridor"] == "True")) for p in policies]
    gc_s = [float(next(r["trip_sd_s"] for r in rh if r["policy_mode"] == p and r["green_corridor"] == "True")) for p in policies]

    ax1.bar(x - w / 2, nogc_m, width=w, yerr=nogc_s, capsize=2.5, color=C_GRAY, hatch="///", edgecolor="white", label="No preemption (30/30)")
    ax1.bar(x + w / 2, gc_m, width=w, yerr=gc_s, capsize=2.5, color=C_GREEN, edgecolor="white", label="With Green Corridor (30/30)")
    ax1.axhline(1000.0 / 14.0, color=C_VERM, linestyle=":", linewidth=1.2, label="Free-flow floor (71.4 s)")
    for i, (nv, gv) in enumerate(zip(nogc_m, gc_m)):
        ax1.text(i - w / 2, nv + nogc_s[i] + 3, f"{nv:.1f}", ha="center", va="bottom", fontsize=6.5)
        ax1.text(i + w / 2, gv + gc_s[i] + 3, f"{gv:.1f}", ha="center", va="bottom", fontsize=6.5)
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.set_ylabel("Ambulance Trip Time (s)")
    ax1.set_ylim(0, 180)
    ax1.set_title("(a) Rush-Hour Trip Time (400 s Horizon, SD, n = 30)")
    ax1.legend(loc="upper right", frameon=True, facecolor="white", framealpha=0.9)

    # (b) Paired cost to other traffic (GC - noGC, Delta avg_wait_s with 95% t-CI)
    y = np.arange(len(policies))
    off = 0.16
    for idx, (src, lbl, col, mk) in enumerate([
        (paired_400, "400 s horizon (n = 30)", C_BLUE, "o"),
        (paired_180, "180 s horizon (n = 30)", C_ORANGE, "s"),
    ]):
        means, lo_err, hi_err = [], [], []
        for p in policies:
            r = next(rr for rr in src if rr["scenario"] == "rush_hour" and rr["policy_mode"] == p and rr["metric"] == "avg_wait_s")
            m = float(r["diff_mean"])
            means.append(m)
            lo_err.append(m - float(r["ci95_low"]))
            hi_err.append(float(r["ci95_high"]) - m)
        ax2.errorbar(means, y + (off if idx == 1 else -off), xerr=[lo_err, hi_err], fmt=mk, color=col, capsize=3, markersize=4.5, label=lbl)
    ax2.axvline(0.0, color="black", linewidth=0.8, linestyle="-")
    ax2.set_yticks(y)
    ax2.set_yticklabels(labels)
    ax2.set_xlabel("Δ Mean Red-Wait Time: GC − No GC (s)")
    ax2.set_title("(b) Preemption Cost to Other Traffic (95% t-CI)")
    ax2.legend(loc="lower right", frameon=True, facecolor="white", framealpha=0.9)

    fig.tight_layout()
    _save(fig, "fig1_ambulance_and_cost")


def fig2_ablation_and_dropout():
    stress = _read_csv(os.path.join(RES_V2, "exp2_spillback_stress_30seeds.csv"))
    ttl = _read_csv(os.path.join(RES_V2, "exp3_dropout_durations_ttl.csv"))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.16, 2.75))

    # (c) Spillback gating paired delta overflow_ticks (No Gating - Full Stack, 95% t-CI, n=30)
    names = ["Standard\nincident_blockage", "Stressed\nblocked downstream"]
    means = [float(r["ovf_diff_mean"]) for r in stress]
    lo = [float(r["ovf_diff_mean"]) - float(r["ovf_ci95_low"]) for r in stress]
    hi = [float(r["ovf_ci95_high"]) - float(r["ovf_diff_mean"]) for r in stress]
    xp = np.arange(len(names))
    ax1.errorbar(xp, means, yerr=[lo, hi], fmt="o", color=C_VERM, capsize=4, markersize=5.5, linewidth=1.6)
    ax1.axhline(0.0, color="black", linewidth=0.8, linestyle="--")
    for i, m in enumerate(means):
        ax1.text(i + 0.08, m, f"{m:+.2f}", va="center", fontsize=7.0)
    ax1.set_xticks(xp)
    ax1.set_xticklabels(names)
    ax1.set_ylabel("Δ Overflow Ticks / Episode\n(No Gating − Full Stack)")
    ax1.set_title("(c) Spillback Gating Effect (95% t-CI, n = 30)")
    ax1.set_ylim(-1.2, 4.2)

    # (d) Camera dropout failsafe ticks by duration & TTL (rush_hour, n=5)
    durs = [15, 30, 60]
    xd = np.arange(len(durs))
    series = [
        ("NO Fallback (hold last)", C_GRAY, "///", "No fallback"),
        ("FAILSAFE_LOCAL TTL=0s", C_GREEN, "", "TTL = 0 s"),
        ("FAILSAFE_LOCAL TTL=5s", C_SKY, "\\\\", "TTL = 5 s"),
        ("FAILSAFE_LOCAL TTL=15s", C_ORANGE, "xx", "TTL = 15 s"),
        ("FAILSAFE_LOCAL TTL=120s (live app.py:40)", C_VERM, "..", "TTL = 120 s (live)"),
    ]
    bw = 0.16
    for si, (lbl, col, ht, short) in enumerate(series):
        vals = [float(next(r["failsafe_ticks_mean"] for r in ttl if int(r["dropout_duration_s"]) == d and r["mode_label"] == lbl)) for d in durs]
        ax2.bar(xd + (si - 2) * bw, vals, width=bw, color=col, hatch=ht, edgecolor="white", label=short)
    ax2.set_xticks(xd)
    ax2.set_xticklabels([f"{d} s" for d in durs])
    ax2.set_xlabel("Camera Dropout Duration (s)")
    ax2.set_ylabel("Active FAILSAFE_LOCAL Ticks (s)")
    ax2.set_title("(d) Failsafe Activation vs. Live TTL (n = 5)")
    ax2.legend(loc="upper left", frameon=True, facecolor="white", framealpha=0.9, ncol=2)

    fig.tight_layout()
    _save(fig, "fig2_ablation_and_dropout")


def fig3_clock_skew_v2():
    sa = _read_csv(os.path.join(RES_V2, "exp4_v2_skew_aware.csv"))
    rows = [r for r in sa if r["sampling_mode"] == "uniform_full_cycle" and r["offset_dist"] == "gaussian"]
    sigmas = [10, 50, 100, 250, 500]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.16, 2.75))

    for w_ms, col, mk, ls in [(100, C_VERM, "^", ":"), (250, C_BLUE, "o", "-"), (500, C_GREEN, "s", "--")]:
        fp, hi_e, lo_e, tp, ref = [], [], [], [], []
        for s in sigmas:
            r = next(rr for rr in rows if int(rr["offset_param_ms"]) == s and int(rr["uncertainty_window_ms"]) == w_ms)
            p = float(r["false_citation_pct"])
            fp.append(p)
            lo_e.append(p - float(r["false_citation_ci95_low_pct"]))
            hi_e.append(float(r["false_citation_ci95_high_pct"]) - p)
            tp.append(float(r["correct_citation_pct"]))
            ref.append(float(r["referrals_per_1000"]))
        ax1.errorbar(sigmas, fp, yerr=[lo_e, hi_e], fmt=f"{mk}{ls}", color=col, capsize=2.5, markersize=4.5, linewidth=1.4, label=f"W = {w_ms} ms")
        ax2.plot(sigmas, ref, f"{mk}{ls}", color=col, markersize=4.5, linewidth=1.4, label=f"Referrals (W = {w_ms} ms)")

    ax1.set_xlabel("Gaussian Clock-Offset σ (ms)")
    ax1.set_ylabel("False-Citation Rate (%)")
    ax1.set_title("(a) False Citations (95% Wilson / CP Upper)")
    ax1.set_xticks(sigmas)
    ax1.legend(loc="upper left", frameon=True, facecolor="white")

    ax2.set_xlabel("Gaussian Clock-Offset σ (ms)")
    ax2.set_ylabel("Human Referrals per 1,000 Crossings")
    ax2.set_title("(b) Review Workload (Uniform Full Cycle)")
    ax2.set_xticks(sigmas)
    ax2.set_ylim(0, 145)
    ax2.legend(loc="center right", frameon=True, facecolor="white")

    fig.tight_layout()
    _save(fig, "fig3_clock_skew_v2")


def fig4_audit_sqlite():
    cl = _read_csv(os.path.join(RES_V2, "exp6_sqlite_chain_perf.csv"))
    co = _read_csv(os.path.join(RES_V2, "exp6_sqlite_concurrency.csv"))
    with open(os.path.join(RES_V2, "exp6_lookup_cache_benchmark.json"), encoding="utf-8") as f:
        lk = json.load(f)

    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(7.16, 2.55))

    # (a) SQLite WAL+FULL append latency p50/p95/p99
    lens = [r["chain_length"] for r in cl]
    xl = np.arange(len(lens))
    for col_name, lbl, col, mk in [("append_p50_ms", "p50", C_BLUE, "o"), ("append_p95_ms", "p95", C_ORANGE, "s"), ("append_p99_ms", "p99", C_VERM, "^")]:
        ax1.plot(xl, [float(r[col_name]) for r in cl], f"{mk}-", color=col, markersize=4.5, linewidth=1.4, label=lbl)
    ax1.set_xticks(xl)
    ax1.set_xticklabels(lens)
    ax1.set_xlabel("Chain Length (Entries)")
    ax1.set_ylabel("Append Latency (ms)")
    ax1.set_title("(a) SQLite Append Latency")
    ax1.legend(loc="upper left", frameon=True, facecolor="white")

    # (b) Concurrent throughput
    ths = [int(r["threads"]) for r in co]
    tput = [float(r["throughput_ops_s"]) for r in co]
    ax2.bar([str(t) for t in ths], tput, color=C_GREEN, width=0.55, edgecolor="white")
    for i, v in enumerate(tput):
        ax2.text(i, v + 2.5, f"{v:.1f}", ha="center", va="bottom", fontsize=6.5)
    ax2.set_xlabel("Concurrent Threads")
    ax2.set_ylabel("Throughput (ops/s)")
    ax2.set_ylim(0, 150)
    ax2.set_title("(b) WAL + FULL Throughput")

    # (c) Cached vs uncached lookup latency at 5,000 entries
    cats = ["Uncached\n(Full HMAC)", "Cold First\n(After Cache)", "Warm\nCached"]
    vals = [lk["before_cache_measured_ms"]["mean_ms"], lk["after_cache_cold_first_ms"], lk["after_cache_warm_ms"]["mean_ms"]]
    ax3.bar(cats, vals, color=[C_VERM, C_ORANGE, C_BLUE], width=0.55, edgecolor="white")
    for i, v in enumerate(vals):
        ax3.text(i, v + 2.5, f"{v:.2f} ms", ha="center", va="bottom", fontsize=6.5)
    ax3.set_ylabel("Mean Lookup Latency (ms)")
    ax3.set_ylim(0, 125)
    ax3.set_title("(c) Lookup at 5,000 Entries")

    fig.tight_layout()
    _save(fig, "fig4_audit_sqlite")


def fig5_sumo_equal_clearance():
    with open(os.path.join(RES_V2, "sumo_equal_clearance_comparison.json"), encoding="utf-8") as f:
        comp = json.load(f)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.16, 2.75))
    modes = ["fixed_time", "actuated", "max_pressure"]
    labels = ["Fixed-Time", "Actuated", "Max-Pressure"]
    x = np.arange(len(modes))
    w = 0.34

    # (a) Old (unequal/zero clearance) vs New (equal 3s y + 2s ar) wait at 300 s
    old_w = [comp["old_vs_new_300s"][m]["avg_wait_per_veh_s"]["old_mean"] for m in modes]
    new_w = [comp["old_vs_new_300s"][m]["avg_wait_per_veh_s"]["new_mean"] for m in modes]
    new_sd = [comp["summaries"]["300s"][m]["avg_wait_per_veh_s"]["sd"] for m in modes]
    ax1.bar(x - w / 2, old_w, width=w, color=C_GRAY, hatch="///", edgecolor="white", label="Old (unequal clearance)")
    ax1.bar(x + w / 2, new_w, width=w, yerr=new_sd, capsize=2.5, color=C_BLUE, edgecolor="white", label="New (3 s y + 2 s AR, SD)")
    for i, (ov, nv) in enumerate(zip(old_w, new_w)):
        ax1.text(i - w / 2, ov + 0.06, f"{ov:.2f}", ha="center", va="bottom", fontsize=6.5)
        ax1.text(i + w / 2, nv + new_sd[i] + 0.06, f"{nv:.2f}", ha="center", va="bottom", fontsize=6.5)
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels)
    ax1.set_ylabel("Mean Vehicle Waiting Time (s)")
    ax1.set_ylim(0, 3.0)
    ax1.set_title("(a) SUMO 1.29 Wait Time (300 s, n = 5)")
    ax1.legend(loc="upper right", frameon=True, facecolor="white")

    # (b) Equal-clearance 900 s mean time loss (297/297 arrived)
    tl_m = [comp["summaries"]["900s"][m]["mean_time_loss_s"]["mean"] for m in modes]
    tl_s = [comp["summaries"]["900s"][m]["mean_time_loss_s"]["sd"] for m in modes]
    ax2.bar(x, tl_m, width=0.50, yerr=tl_s, capsize=3, color=[C_GRAY, C_ORANGE, C_GREEN], edgecolor="white")
    for i, (mv, sv) in enumerate(zip(tl_m, tl_s)):
        ax2.text(i, mv + sv + 1.0, f"{mv:.1f} s", ha="center", va="bottom", fontsize=7.0)
    ax2.set_xticks(x)
    ax2.set_xticklabels(labels)
    ax2.set_ylabel("Mean Trip Time Loss (s)")
    ax2.set_ylim(0, 52)
    ax2.set_title("(b) Equal-Clearance Time Loss (900 s, SD, n = 5)")

    fig.tight_layout()
    _save(fig, "fig5_sumo_equal_clearance")


def fig6_cv_profile():
    with open(os.path.join(RES_OLD, "cv_eval_metrics.json"), encoding="utf-8") as f:
        data = json.load(f)

    counts = data["demand"]["queues"]
    entries = data["demand"]["entries"]
    lat = data["latency_summary"]
    d_frames = int(data["demand"]["frames_analyzed"])
    v_frames = int(data["detector"]["frames_processed"])
    d_ms = float(lat["demand_ms_per_frame"])
    v_total_s = float(lat["violation_total_s"])
    v_ms = (v_total_s * 1000.0) / v_frames
    d_fps = d_frames / float(lat["demand_total_s"])
    v_fps = v_frames / v_total_s  # computed from totals: 90 / 23.468 = 3.84 FPS

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.16, 2.55))
    apps = ["N", "S", "E", "W"]
    xa = np.arange(len(apps))
    w = 0.35
    ax1.bar(xa - w / 2, [counts[a] for a in apps], width=w, color=C_BLUE, edgecolor="white", label="Final ROI occupancy")
    ax1.bar(xa + w / 2, [entries[a] for a in apps], width=w, color=C_GREEN, hatch="///", edgecolor="white", label="Unique tracked entries")
    ax1.set_xticks(xa)
    ax1.set_xticklabels(apps)
    ax1.set_ylabel("Vehicle Count (Uncalibrated ROI)")
    ax1.set_title("(a) Pilot Approach Counts (10 Sampled Frames)")
    ax1.legend(loc="upper right", frameon=True, facecolor="white")

    labels = [f"Demand Estimation\n({d_frames} sampled frames)", f"Violation + ANPR\n({v_frames} frames)"]
    vals = [d_ms, v_ms]
    notes = [f"{d_ms:.1f} ms/f\n({d_fps:.2f} FPS)", f"{v_ms:.1f} ms/f\n({v_fps:.2f} FPS)"]
    ax2.bar(labels, vals, color=[C_BLUE, C_ORANGE], width=0.50, edgecolor="white")
    for i, (v, nt) in enumerate(zip(vals, notes)):
        ax2.text(i, v + 8, nt, ha="center", va="bottom", fontsize=7.0)
    ax2.set_ylabel("Mean Latency per Frame (ms)")
    ax2.set_ylim(0, 330)
    ax2.set_title("(b) CPU Pipeline Profile (FPS from Totals)")

    fig.tight_layout()
    _save(fig, "fig6_cv_profile")


def main():
    fig1_ambulance_and_cost()
    fig2_ablation_and_dropout()
    fig3_clock_skew_v2()
    fig4_audit_sqlite()
    fig5_sumo_equal_clearance()
    fig6_cv_profile()
    print(f"[plots-v2] All 6 IEEE vector PDF figures saved to {FIG_DIR}")


if __name__ == "__main__":
    main()
