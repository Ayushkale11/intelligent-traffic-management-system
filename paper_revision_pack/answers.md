# ITMS Paper Revision Pack — Verified Answers

All statements below are strictly derived from files, configs, logs, and commands executed in `E:\EDI TY`. Every fact includes its `path/to/file:line` source or exact command/output. Unavailable items are explicitly marked `NOT FOUND` with where we searched.

---

## 1. Waiting-time definition (TraCI wrapper)

- **Source:** `sumo_paper_eval.py:48-113`
- **SUMO function:** `traci.vehicle.getWaitingTime(vid)` (`sumo_paper_eval.py:99`), with `--waiting-time-memory 1000` (`sumo_paper_eval.py:48`) and `--step-length 1.0` (`sumo_paper_eval.py:49`).
- **Per vehicle or per step:** Summed over **every active vehicle** (`vids = traci.vehicle.getIDList()`, `sumo_paper_eval.py:96`) at **every 1.0 s step** across `steps = 300` (`sumo_paper_eval.py:61,122`).
- **Unfinished trips included?** **Yes.** Any vehicle still inside the network at each simulation step is in `traci.vehicle.getIDList()`, and `veh_samples += len(vids)` (`sumo_paper_eval.py:97`) counts every vehicle-step sample regardless of whether the vehicle arrives before step 300.
- **Averaging formula:**
  ```python
  "avg_wait_per_veh_s": round(total_wait_s / max(1, veh_samples), 3)
  ```
  (`sumo_paper_eval.py:109`). This is the mean instantaneous `getWaitingTime` across all vehicle-second samples in a single episode (not trip-end mean total waiting time per completed vehicle).
- **Averaging across runs and seeds:** `sumo_paper_eval.py` outputs **raw per-seed rows only** (`research_results/sumo/sumo_emissions_multiseed.csv`, 5 seeds: `[11, 22, 33, 44, 55]`, `sumo_paper_eval.py:123`). Any cross-seed aggregation is not computed inside `sumo_paper_eval.py`.
- **Unit note (fuel bug):** `sumo_paper_eval.py:102,112` accumulates `traci.vehicle.getFuelConsumption(vid)` directly into `fuel_ml` (producing e.g. `10844898.73` for `fixed_time` seed 11 in `research_results/sumo/sumo_emissions_multiseed.csv:2`), whereas SUMO's TraCI HBEFA fuel emission model returns **mg/s** (consistent with `co2_g = total_co2_mg / 1000.0 = 33452.53` g on line 110).
- **Offline Python benchmark waiting-time definition (separate from SUMO):** In `Green Corridor/Vichaar2/backend/benchmark_policies.py:306-327`, `waits[ji][a]` tracks continuous red-wait duration (seconds since approach `a` was last green while `queues[ji][a] > 0.0`, reset to `0.0` on green), sampled once per junction-approach-second and divided by `sample_count` (`4 * 4 * steps`) to compute `avg_wait_s`.

---

## 2. Meaning of "±" in results

- **Source:** `Green Corridor/Vichaar2/backend/benchmark_policies.py:45-53`
- **Statistic:** **Sample standard deviation** (Bessel-corrected, divisor `len(clean) - 1`), **NOT standard error**.
- **Exact code:**
  ```python
  def _mean_std(values):
      clean = [float(v) for v in values if v is not None]
      if not clean:
          return None, None
      mean = sum(clean) / len(clean)
      if len(clean) < 2:
          return round(mean, 2), 0.0
      var = sum((x - mean) ** 2 for x in clean) / (len(clean) - 1)
      return round(mean, 2), round(var ** 0.5, 2)
  ```
- **Number of runs:** `n = 5` seeds `(11, 22, 33, 44, 55)` in `benchmark_policies.py:390` and `research_benchmarks.py:42,49,95`.
- **Exception note:** When `ambulance_trip_s` is `None` (did not finish within `steps=180`), `_mean_std` filters out `None` values (`if v is not None`), returning `(None, None)` if all 5 seeds failed to finish (observed in `research_results/SUMMARY.md:21,30` as `None ± None` for `density_fair` without GC under `rush_hour` and `incident_blockage`).

