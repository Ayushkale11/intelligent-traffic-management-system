# Number Trace — `paper/main.tex` → Source File & Column

Every quantitative claim in the revised abstract, results, and tables maps directly to a generated file in this repository.

| Paper Value | Source File | Column / Field / Formula |
|---|---|---|
| `151.8 ± 0.8 s → 72.5 ± 0.9 s` (`−52.2%`, rush Fixed-Time) | `research_results_v2/exp1_horizon400_summary.csv`, `exp1_horizon400_paired_ci.csv` | `trip_mean_s`, `trip_sd_s`, `pct_change` (`-52.24`) |
| `116.4 ± 11.2 s → 71.5 ± 0.3 s` (`−38.5%`, rush Actuated) | `research_results_v2/exp1_horizon400_summary.csv`, `exp1_horizon400_paired_ci.csv` | `trip_mean_s`, `trip_sd_s`, `pct_change` (`-38.54`) |
| `99.3 ± 17.5 s → 71.7 ± 0.5 s` (`−27.8%`, rush Max-Pressure) | `research_results_v2/exp1_horizon400_summary.csv`, `exp1_horizon400_paired_ci.csv` | `trip_mean_s`, `trip_sd_s`, `pct_change` (`-27.84`) |
| `71.43 s` free-flow floor | `benchmark_policies.py:21-22` | `CORRIDOR_LENGTH_M / AMBULANCE_FREE_SPEED_MPS = 1000.0 / 14.0` |
| `151.3 → 71.8 s` (`−52.5%`, inc. Fixed-Time) | `research_results_v2/exp1_horizon400_paired_ci.csv` | `nogc_mean`, `gc_mean`, `pct_change` (`-52.55`) |
| `115.7 → 71.4 s` (`−38.2%`, inc. Actuated) | `research_results_v2/exp1_horizon400_paired_ci.csv` | `nogc_mean`, `gc_mean`, `pct_change` (`-38.24`) |
| `93.4 → 71.4 s` (`−23.5%`, inc. Max-Pressure) | `research_results_v2/exp1_horizon400_paired_ci.csv` | `nogc_mean`, `gc_mean`, `pct_change` (`-23.5`) |
| `+0.45..+0.76 s` Δ avg wait (400 s rush) | `research_results_v2/exp1_horizon400_paired_ci.csv` | `diff_mean`, `ci95_low`, `ci95_high` (`metric=avg_wait_s`) |
| `+1.58 s [1.51, 1.65]`, `+7.73 s`, `−0.0415` (180 s rush MP) | `research_results_v2/exp1_preemption_30seeds_paired_ci.csv` | `diff_mean`, `ci95_low`, `ci95_high` |
| `+13.40 s [12.56, 14.24]` (180 s multi_amb MP p95) | `research_results_v2/exp1_preemption_30seeds_paired_ci.csv` | `diff_mean`, `ci95_low`, `ci95_high` (`metric=p95_wait_s`) |
| `91.0 ± 4.6` unsafe switches (`2,730` total, CI `[89.3, 92.7]`), `−11.50 s` wait | `research_results_v2/exp2_ablation_30seeds.csv`, `exp2_ablation_30seeds_paired_ci.csv` | `unsafe_switches_mean/sd/total`, `diff_mean`, `ci95_low/high` |
| `+0.125 s [0.030, 0.219]` recovery ablation | `research_results_v2/exp2_ablation_30seeds_paired_ci.csv` | `No Post-Corridor Recovery`, `metric=avg_wait_s` |
| `−0.03 [−0.67, 0.61]` std spillback; `+2.37 [1.19, 3.54]` stressed (`633` holds, `501` vs `430`) | `research_results_v2/exp2_spillback_stress_30seeds.csv` | `ovf_diff_mean`, `ovf_ci95_low/high`, `full_total_spillback_holds`, `nogate_overflow_total` |
| `TTL=120 s` never activates on 15–60 s dropout | `research_results_v2/exp3_dropout_durations_ttl.csv` | `failsafe_ticks_mean = 0.0` for `camera_ttl_s=120.0` |
| `0/5,173` FP (CP upper `0.058%`), `93.87%` TP, `59.2` ref/1k (`σ=100, W=250`) | `research_results_v2/exp4_v2_skew_aware.csv` | `false_citations`, `non_red_events`, `false_citation_ci95_high_pct=0.0579`, `correct_citation_pct`, `referrals_per_1000` |
| `6.13%` (`296`) referred, `0.0%` (`0`) missed | `research_results_v2/exp4_v2_true_red_breakdown.csv` | `referred_for_review_red_pct`, `missed_no_referral_red_pct` |
| `0.43%–3.17%` (`cite_on_red_only`), `17.49%–20.49%` (`cite_on_yellow`) | `research_results_v2/exp4_v2_baselines.csv` | `false_citation_pct` (`gaussian, param=100, L=0..600`) |
| `13/5,150` (`0.25%`), `11` missed (`σ=250, W=250`); `78/5,161` (`1.51%`), `80` missed (`σ=500, W=100`) | `research_results_v2/exp4_v2_skew_aware.csv`, `exp4_v2_true_red_breakdown.csv` | `false_citations`, `false_citation_pct`, `missed_no_referral_red` |
| `0/5,000` FP (CP upper `0.060%`), `106.8` ref/1k (stress) | `research_results_v2/exp4_v2_skew_aware.csv` | `sampling_mode=stress_near_transition, param=100, W=250` |
| SQLite append `13.50/16.56/20.33` (100), `13.67/19.48/24.36` (1k), `11.14/16.54/22.95` ms (5k); verify `348.28 ms`; DB `1,344 KB` | `research_results_v2/exp6_sqlite_chain_perf.csv` | `append_p50/p95/p99_ms`, `verify_total_ms`, `db_total_kb` |
| Concurrent `120.69 ops/s` (4 th, p95 `97.29 ms`), `108.18 ops/s` (8 th, p95 `283.05 ms`, p99 `612.12 ms`) | `research_results_v2/exp6_sqlite_concurrency.csv` | `throughput_ops_s`, `p95_ms`, `p99_ms` |
| Lookup `100.62 ms` → `0.35 ms` warm (`284.1×`; cold `91.72 ms`) | `research_results_v2/exp6_lookup_cache_benchmark.json` | `before_cache_measured_ms.mean_ms`, `after_cache_warm_ms.mean_ms`, `speedup_factor_mean` |
| In-memory dict `18.1–20.6 µs/entry` | `research_results/exp5_chain_perf.csv` | `append_per_entry_us` |
| SUMO 300 s / 900 s equal-clearance table & CIs | `research_results_v2/sumo_equal_clearance_{300s,900s}.csv`, `sumo_equal_clearance_comparison.json` | `summaries`, `paired_vs_fixed_time`, `old_vs_new_300s` |
| `149.8 ms/f` (`6.68 FPS`), `260.8 ms/f` (`3.84 FPS = 90/23.468`) | `research_results/cv_eval_metrics.json` | `latency_summary`, `detector.frames_processed=90`, `violation_total_s=23.468` |
| E2E `5,240.16 ms` (`4.03 ms` lookup, `50.51 ms` bundle, `20` fields) | `research_results_v2/e2e_camera_to_enforcement.json` | `total_pipeline_ms`, `timings_ms`, `evidence_bundle_check.field_count` |
