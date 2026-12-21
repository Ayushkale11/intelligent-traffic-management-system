"""
Generate publication-ready IEEE-style figures (300 DPI PNG + vector PDF)
from ./research_results/*.csv into ./research_results/figures/.

Usage:
  python generate_paper_plots.py
"""

import json
import os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
RES_DIR = os.path.join(ROOT_DIR, "research_results")
FIG_DIR = os.path.join(RES_DIR, "figures")

# Clean publication styling
plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9.5,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.5,
    "legend.fontsize": 8.0,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linestyle": "--",
    "figure.dpi": 150,
})

COLORS = {
    "fixed_time": "#64748b",
    "actuated": "#0284c7",
    "max_pressure": "#059669",
    "density_fair": "#7c3aed",
    "ppo": "#d97706",
    "ppo_v3": "#dc2626",
}


def _save(fig, stem):
    os.makedirs(FIG_DIR, exist_ok=True)
    png_path = os.path.join(FIG_DIR, f"{stem}.png")
    pdf_path = os.path.join(FIG_DIR, f"{stem}.pdf")
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    fig.savefig(pdf_path, bbox_inches="tight")
    plt.close(fig)
    print(f"[plots] Saved {png_path} and {pdf_path}")


def plot_fig1_policy_comparison():
    df = pd.read_csv(os.path.join(RES_DIR, "exp1_multiseed_policies.csv"))
    scenarios = ["low", "rush_hour", "incident_blockage", "multi_ambulance"]
    labels = ["Low", "Rush Hour", "Incident\nBlockage", "Multi-\nAmbulance"]

    # Compare key normal + GC policies cleanly
    series = [
        ("fixed_time", False, "Fixed-Time", COLORS["fixed_time"], ""),
        ("actuated", False, "Actuated", COLORS["actuated"], ""),
        ("max_pressure", False, "Max-Pressure", COLORS["max_pressure"], ""),
        ("max_pressure", True, "Max-Pressure + GC", "#047857", "//"),
        ("ppo_v3", False, "PPO v3", COLORS["ppo_v3"], ""),
        ("ppo_v3", True, "PPO v3 + GC", "#991b1b", "//"),
        ("density_fair", True, "Density-Fair + GC", COLORS["density_fair"], "//"),
    ]

    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.1))
    x = np.arange(len(scenarios))
    w = 0.115

    metrics = [
        ("avg_wait_mean_s", "avg_wait_std_s", "(a) Average Vehicle Wait (s)", "Avg Wait (s)"),
        ("ambulance_trip_mean_s", "ambulance_trip_std_s", "(b) Ambulance Trip Time (s)", "Trip Time (s)"),
        ("jains_fairness_mean", "jains_fairness_std", "(c) Approach Fairness (Jain's Index)", "Jain's Index (0–1)"),
    ]

    for ax, (m_col, s_col, title, ylabel) in zip(axes, metrics):
        for idx, (mode, gc, label, color, hatch) in enumerate(series):
            means, stds = [], []
            for sc in scenarios:
                sub = df[(df["scenario"] == sc) & (df["policy_mode"] == mode) & (df["green_corridor"] == gc)]
                if len(sub) and pd.notna(sub.iloc[0][m_col]):
                    means.append(float(sub.iloc[0][m_col]))
                    stds.append(float(sub.iloc[0][s_col]) if pd.notna(sub.iloc[0][s_col]) else 0.0)
                else:
                    means.append(0.0)
                    stds.append(0.0)
            offset = (idx - (len(series) - 1) / 2.0) * w
            ax.bar(
                x + offset, means, width=w, yerr=stds, capsize=2,
                color=color, edgecolor="white", linewidth=0.5, hatch=hatch,
                label=label if ax is axes[0] else None,
                error_kw={"elinewidth": 0.8, "alpha": 0.8},
            )
        ax.set_title(title)
        ax.set_ylabel(ylabel)
        ax.set_xticks(x)
        ax.set_xticklabels(labels)
        if m_col == "jains_fairness_mean":
            ax.set_ylim(0.65, 1.04)

    handles, leg_labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, leg_labels, loc="upper center", ncol=7, frameon=False, bbox_to_anchor=(0.5, 1.06))
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    _save(fig, "fig1_policy_comparison")


