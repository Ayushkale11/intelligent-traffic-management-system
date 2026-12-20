"""Phase 3 runner: executes exp6_sqlite_latency -> research_results_v2/exp6_*.csv/json."""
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
    res = rb.exp6_sqlite_latency()
    _write_csv(os.path.join(OUT_DIR, "exp6_sqlite_chain_perf.csv"), res["chain_length_perf"])
    _write_csv(os.path.join(OUT_DIR, "exp6_sqlite_concurrency.csv"), res["concurrency_perf"])
    with open(os.path.join(OUT_DIR, "exp6_sqlite_latency.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
