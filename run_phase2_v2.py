"""Phase 2 runner: executes exp4_v2_clock_skew_enforcement -> research_results_v2/exp4_v2_*.csv/json."""
import csv
import json
import os
import research_benchmarks as rb

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "research_results_v2")


def _write_csv(path, rows):
    if not rows:
        return
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    res = rb.exp4_v2_clock_skew_enforcement()
    _write_csv(os.path.join(OUT_DIR, "exp4_v2_baselines.csv"), res["baselines"])
    _write_csv(os.path.join(OUT_DIR, "exp4_v2_skew_aware.csv"), res["skew_aware"])
    _write_csv(os.path.join(OUT_DIR, "exp4_v2_all.csv"), res["baselines"] + res["skew_aware"])
    with open(os.path.join(OUT_DIR, "exp4_v2_summary.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)
    print(f"[phase2] Wrote {len(res['baselines'])} baseline rows and {len(res['skew_aware'])} skew-aware rows to {OUT_DIR}")


if __name__ == "__main__":
    main()
