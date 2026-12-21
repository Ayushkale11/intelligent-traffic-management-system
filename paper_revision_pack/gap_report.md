# ITMS Paper Revision Pack — Gap Report

Assessment of 8 revision capabilities against actual workspace code (`E:\EDI TY`). No source files were modified.

---

## 1. Can the benchmark run Fixed-time + Green Corridor and Actuated + Green Corridor?

- **Status:** **`PARTIAL`**
- **File references:** `Green Corridor/Vichaar2/backend/benchmark_policies.py:67-79, 353-368, 390-405`
- **Explanation:** `_simulate_policy(policy_mode, use_green_corridor=...)` already accepts any `policy_mode` combined with `use_green_corridor=True` (`benchmark_policies.py:67-68`). However, both `run_policy_benchmark()` (`lines 355-366`) and `run_multiseed_benchmark()` (`lines 392-402`) omit `("fixed_time", True)` and `("actuated", True)` from their hardcoded `runs` / `policies` lists.
- **What needs to change:** Add `("fixed_time", True)` and `("actuated", True)` to the `runs` / `policies` lists in `benchmark_policies.py` (no simulator logic changes required).

---

## 2. Can it run Max-Pressure without Green Corridor on all four profiles?

- **Status:** **`YES`**
- **File references:** `Green Corridor/Vichaar2/backend/benchmark_policies.py:390-402`, `research_benchmarks.py:42-46`, `research_results/SUMMARY.md:12,20,29,38`
- **Explanation:** `("max_pressure", False)` is already included and executed across all four scenarios (`low`, `rush_hour`, `incident_blockage`, `multi_ambulance`) with seeds `[11, 22, 33, 44, 55]` and `steps=180`. Results are already saved in `research_results/exp1_multiseed_policies.csv` and `research_results/SUMMARY.md`.

---

## 3. Does it log per-vehicle waiting times for non-ambulance vehicles?

- **Status:** **`NO`**
- **File references:** `Green Corridor/Vichaar2/backend/benchmark_policies.py:306-349`, `sumo_paper_eval.py:96-113`
- **Explanation:**
  - `benchmark_policies.py` is a fluid/queue simulator without individual non-ambulance vehicle objects — it tracks aggregate per-approach red-wait counters (`waits[ji][a]`) and exports episode-level `avg_wait_s`, `p95_wait_s`, `max_wait_s`, and `jains_fairness` only.
  - `sumo_paper_eval.py` iterates over `traci.vehicle.getIDList()` to sum `total_wait_s`, but discards individual `vid` values and writes only episode-level `avg_wait_per_veh_s`.

---

## 4. Does it record whether an ambulance trip was cut off by the 180 s limit?

- **Status:** **`PARTIAL`**
- **File references:** `Green Corridor/Vichaar2/backend/benchmark_policies.py:322, 336`, `research_results/SUMMARY.md:21,30`
- **Explanation:** There is no explicit boolean `amb_timed_out` / `cutoff` field. Instead, `amb_trip_s = round(amb_arrived_t - amb_start_t, 1) if amb_arrived_t is not None else None` (`benchmark_policies.py:322`). Unfinished trips appear as `null` in raw JSON / blank in CSV / `None ± None` in `SUMMARY.md` (when all 5 seeds time out). If only *some* seeds time out, `_mean_std()` (`benchmark_policies.py:45-53`) silently drops `None` entries and computes mean ± std over only the completed seeds without reporting the completion count.

---

## 5. Does the clock-skew script compute the rate of correctly cited true violations?

- **Status:** **`NO`**
- **File references:** `research_benchmarks.py:168-221`
- **Explanation:** `exp4_clock_skew_enforcement` counts `legit_red` (`actual in ("RED", "ALL_RED")`, `lines 186-188`) and records `red_samples`, **but it never increments a true-positive counter** (`naive_tp`, `yellow_tp`, `skew_tp`) when `is_actually_red` and `*_cite` are both `True`. It reports only false-citation rates (over `non_red_total`) and abstention rate (over total `samples`).

---

## 6. Can camera-derived counts (not simulator counts) drive the controller?

- **Status:** **`PARTIAL`** (YES in live Flask server; NO in offline benchmark script)
- **File references:** `Green Corridor/Vichaar2/backend/app.py:164, 1905-1922, 2262-2306`, `VD/camera_demand.py:100-185`, `Green Corridor/Vichaar2/backend/benchmark_policies.py:125-150`
- **Explanation:**
  - **Live server (`app.py:1905-1918`):** **YES.** When `CAMERA_DEMAND_STORE[str(j_id)]` is enabled and fresh (`age_s <= CAMERA_DEMAND_TTL_S = 120.0`), the controller replaces `queues[a]` and `waits[a]` with the camera-derived counts/waits pushed by `VD/camera_demand.py` to `/camera-demand` (or `/get-corridor-signals`). If expired, it enters `FAILSAFE_LOCAL` (`lines 1919-1921`).
  - **Offline benchmark (`benchmark_policies.py`):** **NO.** Uses synthetic Bernoulli arrival rates (`SCENARIO_RATES`) with optional Gaussian multiplicative count noise (`count_noise_pct`), not real camera frame outputs.

---

## 7. Are there tests for truncation, replay, rollback, or spoofed emergency requests?

- **Status:** **`PARTIAL`**
- **File references:** `test_traffic_integration.py:316-345, 413-465, 537-625`, `Green Corridor/Vichaar2/backend/app.py:379-452`
- **Breakdown:**
  - **Spoofed / unauthorized emergency requests:** **YES** — `test_driver_auth_and_dispatch_tokens` (`test_traffic_integration.py:316-345`) tests wrong password, invalid HMAC token (`Bearer bad|sig`), unauthenticated preemption rejected (401) when `DISPATCH_AUTH_REQUIRED=True`, and logout token revocation.
  - **Interior / head deletion (missing entry):** **YES** — `test_sqlite_missing_entry_and_tampered_hmac_fail_closed` (`test_traffic_integration.py:557-590`) deletes `seq=2` and confirms `chain_valid=False` and `verification_status="INVALID"`.
  - **Tail truncation (deleting latest rows):** **NO** — not tested, and `verify_signal_chain()` (`app.py:379-452`) does not compare `expected_seq` against `signal_audit_meta.next_seq`.
  - **Replay attack (re-submitting a valid old token or old audit record):** **NO** dedicated test for replaying a captured emergency request payload within token TTL, nor for replaying an old database snapshot (rollback).
  - **Rollback attack (restoring an older consistent SQLite backup):** **NO** test and no external monotonic anchor/checkpoint outside SQLite.

---

## 8. Is there an SQLite latency benchmark?

- **Status:** **`NO`**
- **File references:** `research_benchmarks.py:230-310`
- **Explanation:** `exp5_audit_tamper_and_scalability` explicitly passes an in-memory dict (`store = {}`) to `append_signal_audit` and `verify_signal_chain` (`research_benchmarks.py:259-273`). It measures pure in-memory Python SHA-256 + HMAC speed (`18.1–20.6 µs/entry`), **not** persistent SQLite `WAL` + `synchronous=FULL` fsync latency. Searching `research_benchmarks.py` for `sqlite` / `SQLite` returned zero matches.
