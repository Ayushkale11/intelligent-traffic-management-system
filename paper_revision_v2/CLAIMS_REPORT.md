# Claims Report — Paper Revision v2

Tracks old claims in `paper/main.tex` against verified `research_results_v2/` data.

## Phase 1b — Ambulance Travel-Time Reduction Claim

- **Old claim:** `"Max-Pressure + GC reduced ambulance time 52.5%"` (comparing `Max-Pressure + GC` to `Fixed-Time` without preemption).
- **Verdict:** **Weakened / Reattributed (conflates base policy with preemption).**
- **Evidence (`research_results_v2/exp1_horizon400_summary.csv`, `exp1_horizon400_paired_ci.csv`, `n = 30` seeds `11..40`, `steps = 400`, `30/30` completed in every cell; `1000 m / 14 m/s = 71.43 s` free-flow floor):**
  - **`rush_hour` (`steps = 400`):**
    - `fixed_time`: `151.82 ± 0.78 s → 72.51 ± 0.91 s` (**−52.24%**, Δ = −79.31 s, 95% CI `[−79.64, −78.98]`), Δ avg wait **+0.45 s** `[0.40, 0.51]`, Δ p95 wait **+1.00 s** `[1.00, 1.00]`, Δ Jain **−0.0073** `[−0.0082, −0.0065]`.
    - `actuated`: `116.41 ± 11.24 s → 71.55 ± 0.35 s` (**−38.54%**, Δ = −44.86 s, 95% CI `[−49.03, −40.69]`), Δ avg wait **+0.76 s** `[0.70, 0.81]`, Δ p95 wait **+2.57 s** `[2.29, 2.84]`, Δ Jain **−0.0043** `[−0.0054, −0.0032]`.
    - `max_pressure`: `99.34 ± 17.53 s → 71.68 ± 0.50 s` (**−27.84%**, Δ = −27.66 s, 95% CI `[−34.13, −21.19]`), Δ avg wait **+0.70 s** `[0.66, 0.74]`, Δ p95 wait **+1.93 s** `[1.68, 2.19]`, Δ Jain **−0.0109** `[−0.0131, −0.0087]`.
  - **`incident_blockage` (`steps = 400`):**
    - `fixed_time`: `151.28 ± 0.32 s → 71.79 ± 0.42 s` (**−52.55%**, Δ = −79.49 s, 95% CI `[−79.67, −79.32]`), Δ avg wait **+0.41 s** `[0.35, 0.47]`.
    - `actuated`: `115.65 ± 16.10 s → 71.43 ± 0.10 s` (**−38.24%**, Δ = −44.23 s, 95% CI `[−50.24, −38.21]`), Δ avg wait **+0.63 s** `[0.57, 0.69]`.
    - `max_pressure`: `93.36 ± 15.52 s → 71.42 ± 0.08 s` (**−23.50%**, Δ = −21.94 s, 95% CI `[−27.72, −16.16]`), Δ avg wait **+0.73 s** `[0.68, 0.78]`.
  - **180-step horizon (`n = 30`, `exp1_preemption_30seeds_paired_ci.csv`, cost to other traffic is larger over the shorter window dominated by preemption):**
    - `rush_hour` `max_pressure`: Δ avg wait **+1.58 s** `[1.51, 1.65]`, Δ p95 **+7.73 s** `[7.15, 8.31]`, Δ Jain **−0.0415** `[−0.0474, −0.0355]`.
    - `multi_ambulance` `max_pressure`: Δ avg wait **+2.93 s**, Δ p95 **+13.40 s** `[12.56, 14.24]`, Δ Jain **−0.0766** `[−0.0842, −0.0691]`.