---

## 3. Controller parameters

- **Source:** `Green Corridor/Vichaar2/backend/app.py:40-41, 133-150, 597, 1874-1898`

| Parameter | Value | Source |
|---|---|---|
| Minimum green (`min_green_s`) | `6.0` s | `Green Corridor/Vichaar2/backend/app.py:134` |
| Maximum green (`max_green_s`) | `30.0` s | `Green Corridor/Vichaar2/backend/app.py:135` |
| Max red wait / fairness trigger (`max_wait_s`) | `45.0` s | `Green Corridor/Vichaar2/backend/app.py:136` |
| Yellow clearance (`yellow_s`) | `3.0` s | `Green Corridor/Vichaar2/backend/app.py:143` |
| All-red clearance (`all_red_s`) | `2.0` s | `Green Corridor/Vichaar2/backend/app.py:144` |
| Enable clearance interlock (`enable_clearance`) | `True` | `Green Corridor/Vichaar2/backend/app.py:145` |
| Post-corridor recovery duration (`recovery_duration_s`) | `12.0` s | `Green Corridor/Vichaar2/backend/app.py:146` |
| Spillback occupancy threshold (`spillback_threshold`) | `0.90` | `Green Corridor/Vichaar2/backend/app.py:147` |
| Local failsafe fixed green (`failsafe_fixed_green_s`) | `15.0` s | `Green Corridor/Vichaar2/backend/app.py:148` |
| Stale-camera timeout (`CAMERA_DEMAND_TTL_S`) | `120.0` s | `Green Corridor/Vichaar2/backend/app.py:40` |
| Live signal snapshot TTL (`SIGNAL_TTL_S`) | `5.0` s | `Green Corridor/Vichaar2/backend/app.py:41` |
| Green Corridor preemption ETA (`PREEMPT_ETA_S`) | `14.0` s | `Green Corridor/Vichaar2/backend/app.py:597` |

- **Ambulance priority tiebreak rule (`Green Corridor/Vichaar2/backend/app.py:1874-1898`):**
  1. Existing queue reservation is sticky: `waiting = [aid for aid in previous if aid in candidates]` — a speed update or newcomer **never steals** an existing reservation (`app.py:1876`).
  2. Simultaneous newly eligible arrivals (`eta_s <= PREEMPT_ETA_S`) are ordered by ascending `eta_s`:
     ```python
     ordered = sorted(candidates.values(), key=lambda c: c["eta_s"])
     waiting.extend(c["amb_id"] for c in ordered
                    if c["eta_s"] <= PREEMPT_ETA_S and c["amb_id"] not in previous)
     ```
     (`app.py:1877-1879`).
  3. Conflicts between queued ambulances on different axes (`NS` vs `EW`) are recorded in `corridor_conflicts` with `winner_ambulance`, `deferred_ambulance`, axes, and ETAs (`app.py:1886-1898`).

---

## 4. Clearance handling in the SUMO 1.29 experiment

- **Source:** `sumo_paper_eval.py:61-93` and `sumo_ppo/sumo_v3_multi_junction/v3.net.xml:298-321`
- **Is clearance handling identical across all three policies?** **NO.**
  - **`fixed_time`:** Runs the static `<tlLogic>` in `v3.net.xml:298-321` untouched: `42 s` green → `3 s` yellow → `42 s` green → `3 s` yellow (no all-red phase).
  - **`actuated` (`sumo_paper_eval.py:62-71`):** Steps sequentially through all phases including yellow via `(cur + 1) % len(logic.phases)` whenever `phase_timers[tid] >= 10 and (halting == 0 or phase_timers[tid] >= 35)`. Because `phase_timers[tid]` resets to `0` on entering yellow (`line 71`), yellow is held for **`10 s`** (until `phase_timers[tid] >= 10` triggers again), **not** `3 s`!
  - **`max_pressure` (`sumo_paper_eval.py:72-92`):** Explicitly **skips yellow phases** and jumps directly between green phases via `traci.trafficlight.setPhase(tid, best_phase)` with **zero clearance**:
    ```python
    for p_idx, phase in enumerate(logic.phases):
        if "y" in phase.state.lower() or "g" not in phase.state.lower():
            continue
        ...
    if best_phase != traci.trafficlight.getPhase(tid):
        traci.trafficlight.setPhase(tid, best_phase)
        phase_timers[tid] = 0
    ```
