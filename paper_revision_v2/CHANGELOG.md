# Changelog — `paper-revision-v2`

Every code, test, experiment, figure, and paper change made on branch `paper-revision-v2` (from `feature/hardening-audit-fixes` `74e882a`).

## Phase 1 (`e2f9cdb`)
- `Green Corridor/Vichaar2/backend/benchmark_policies.py`:
  - Added `fallback_enabled` and `camera_ttl_s` to `_simulate_policy()` (holds J1 last-known counts before TTL or when fallback disabled).
  - Added `amb_completed`, `ambulance_trip_censored_s` (right-censored at `160.0 s` elapsed for `amb_start_t=20`, `steps=180`), `amb_horizon_steps`, `amb_elapsed_limit_s`, `seed`, `stale_hold_ticks`.
  - Added `("fixed_time", True)` and `("actuated", True)` to both `run_policy_benchmark()` and `run_multiseed_benchmark()`.
- `test_traffic_integration.py:121`: Updated hardcoded run-count expectation `len(results) == 10` → `12` (only edit to an existing test in the entire revision).
- `run_phase1_v2.py`: Reproducible runner writing `research_results_v2/exp1..exp3*.csv/json` (PPO v2 & v3 real weights loaded via GC venv).

## Phase 1b (`7c0a608`)
- `run_phase1b_v2.py`: 30-seed (`11..40`) ablation (`exp2_ablation_30seeds*`), 30-seed preemption cost (`exp1_preemption_30seeds*`), and 400-step uncensored ambulance horizon (`exp1_horizon400*`).
- `paper_revision_v2/CLAIMS_REPORT.md`: Created initial claims report reattributing the `52.5%` ambulance reduction to preemption.

## Phase 2 (`cd51693`)
- `research_benchmarks.py`: Added `exp4_v2_clock_skew_enforcement()` (kept old `exp4_clock_skew_enforcement` untouched) with Gaussian & uniform offsets, assumed latency `L in {0,100,300,600} ms`, fixed independent windows `W in {100,250,500} ms`, uniform & stress sampling, true-positive counters, Wilson 95% CIs, and exact one-sided 95% Clopper–Pearson upper bounds for zero counts.
- `run_phase2_v2.py`: Runner saving `research_results_v2/exp4_v2_*.csv/json`.

## Phase 3 (`a6076a0`)
- `Green Corridor/Vichaar2/backend/signal_audit_store.py`: Added `meta_sig` HMAC column (with idempotent `ALTER TABLE` migration) covering `(junction_id, next_seq, anchor_seq, anchor_hash, head_entry_hash)` and optional atomic external signed checkpoint JSON (`checkpoint_path`).
- `Green Corridor/Vichaar2/backend/app.py`: Added `_sign_audit_meta()`, tail-truncation check (`head_seq == next_seq - 1`), `meta_sig` check, and optional external checkpoint rollback check inside `verify_signal_chain()`.
- `test_traffic_integration.py`: Appended `TestAuditSecurityPhase3` (5 new tests).
- `research_benchmarks.py` & `run_phase3_v2.py`: Added and ran `exp6_sqlite_latency()` (`WAL`, `synchronous=FULL`).
- Saved pre-Phase-3 checks: `research_results_v2/exp2_spillback_stress_30seeds.{csv,json}`, `research_results_v2/exp4_v2_true_red_breakdown.csv`.

## Phase 3c (`6d031b8`)
- `Green Corridor/Vichaar2/backend/app.py`: Shortened default `DISPATCH_TOKEN_TTL_S` from `3600` to `900` s; added bounded FIFO replay cache (`REPLAY_CACHE_MAX=10000`, `REPLAY_WINDOW_S=60` s); added `_VERIFIED_CHAIN_CACHE` (284.1× warm lookup speedup at 5,000 entries).
- `test_traffic_integration.py`: Added `test_replay_impact_and_nonce_mitigation`.
- `research_results_v2/exp6_sqlite_latency.json`: Logged `NVMe 2550 Micron 1024GB` SSD (`E: NTFS`).
- `research_results_v2/exp6_lookup_cache_benchmark.json`: Logged before/after lookup latencies.

## Phase 3d (`8af4b0f`)
- `Green Corridor/Vichaar2/backend/signal_audit_store.py`: Deduplicated helper methods and added zero-open-handle `read_change_token()` (SHA-256 of 128 B DB header + WAL head/tail) and `close()`.
- `Green Corridor/Vichaar2/backend/app.py`: Added `REQUIRE_DISPATCH_NONCE` (mandatory in production), `VERIFY_CACHE_TTL_S = 5.0` s, fixed out-of-process DB tamper masking bug in `_get_chain_for_read()`.
- `Green Corridor/Vichaar2/frontend/dashboard.html`: Sends fresh `request_nonce` (`crypto.randomUUID()`) and `request_ts` on every `/get-corridor-signals` POST.
- `test_traffic_integration.py`: Added `TestPhase3dCacheAndReplay` (4 new tests).

## Phase 3e (`5c5765c`)
- `Green Corridor/Vichaar2/backend/app.py`: Added `use_cache=True` parameter to `lookup_signal_at_time()`; forced `use_cache=False` on `/signal-state/<id>` (`line 2565`) and `/signal-audit/<id>` (`line 2619`); corrected `_audit_files_sig()` docstring (stating it is a cache-invalidation heuristic, not a security boundary).
- `test_traffic_integration.py`: Added `test_preserved_timestamp_tamper_detected` (42/42 Python tests pass).

## Phase 4 (`3075776`)
- `sumo_paper_eval.py`: Added `--equal-clearance` mode enforcing identical 3 s yellow + 2 s all-red + 10 s min green via TraCI `setRedYellowGreenState` without editing `v3.net.xml`, `--tripinfo-output` vehicle-level CSV export, `fuel_g` unit fix (mg/s → g), and `_open_traci()` using `--remote-port` + `subprocess.DEVNULL` to avoid Windows pipe deadlock.
- Saved `research_results_v2/sumo_equal_clearance_{300s,900s}.{csv,json}`, `_vehicles_{300s,900s}.csv`, and `sumo_equal_clearance_comparison.json` (incl. 60 s J1 phase traces & paired 95% t-CIs).

## Phase 5 (`a58efa8`)
- `e2e_camera_to_enforcement.py`: End-to-end camera-to-evidence-bundle script logging per-stage timings to `research_results_v2/e2e_camera_to_enforcement.json`.

## Phase 6 (`07a3da0`)
- `generate_paper_plots_v2.py`: Regenerated 6 IEEE vector PDF figures (+ 300 DPI PNGs) strictly from `research_results_v2/` (and `research_results/cv_eval_metrics.json` for `fig6`).

## Phase 7 (this commit)
- `paper/main.tex` & `paper/references.bib`: Rewritten in IEEEtran conference format with verified DOIs, 241-word abstract, parameter & PPO tables, honest attribution, equal-clearance SUMO results, SQLite durability/cache numbers, governance/ethics subsections, and `% AUTHOR-DECISION` wrappers for missing assets.
- `paper/build_pdf_v2.py`: Built updated `paper/main.pdf` and copied to `paper_revision_v2/main.pdf`.
- `paper_revision_v2/{CHANGELOG,NUMBER_TRACE,CLAIMS_REPORT,TODO_FOR_AUTHORS}.md` & `research_results_v2/tests_after_final.txt`.