- **New wording:** *Green Corridor preemption accounts for virtually the entire ambulance travel-time reduction regardless of base policy: over a 400-step uncensored horizon (30/30 trips completed per arm), adding preemption brings Fixed-Time, Actuated, and Max-Pressure alike to the ~71.4 s free-flow floor (71.42–72.51 s), cutting trip time by 52.2–52.6% relative to Fixed-Time without preemption, 38.2–38.5% relative to Actuated, and 23.5–27.8% relative to Max-Pressure. Preemption incurs a statistically significant cost to non-emergency traffic (+0.41 to +0.76 s mean wait and +0.60 to +2.57 s p95 wait over 400 s; +1.58 s mean wait and +7.73 s p95 wait over 180 s under rush hour).*

## Phase 1b — Safety-Stack Ablation Claims (`incident_blockage`, `n = 30` seeds `11..40`)

- **Clearance interlock:** **Strongly supported.** Removing it causes **91.00 ± 4.62 unsafe direct switches/episode** (2,730 total; 95% CI `[89.28, 92.72]`, significant) while artificially lowering mean wait by **−11.50 s** (`[−11.83, −11.18]`, significant) and ambulance trip time by **−3.69 s** (`[−4.48, −2.89]`, significant).
- **Post-corridor recovery:** **Weakly supported (wait only).** Removing it increases mean wait by **+0.125 s** (`[0.030, 0.219]`, significant at `n = 30`), with no significant change in p95 wait (`+0.33 s` `[−0.05, 0.72]`), overflow ticks (`+0.03` `[−0.03, 0.10]`), or ambulance trip (`0.0 s`).
- **Spillback gating:** **Not supported on overflow ticks at `n = 30`.** Removing it changes overflow ticks by **−0.03** (`[−0.67, 0.61]`, NOT significant; `159` vs `158` total ticks) while significantly lowering mean wait (`−0.30 s` `[−0.44, −0.16]`) and p95 wait (`−1.43 s` `[−2.12, −0.74]`).
  - *Stressed blocked-downstream check (`exp2_spillback_stress_30seeds.csv`, `J1 S` discharge `0.05×`, arrival `1.8×`, `init=16`, `t=40..110`):* gating fired `633` times (vs `134` standard); removing gating **significantly increased overflow ticks** by **`+2.37 ticks/ep`** (`95% CI [1.19, 3.54]`, `501` vs `430` total).

## Phase 3c — Emergency Dispatch Replay Protection

- **Old behavior (before Phase 3c):** Stateless HMAC bearer token (`DISPATCH_TOKEN_TTL_S = 3600` s) with no per-request nonce or timestamp window. Replaying a captured request within TTL was accepted (`200`). `CORRIDOR_QUEUES` deduplicated identical `amb_id` entries (sticky reservation prevents duplicate queue entries), **but** a replayed or spoofed request carrying an altered `speed_mps`, `eta_s`, or `route_coordinates` could still update live override state.
- **New behavior (after Phase 3c, `app.py`):**
  - Default `DISPATCH_TOKEN_TTL_S` shortened from `3600` s to **`900` s** (15 min).
  - Bounded replay cache (`REPLAY_CACHE_MAX = 10000`, `REPLAY_WINDOW_S = 60` s): requests providing `request_nonce` (JSON) or `X-Request-Nonce` header (and optional `request_ts`) are **accepted once (`200`)** and **rejected on replay or stale timestamp (`409 Conflict`)**.
  - **Remaining limit (documented honestly):** Legacy callers omitting `request_nonce` are still accepted in dev mode (`REQUIRE_DISPATCH_NONCE=False`) for backward compatibility with existing integration tests (`test_driver_auth_and_dispatch_tokens`, `test_replayed_emergency_request_within_token_ttl_observed_behavior`). In production (`FLASK_ENV=production` or `REQUIRE_DISPATCH_NONCE=1`), missing `request_nonce` or `request_ts` is rejected with `400`.
  - *Replay cache properties:* `REPLAY_CACHE_MAX = 10,000` entries, `REPLAY_WINDOW_S = 60 s`; expired entries are pruned before each check and overflow evicts the oldest inserted key (FIFO). **In-memory only:** cache state is lost on process restart (mitigated by the 60 s timestamp window).
  - *Future work:* Per-session body HMAC (key issued at login, signing canonical request bodies) was evaluated and deferred because it requires coordinated client/backend signing changes across `login.html`, `dashboard.html`, and external scripts.