- **Implication for revision:** The SUMO 1.29 `max_pressure` wait time (`0.075–0.107 s` in `research_results/sumo/sumo_emissions_multiseed.csv:12-16`) benefits from **zero yellow/all-red clearance**, unlike `fixed_time` (`3 s` yellow) and `actuated` (`10 s` yellow hold).

---

## 5. PPO details (v2, v3, and mixed-demand model)

### PPO v2 (single-junction, `sumo_ppo/sumo_v2_random_traffic/`)
- **Library & training environment (from embedded zip metadata in `Green Corridor/Vichaar2/backend/models/ppo_v2.zip`):**
  - Stable-Baselines3 `2.9.0`, Python `3.10.20`, PyTorch `2.13.0+cu130`, Gymnasium `1.3.0`, NumPy `2.2.6`, Cloudpickle `3.1.2`, GPU Enabled `False`, OS `Linux-6.18.33.2-microsoft-standard-WSL2-x86_64`.
- **Observation vector (`traffic_env_v2.py:124-137`):** `Box(low=0.0, high=1.0, shape=(10,), dtype=np.float32)`: indices `0–3` vehicle counts, `4–7` waiting counts, `8` green direction, `9` green duration (all normalized to `[0, 1]`).
- **Action space (`traffic_env_v2.py:117`):** `Discrete(2)` (`0 = NS`, `1 = EW`).
- **Signal timing constraints (`traffic_env_v2.py:183,185,869-875,898-904`):** `min_green_time = 10.0`, `max_green_time = 60.0`, yellow phase duration `3.0` s.
- **Reward function (`traffic_env_v2.py:1160-1191`):**
  ```python
  waiting_change = self.previous_waiting - total_waiting
  reward = waiting_change / 5.0 - total_waiting / 20.0 - (0.5 if switched else 0.0)
  reward = float(np.clip(reward, -10.0, 10.0))
  ```
- **Hyperparameters (`scripts/train_ppo_v2.py:32,168-189,232`):** `TOTAL_TIMESTEPS = 120_000`, `learning_rate=3e-4`, `n_steps=2048`, `batch_size=64`, `n_epochs=10`, `gamma=0.99`, `gae_lambda=0.95`, `clip_range=0.2`, `ent_coef=0.01`, `vf_coef=0.5`, `max_grad_norm=0.5`, `policy_kwargs=dict(net_arch=dict(pi=[128,128], vf=[128,128]))`.
- **Training demand (`routes/generate_routes_v2.py:29-67`):** `SIMULATION_END = 600` s with scenarios `low` (220 veh), `medium` (360 veh), `high` (500 veh), `ns_heavy` (400 veh), `ew_heavy` (400 veh), `random` (450 veh).

### PPO v3 (4-junction 2×2 grid, `sumo_ppo/sumo_v3_multi_junction/`)
- **Library & training environment (from embedded zip metadata in `Green Corridor/Vichaar2/backend/models/ppo_v3.zip`):**
  - Stable-Baselines3 `2.9.0`, Python `3.10.20`, PyTorch `2.13.0+cu130`, Gymnasium `1.3.0`, NumPy `2.2.6`, Cloudpickle `3.1.2`, GPU Enabled `False`, OS `Linux-6.18.33.2-microsoft-standard-WSL2-x86_64`.
- **Observation vector (`traffic_env_v3.py:90-103`):** `Box(low=0.0, high=np.inf, shape=(32,), dtype=np.float32)`: 4 junctions × (4 queue values + 4 vehicle values).
- **Action space (`traffic_env_v3.py:107-109`):** `MultiDiscrete([2, 2, 2, 2])` (one binary phase decision per junction `J1..J4`).
- **Reward function (`traffic_env_v3.py:599-602`):**
  ```python
  reward = -float(waiting) - 0.01 * switches
  ```