def plot_fig2_clock_skew():
    df = pd.read_csv(os.path.join(RES_DIR, "exp4_clock_skew_enforcement.csv"))
    skews = df["clock_skew_ms"].values

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 3.8))

    ax1.plot(skews, df["naive_false_citation_pct"], "o-", color="#dc2626", linewidth=2, label="Naive Live-Poll")
    ax1.plot(skews, df["yellow_aware_false_citation_pct"], "s--", color="#d97706", linewidth=2, label="Yellow-Aware (No Skew Guard)")
    ax1.plot(skews, df["skew_aware_false_citation_pct"], "^-", color="#059669", linewidth=2.4, label="Signed Audit + Skew Guard (Ours)")
    ax1.set_title("(a) False Red-Light Citation Rate vs. NTP Skew")
    ax1.set_xlabel("Camera–Controller NTP Clock Skew (±ms)")
    ax1.set_ylabel("False Citation Rate (%)")
    ax1.set_ylim(-2, 46)
    ax1.legend(loc="center right", frameon=True, facecolor="white", framealpha=0.9)

    ax2.bar(skews.astype(str), df["skew_aware_abstained_pct"], color="#0284c7", width=0.58, edgecolor="white")
    for i, v in enumerate(df["skew_aware_abstained_pct"]):
        ax2.text(i, v + 1.2, f"{v:.1f}%", ha="center", va="bottom", fontsize=8)
    ax2.set_title("(b) Crossings Routed to Human Review (Abstained)")
    ax2.set_xlabel("NTP Clock Skew Window (±ms)")
    ax2.set_ylabel("Abstained Crossings (%)")
    ax2.set_ylim(0, max(56, float(df["skew_aware_abstained_pct"].max()) + 10))

    fig.tight_layout()
    _save(fig, "fig2_clock_skew_false_citations")


def plot_fig3_uncertainty_and_ablation():
    df_u = pd.read_csv(os.path.join(RES_DIR, "exp3_uncertainty_dropout.csv"))
    df_a = pd.read_csv(os.path.join(RES_DIR, "exp2_ablation.csv"))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.8, 3.9))

    for label, color, marker in [
        ("No Dropout", "#0284c7", "o"),
        ("J1 Dropout 15s (t=60..75)", "#dc2626", "s"),
    ]:
        sub = df_u[df_u["dropout"] == label].sort_values("count_noise_pct")
        ax1.errorbar(
            sub["count_noise_pct"], sub["avg_wait_mean_s"], yerr=sub["avg_wait_std_s"],
            color=color, marker=marker, linewidth=2, capsize=3, label=label,
        )
    ax1.set_title("(a) Robustness to Count Noise & 15s Camera Dropout")
    ax1.set_xlabel("Multiplicative Queue-Count Noise σ (%)")
    ax1.set_ylabel("Average Vehicle Wait (s)")
    ax1.set_ylim(16, 26)
    ax1.legend(loc="lower left", frameon=True, facecolor="white")

    short_names = [
        v.replace("Full Safety Stack", "Full Stack")
         .replace("No Post-Corridor Recovery", "No Recovery")
         .replace("No Spillback Gating", "No Spillback")
         .replace("No Clearance Interlock (Unsafe)", "No Clearance\n(Unsafe)")
        for v in df_a["variant"]
    ]
    x = np.arange(len(short_names))
    w = 0.27
    ax2.bar(x - w, df_a["avg_wait_mean_s"], width=w, yerr=df_a["avg_wait_std_s"], capsize=2, color="#7c3aed", label="Avg Wait (s)")
    ax2.bar(x, df_a["overflow_ticks_total"], width=w, color="#d97706", label="Overflow Ticks")
    unsafe_vals = df_a["unsafe_direct_switches_total"].values
    bars_u = ax2.bar(x + w, np.minimum(unsafe_vals, 30), width=w, color="#dc2626", label="Unsafe Switches (capped)")
    for b, raw_u in zip(bars_u, unsafe_vals):
        if raw_u > 30:
            ax2.text(b.get_x() + b.get_width() / 2, 30.8, f"{int(raw_u)}!", ha="center", va="bottom", fontsize=7.8, fontweight="bold", color="#dc2626")
        else:
            ax2.text(b.get_x() + b.get_width() / 2, raw_u + 0.6, f"{int(raw_u)}", ha="center", va="bottom", fontsize=7.5, color="#dc2626")
    ax2.set_title("(b) Safety-Stack Ablation (Incident Blockage)")
    ax2.set_xticks(x)
    ax2.set_xticklabels(short_names, fontsize=8.0)
    ax2.set_ylabel("Value (s / ticks / count)")
    ax2.set_ylim(0, 38)
    ax2.legend(loc="upper center", ncol=3, frameon=True, facecolor="white", fontsize=7.3)

    fig.tight_layout()
    _save(fig, "fig3_uncertainty_and_ablation")