- **Verified tests (`TestAuditSecurityPhase3` and `TestPhase3dCacheAndReplay` in `test_traffic_integration.py`):** `test_replayed_dispatch_token_after_logout_rejected`, `test_replayed_emergency_request_within_token_ttl_observed_behavior`, `test_replay_impact_and_nonce_mitigation`, `test_cache_invalidates_on_tail_delete`, `test_cache_invalidates_on_row_edit_meta_edit_and_rollback`, `test_cache_updates_on_legitimate_append`, `test_strict_replay_nonce_and_ts_enforcement`, `test_preserved_timestamp_tamper_detected`.

## Phase 4 — SUMO 1.29 Equal-Clearance Claims

- **Old claim:** `"In SUMO 1.29, Max-Pressure delivers +20.2% throughput and -8.9% CO2 over fixed-time control"` (with zero-clearance Max-Pressure vs 3 s yellow Fixed-Time and 10 s yellow Actuated; fuel erroneously labeled `fuel_ml`).
- **Verdict:** **Substantially supported (with corrected equal-clearance figures and fixed `fuel_g` units).**
- **Evidence (`sumo_equal_clearance_{300s,900s}.csv`, `sumo_equal_clearance_comparison.json`, 3 s yellow + 2 s all-red + 10 s min green for all policies, `n = 5`):**
  - Wait time for Max-Pressure rose from `0.088 s` (zero clearance) to **`0.398 s`** (`300 s`) / **`0.490 s`** (`900 s`), confirming zero clearance accounted for `~0.31 s` of the old figure.
  - Yet under strict equal clearance, Max-Pressure strongly outperforms Fixed-Time on **every paired 95% t-CI**:
    - `300 s`: `−1.64 s` wait (`[−1.78, −1.50]`), `−11.93 s` time loss (`[−13.65, −10.21]`), `−1,889 g` CO₂ (`−5.7%`), `+11.6` arrived veh (`+14.5%`).
    - `900 s` (`297/297` arrived): `−1.57 s` wait (`[−1.68, −1.46]`), `−15.19 s` time loss (`[−16.82, −13.56]`), `−7,579 g` CO₂ (`−8.3%`), `−2.88 g` NOₓ (`−8.9%`).
- **Recommendation:** **KEEP** the equal-clearance SUMO 1.29 table in Sec. V.E (replacing the old unequal-clearance table).

## Phase 2 / 3 / 5 — Clock-Skew, Audit, and Vision Claims

- **Old `"37–40% false citations (naive)"` & `"0.00% skew-aware"`:** **Rewritten.** Replaced vague baseline labels with exact rules (`cite_on_yellow`: `17.49–20.49%`, `cite_on_red_only`: `0.43–3.17%` over assumed `L=0..600 ms`); report exact Clopper–Pearson bound (`0/5,173`, `≤ 0.058%`), `93.87%` true-violation auto-citations, `59.2` referrals/1,000, and **honest failures when `W < offset`**.
- **Old `"non-repudiable"`:** **Weakened to `"cryptographically verifiable"`.** HMAC uses a shared secret and does not provide third-party non-repudiation.
- **Old `"14.4–20.6 µs per transition"` audit claim:** **Replaced** with real persistent SQLite (`WAL + synchronous=FULL`, NVMe SSD): `11.14–13.67 ms` p50 append latency, `120.69 ops/s` peak at 4 threads, `348.28 ms` full verify at 5,000 entries, `0.35 ms` warm cached lookup vs `100.62 ms` uncached approval lookup.
- **Old `"YOLO11s 94.14% precision / 80.57% mAP@50"`:** **Excluded from abstract/results** (dataset and settings NOT FOUND in workspace or git history; wrapped in `% AUTHOR-DECISION`).