- **Hyperparameters (`scripts/train_ppo_v3.py:74,181-199,221`):** `TOTAL_TIMESTEPS = 200_000`, `learning_rate=3e-4`, `n_steps=2048`, `batch_size=64`, `n_epochs=10`, `gamma=0.99`, `gae_lambda=0.95`, `clip_range=0.2`, `ent_coef=0.01`, `vf_coef=0.5`, `max_grad_norm=0.5`, default SB3 `MlpPolicy` (no `net_arch` override).
- **Training demand (`v3.sumocfg`, `v3.rou.xml`):** 4-junction grid (`J1, J2, J3, J4`), `randomTrips.py`, `end=600.0`, `period=2.0`.

### Legacy / Mixed-demand PPO model (`ppo_model.zip` / `ppo_final_hybrid/`)
- **Training script:** **`NOT FOUND`** (searched all `.py` files across `E:\EDI TY` for `mixed`, `ppo_final_hybrid`, and `ppo_model`; only model weights exist).
- **Embedded zip metadata (`Green Corridor/Vichaar2/backend/ppo_model.zip`):** Stable-Baselines3 `2.3.2`, Python `3.12.12`, PyTorch `2.10.0+cu128`, GPU Enabled `True`, NumPy `2.0.2`, Cloudpickle `3.1.2`, Gymnasium `0.29.1`, OpenAI Gym `0.25.2`, OS `Linux-6.6.113+-x86_64`.

---

## 6. Clock-skew experiment

- **Source:** `research_benchmarks.py:135-227` (`exp4_clock_skew_enforcement`)
- **Signal cycle model (`research_benchmarks.py:143-155`):** 10 full 35 s cycles starting at `base_ms = 1_700_000_000_000`: `GREEN 15 s → YELLOW 3 s → ALL_RED 2 s → RED 15 s` (total span `350,000 ms`).
- **Event generation (`research_benchmarks.py:165,176-184`):** `samples = 2000`, `seed = 42` (per-skew seed `seed + skew_ms`). **45%** of events are sampled within `±1500 ms` of transition boundaries `[15000, 18000, 20000]`; **55%** are uniform over `[500, total_span - 500]`.
- **Offset sampling (`research_benchmarks.py:194`):** Discrete uniform `rng.randint(-skew_ms, skew_ms)` clamped to `[base_ms, base_ms + total_span - 1]`, for `skew_ms in (0, 100, 250, 500, 1000)`.
- **Uncertainty-window rule (`research_benchmarks.py:196`):** Passes the **exact tested bound** `skew_ms=skew_ms` to `lookup_signal_at_time(...)` (oracle match between true max offset and configured uncertainty window — not independently calibrated from field jitter).
- **Latency model for "live polling" and "yellow-aware polling":** **NONE.** Both policies call `lookup_signal_at_time("J0", observed_ts, approach="N", skew_ms=0, audit_store=audit_store)` (`research_benchmarks.py:195`). The only difference is citation mapping (`research_benchmarks.py:199-201`):
  - `naive_cite`: cites `YELLOW`, `ALL_RED`, or `RED`.
  - `yellow_cite`: cites `ALL_RED` or `RED` only.
  - `skew_cite`: abstains when `res_skew["ambiguous_transition"]` is `True`, otherwise cites `ALL_RED` or `RED`.
- **Exact denominators (`research_benchmarks.py:217-220`):**
  - `naive_false_citation_pct`: `100.0 * naive_fp / max(1, non_red_total)` (denominator = true `GREEN` or `YELLOW` samples).
  - `yellow_aware_false_citation_pct`: `100.0 * yellow_fp / max(1, non_red_total)`.
  - `skew_aware_false_citation_pct`: `100.0 * skew_aware_fp / max(1, non_red_total)`.
  - `skew_aware_abstained_pct`: `100.0 * skew_aware_abstained / samples` (denominator = all `2000` samples).

---

## 7. Evidence bundle