def plot_fig4_scalability():
    df_c = pd.read_csv(os.path.join(RES_DIR, "exp5_chain_perf.csv"))
    df_t = pd.read_csv(os.path.join(RES_DIR, "exp5_tick_scaling.csv"))

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 3.8))

    ax1.plot(df_c["entries"], df_c["append_total_ms"], "o-", color="#0284c7", linewidth=2, label="Append & Sign Total (ms)")
    ax1.plot(df_c["entries"], df_c["verify_total_ms"], "s--", color="#059669", linewidth=2, label="Full Chain Verify (ms)")
    ax1.set_title("(a) Hash-Chained Signal Audit Overhead")
    ax1.set_xlabel("Chained Transition Entries")
    ax1.set_ylabel("Elapsed Time (ms)")
    ax1.legend(loc="upper left", frameon=True, facecolor="white")

    ax2.plot(df_t["junctions"], df_t["avg_tick_ms"], "^-", color="#dc2626", linewidth=2.2, label="Avg Tick Latency (ms)")
    for xv, yv in zip(df_t["junctions"], df_t["avg_tick_ms"]):
        ax2.text(xv, yv + 0.035, f"{yv:.3f} ms", ha="center", va="bottom", fontsize=7.8)
    ax2.set_title("(b) Controller Tick Scaling (4 → 32 Junctions)")
    ax2.set_xlabel("Number of Controlled Junctions")
    ax2.set_ylabel("Mean Tick Time (ms)")
    ax2.set_xticks(df_t["junctions"].values)
    ax2.set_xlim(2, 35)
    ax2.set_ylim(0, float(df_t["avg_tick_ms"].max()) * 1.25)
    ax2.legend(loc="upper left", frameon=True, facecolor="white")

    fig.tight_layout()
    _save(fig, "fig4_audit_scalability")


def plot_fig5_cv_eval():
    cv_path = os.path.join(RES_DIR, "cv_eval_metrics.json")
    if not os.path.exists(cv_path):
        print("[plots] Skipping fig5 (cv_eval_metrics.json not found yet).")
        return
    with open(cv_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    counts = data.get("demand", {}).get("queues", {})
    entries = data.get("demand", {}).get("entries", {})
    approaches = ["N", "S", "E", "W"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.0, 3.7))
    x = np.arange(len(approaches))
    w = 0.36
    ax1.bar(x - w / 2, [counts.get(a, 0) for a in approaches], width=w, color="#0284c7", label="Final Queue Estimate")
    ax1.bar(x + w / 2, [entries.get(a, 0) for a in approaches], width=w, color="#059669", label="Unique Tracked Entries")
    ax1.set_title("(a) Camera Demand by Approach (Real Video)")
    ax1.set_xticks(x)
    ax1.set_xticklabels(approaches)
    ax1.set_ylabel("Vehicle Count")
    ax1.legend(loc="upper right", frameon=True, facecolor="white")

    lat = data.get("latency_summary", {})
    det = data.get("detector", {})
    dem = data.get("demand", {})
    d_frames = max(1, int(dem.get("frames_analyzed", 1)))
    v_frames = max(1, int(det.get("frames_processed", 1)))
    d_ms = float(lat.get("demand_ms_per_frame", 0.0))
    v_ms = (float(lat.get("violation_total_s", 0.0)) * 1000.0) / v_frames
    d_fps = float(lat.get("demand_fps", 1000.0 / max(0.01, d_ms)))
    v_fps = v_frames / max(0.001, float(lat.get("violation_total_s", 1.0)))

    labels = [
        f"Demand Estimation\n(YOLOv8+ByteTrack, {d_frames} sampled)",
        f"Violation + ANPR Pipeline\n(3 Models+EasyOCR, {v_frames} frames)",
    ]
    vals = [d_ms, v_ms]
    fps_notes = [f"{d_ms:.1f} ms/f\n({d_fps:.2f} FPS)", f"{v_ms:.1f} ms/f\n({v_fps:.2f} FPS)"]
    bars = ax2.bar(labels, vals, color=["#0284c7", "#d97706"], width=0.50, edgecolor="white")
    for b, v, note in zip(bars, vals, fps_notes):
        ax2.text(b.get_x() + b.get_width() / 2, v + max(vals) * 0.03, note, ha="center", va="bottom", fontsize=8.3)
    ax2.set_title("(b) End-to-End CPU Inference Latency (Same Unit)")
    ax2.set_ylabel("Latency (ms / frame)")
    ax2.set_ylim(0, max(1.0, max(vals) * 1.32))

    fig.tight_layout()
    _save(fig, "fig5_cv_pipeline_profile")


def main():
    plot_fig1_policy_comparison()
    plot_fig2_clock_skew()
    plot_fig3_uncertainty_and_ablation()
    plot_fig4_scalability()
    plot_fig5_cv_eval()
    print(f"[plots] All figures saved to {FIG_DIR}")


if __name__ == "__main__":
    main()