- **Source:** `TrafficVoilationMonitoring-main/backend/evidence_store.js:87-168`
- **Canonical serialization (`evidence_store.js:87-96`):** Recursive `canonicalStringify(value)` sorting object keys lexicographically (`Object.keys(value).sort()`) with no whitespace.
- **Hashing & MAC (`evidence_store.js:145-146`):**
  - `bundleHash = sha256Hex(Buffer.from(canonicalStringify(payload), 'utf8'))` (SHA-256 hex digest).
  - `bundleSig = crypto.createHmac('sha256', EVIDENCE_SIGN_SECRET).update(bundleHash).digest('hex')` (HMAC-SHA256 over the hex string `bundleHash` using a persistent 64-hex `EVIDENCE_SIGN_SECRET`, validated at startup on `evidence_store.js:10-16`).
  - Comparison uses `crypto.timingSafeEqual` via `timingSafeHexEqual` (`evidence_store.js:98-104`).
- **Exact hashed fields inside `payload` (`evidence_store.js:123-144`, `version: 2`):**
  `version`, `violation_id`, `numberplate`, `violation_type`, `junction_id`, `approach`, `capture_ts_ms`, `frame_offset_ms`, `clock_skew_ms`, `signal_state`, `signal_verification_status`, `detection_confidence`, `ocr_confidence`, `signal_confidence`, `plate_hash`, `frame_hash`, `signal_entry_hash`, `signal_seq`, `signal_phase_color`, `signal_sig`.
  - Stored **outside** the hashed payload (returned separately by `buildEvidenceBundle`): `bundleHash`, `bundleSig` (`evidence_store.js:147`).

---

## 8. Audit log

- **Sources:** `Green Corridor/Vichaar2/backend/app.py:170-285, 316-548` and `Green Corridor/Vichaar2/backend/signal_audit_store.py:21-351`
- **Canonical record fields hashed in `entry_hash` (`app.py:268-279`):**
  `junction_id`, `seq`, `ts_ms`, `phase_color`, `green_approaches` (sorted list), `yellow_approaches` (sorted list), `mode`, `mmu_ok`, `prev_hash`.
  - Serialized with `json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")` (`app.py:221-222`).
  - `entry_hash = hashlib.sha256(_canonical_audit_bytes(payload)).hexdigest()` (`app.py:279`).
  - `sig = hmac.new(SIGNAL_AUDIT_SECRET, str(entry_hash).encode("utf-8"), hashlib.sha256).hexdigest()` (`app.py:225-226`).
- **HMAC key handling (`app.py:170-185`):**
  - Reads `SIGNAL_AUDIT_SECRET` env var; if provided, strictly validates 64 hex chars (`_HEX64_RE`).
  - If missing and `FLASK_ENV == "production"`, raises `RuntimeError` (fails closed).
  - In dev only, logs warning to `stderr` and falls back to `DISPATCH_SECRET`.
- **SQLite schema (`signal_audit_store.py:55-92`):**
  - PRAGMAs: `journal_mode=WAL`, `synchronous=FULL`, `foreign_keys=ON` (`signal_audit_store.py:35-37`).
  - `signal_audit_meta(junction_id PRIMARY KEY, anchor_hash, anchor_seq, next_seq, last_state_sig)` (`lines 57-63`).
  - `signal_audit_entries(junction_id, seq, ts_ms, phase_color, green_approaches, yellow_approaches, mode, mmu_ok, prev_hash, entry_hash, sig, PRIMARY KEY (junction_id, seq))` (`lines 68-81`).
  - Append-only trigger: `trg_signal_audit_no_update BEFORE UPDATE ON signal_audit_entries BEGIN SELECT RAISE(ABORT, 'signal_audit_entries is append-only'); END;` (`lines 86-90`). Note: **no `BEFORE DELETE` trigger** (deletion is needed for rotation in `signal_audit_store.py:310-313`).
- **Behavior on detected corruption (`signal_audit_store.py:48-52, 95-97, 126-129, 232-233`; `app.py:382-391, 462-490`):** Sets `self.corrupt = True`, preserves raw DB bytes on disk (never resets/regenerates), raises `RuntimeError` on append, and causes `verify_signal_chain` to return `chain_valid: False` with `reason: "storage_corrupted: ..."`, and `lookup_signal_at_time` to return `signal_state: "UNKNOWN"`, `verification_status: "INVALID"`, `proof: None`.
- **Is tail truncation or deletion detectable?**
  - **Interior / head deletion:** **YES** — `verify_signal_chain` checks `seq != expected_seq` (starting from `anchor_seq`) and `prev_hash != expected_prev` (`app.py:394-415`).
  - **Tail truncation (dropping the latest `k` rows without modifying `signal_audit_meta.next_seq`):** **NO.** `verify_signal_chain` (`app.py:379-452`) **never compares `expected_seq` against `chain["next_seq"]`**, so deleting the tail entry(ies) from SQLite while leaving `signal_audit_meta` intact still returns `chain_valid: True`.

---

## 9. Authentication of emergency requests

- **Source:** `Green Corridor/Vichaar2/backend/app.py:44-90, 1874-1898` and `test_traffic_integration.py:316-345`
- **What exists in code:**
  - Driver login (`/auth/driver-login`): `DRIVER_ID` (default `"driver1"`), `DRIVER_PASSWORD` verified with PBKDF2-SHA256 (`100000` iterations, random 16-byte salt, `hmac.compare_digest`). Dev fallback `"1234"` with stderr warning; required in `FLASK_ENV=production` (`app.py:44-63`).
  - Signed dispatch tokens (`issue_dispatch_token` / `verify_dispatch_token`, `app.py:66-90`): `driver_id|role|exp|jti|hmac_sha256`, TTL `DISPATCH_TOKEN_TTL_S = 3600`, cookie `gc_dispatch_session` or `Authorization: Bearer ...`, revocation set `REVOKED_DISPATCH_TOKENS`.
  - Enforcement flag `DISPATCH_AUTH_REQUIRED`: `True` when `FLASK_ENV == "production"` or `DISPATCH_AUTH_REQUIRED` in `("1", "true", "yes")` (`app.py:57`). **Default in dev is `False`.**
- **Test coverage:** **YES** — `test_traffic_integration.py:316-345` (`test_driver_auth_and_dispatch_tokens`) covers wrong password (401), login (200), `/auth/driver-me` with Bearer token, malformed token rejection (401), unsigned emergency preemption rejected (401) when `DISPATCH_AUTH_REQUIRED=True`, accepted with valid cookie or Bearer token, and logout revocation (401).

---

## 10. FPS calculation (`149.8 ms` and `260.8 ms`)

- **Sources:** `research_results/cv_eval_metrics.json:25-30` and `generate_paper_plots.py:244-252`
- **Exact measured values (`cv_eval_metrics.json:19,25-30`):**
  - Demand estimation: `frames_analyzed = 10`, `demand_total_s = 1.498`, `demand_ms_per_frame = 149.77`, `demand_fps = 6.68`.
  - Violation + ANPR pipeline: `frames_processed = 90`, `violation_total_s = 23.468`.
- **Why `1000 / 260.8 = 3.83` while the figure prints `3.84` (`generate_paper_plots.py:247-252`):**
  - `v_ms = (23.468 * 1000.0) / 90 = 260.7555... ms/f` → rounded to 1 decimal: **`260.8 ms/f`**.
  - `v_fps = 90 / 23.468 = 3.835009... FPS` → rounded to 2 decimals: **`3.84 FPS`**.
  - Dividing after rounding `260.8` gives `1000 / 260.8 = 3.834355...` → **`3.83 FPS`**. The `0.01 FPS` difference is purely from rounding `260.7556` up to `260.8` before taking the reciprocal.
  - Similarly for demand: `10 / 1.498 = 6.67556... → 6.68 FPS`, `1498 / 10 = 149.8 ms/f` (`cv_eval_metrics.json` recorded `149.77` from unrounded wall-clock timer).

---

## 11. Vision settings (YOLOv8, YOLO11s, ByteTrack, ROI)

- **Demand estimation (`VD/camera_demand.py:22-27, 61, 121-157`):**
  - Model weights: `TrafficVoilationMonitoring-main/yolov8n.pt` (6.246 MB).
  - Classes: `{2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}` (`camera_demand.py:18`).
  - `conf = 0.30` (`camera_demand.py:61`), `tracker = "bytetrack.yaml"` (`camera_demand.py:124`), `persist = True`, `frame_stride = 3`, `max_frames = 90`.
  - No explicit `iou=` or `imgsz=` override (uses Ultralytics defaults).
  - Normalized ROI polygons (`camera_demand.py:22-27`):
    - `N`: `[(0.34, 0.04), (0.66, 0.04), (0.62, 0.44), (0.38, 0.44)]`
    - `S`: `[(0.34, 0.56), (0.66, 0.56), (0.72, 0.96), (0.28, 0.96)]`
    - `W`: `[(0.02, 0.34), (0.38, 0.38), (0.38, 0.64), (0.02, 0.68)]`
    - `E`: `[(0.62, 0.38), (0.98, 0.34), (0.98, 0.68), (0.62, 0.64)]`
  - ROI counting logic (`camera_demand.py:143-157`): Bottom-center of bounding box `(int((x1+x2)/2), int(y2))` tested via `cv2.pointPolygonTest(..., False) >= 0`; increments `occupancy[a]`, records unique `track_id` in `counted_ids[a]`, computes continuous stationary wait using `0.01 * height` displacement threshold. Explicitly tagged `"demand_calibrated": False`, `"queue_unit": "vehicles_in_uncalibrated_roi"` (`lines 174-175`).
- **Violation & ANPR pipeline (`TrafficVoilationMonitoring-main/detector.py:199,223,255,270,478,596-597`):**
  - `custom`, `vehicle`, `helmet` models: `conf = 0.35` (`lines 199, 223, 255`).
  - `plate` model: `conf = 0.40` (`line 270`).
  - ByteTrack tracking: `tracker="bytetrack.yaml"`, `persist=True`, `conf=0.35` (`lines 596-597`).
  - `stop_line_ratio = 0.85` (`line 478`; also configurable in `forvideo.py:201`).
  - No explicit `iou=` or `imgsz=` overrides in `detector.py`, `forvideo.py`, or `forimage.py`.
- **YOLO11s settings:** **`NOT FOUND`** (searched all `.py` files and `VD/CV_basics (1).ipynb` in `E:\EDI TY` for `yolo11`, `data.yaml`, `imgsz`, `13 image`; zero matches).

---

## 12. Plate dataset (13-image validation set)

- **Status:** **`NOT FOUND`**
- **Where we looked:** Full recursive search across `E:\EDI TY` (excluding `node_modules`, `venv`, `.git`) for `data.yaml`, `labels/`, YOLO11s training scripts, `*.txt` annotation files, and image folders, plus grep inside `VD/CV_basics (1).ipynb` (which only references Roboflow hosted `rfdetr-large`).
- **What IS present:**
  - Trained plate weights exist at `TrafficVoilationMonitoring-main/models/license_plate.pt` (5.959 MB) and `TrafficVoilationMonitoring-main/weights/license_plate.pt` (5.959 MB).
  - 6 pilot count frames exist at `research_results/pilot_frames/f_{0,100,200,300,450,580}.jpg` with `research_results/cv_pilot_audit.json`.
  - Blank ground-truth template exists at `research_results/cv_anpr_ground_truth_template.csv`.

---

## 13. Environment

Exact command outputs captured on `2026-12-20`:
- **OS:** `Microsoft Windows NT 10.0.26300.0` (`[System.Environment]::OSVersion.VersionString`)
- **Python (system):** `Python 3.11.7` (`python --version`)
- **Python (Green Corridor venv):** `Python 3.11.7` (25 packages; see `requirements_gc_venv_frozen.txt`)
- **SUMO:** `Eclipse SUMO sumo 1.29.0` (`Windows-10.0.26100 AMD64 MSVC 19.52.37029.0 Release`, `sumo --version`)
- **Node.js:** `v22.19.0` (`node --version`)
- **Frozen package lists:** Saved to `requirements_frozen.txt` (246 packages, system Python) and `requirements_gc_venv_frozen.txt` (25 packages, Green Corridor venv).
