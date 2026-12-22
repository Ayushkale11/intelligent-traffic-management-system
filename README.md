# Intelligent Traffic Management System (ITMS)

A research prototype uniting **camera-derived demand estimation**, **safety-interlocked multi-policy signal control**, **multi-ambulance Green Corridor preemption**, and **cryptographically verifiable red-light and helmet enforcement**.

> **Note:** This is a simulation and research prototype—not an officially authorized government enforcement system and not deployed on live city infrastructure.

---

## Repository Structure

```text
.
├── Green Corridor/Vichaar2/       # Signal controller (Flask), SQLite audit store, PPO models & map UI
├── TrafficVoilationMonitoring-main/
│   ├── backend/                   # Express/MongoDB enforcement API & HMAC-SHA256 evidence store
│   ├── dashboard/                 # React admin review dashboard (Vite)
│   ├── frontend/                  # Violation upload UI (Vite)
│   └── detector.py, forvideo.py   # Vehicle, helmet, plate detection & capture-time lookup
├── VD/                            # Camera-to-signal demand extractor (YOLOv8n + ByteTrack)
├── sumo_ppo/                      # SUMO v1/v2/v3 networks, TraCI environments & PPO training scripts
├── research_results/              # Original baseline experiment outputs & CV profile
├── research_results_v2/           # Verified revision-v2 outputs (CSVs, JSONs, PDF/PNG figures, test logs)
├── paper/                         # IEEEtran LaTeX manuscript (main.tex, references.bib, build_pdf_v2.py, main.pdf)
├── paper_revision_v2/             # Revision deliverables (CHANGELOG, CLAIMS_REPORT, NUMBER_TRACE, TODO, main.pdf)
├── research_benchmarks.py         # Clock-skew (exp4_v2), tamper & SQLite WAL latency (exp6) benchmarks
├── sumo_paper_eval.py             # SUMO 1.29 equal-clearance (3s yellow + 2s all-red) evaluator
├── run_phase1_v2.py               # Multi-seed corridor, preemption-cost, ablation & dropout TTL runs
├── run_phase1b_v2.py              # 30-seed ablation/preemption CIs & 400-step uncensored horizon
├── run_phase2_v2.py               # exp4_v2 runner (Gaussian/uniform offsets, Wilson/Clopper-Pearson CIs)
├── run_phase3_v2.py               # exp6 SQLite WAL + synchronous=FULL latency runner
├── e2e_camera_to_enforcement.py   # End-to-end camera -> controller -> lookup -> evidence-bundle test
├── generate_paper_plots_v2.py     # IEEE vector PDF figure generator (from research_results_v2/)
├── test_traffic_integration.py    # 42 Python integration, safety, audit & replay tests
└── test_dashboard.cjs             # Headless corridor dashboard smoke test
```

---

## Key Capabilities

- **Multi-policy signal control:** `fixed_time`, `actuated`, `max_pressure`, `density_fair`, `ppo` (v2), and `ppo_v3` behind a hard-locked `YELLOW (3 s) → ALL-RED (2 s)` clearance interlock and MMU conflict check.
- **Multi-ambulance Green Corridor:** Sticky-reservation priority (tiebroken by ascending ETA within `14.0 s`), cross-street conflict logging, `12.0 s` post-corridor recovery, spillback gating (`0.90` occupancy), and `FAILSAFE_LOCAL` fallback.
- **Tamper-evident signal audit log:** Persistent append-only SQLite (`WAL`, `synchronous=FULL`, `BEFORE UPDATE` trigger), HMAC-SHA256 entry and metadata signatures, tail-truncation detection, optional external checkpoint (`SIGNAL_AUDIT_CHECKPOINT_PATH`) for rollback detection, and uncached verification (`use_cache=False`) on approval/evidence routes.
- **Cryptographically verifiable evidence bundles:** Canonical JSON + SHA-256 + HMAC-SHA256 over 20 fields (`evidence_store.js`) with timing-safe comparison and persistent 64-hex signing secrets.
- **Dispatch auth & replay protection:** PBKDF2-SHA256 driver login, revocable HMAC tokens (`900 s` default TTL), and bounded FIFO nonce/timestamp replay protection (`60 s` window, mandatory in production).

---

## Quick Start

### 1. Environment Variables
Copy `.env.example` and configure persistent secrets before running in production (never commit `.env` files):

```powershell
# Generate 64-hex secrets (Node.js)
node -e "console.log(require('crypto').randomBytes(32).toString('hex'))"
```

Required in production:
- `EVIDENCE_SIGN_SECRET` (64 hex chars) — Node enforcement backend
- `SIGNAL_AUDIT_SECRET` (64 hex chars) — Green Corridor Flask backend
- `DRIVER_PASSWORD` — driver login (`/auth/driver-login`)
- `DISPATCH_AUTH_REQUIRED=1` and `REQUIRE_DISPATCH_NONCE=1` (enabled automatically when `FLASK_ENV=production`)
- Optional: `SIGNAL_AUDIT_CHECKPOINT_PATH` (stored outside the SQLite host to detect full DB rollback)

### 2. Run Services (Windows PowerShell)
Install Python dependencies (Python 3.11) and run `npm install` in each Node project (`backend/`, `frontend/`, `dashboard/`). Start MongoDB locally, then launch each service in its own terminal from the repo root:

```powershell
python "Green Corridor/Vichaar2/backend/app.py"
python -m http.server 5500 --bind 127.0.0.1 --directory "Green Corridor/Vichaar2/frontend"
python TrafficVoilationMonitoring-main/forvideo.py
node TrafficVoilationMonitoring-main/backend/index.js
npm --prefix TrafficVoilationMonitoring-main/frontend run dev
npm --prefix TrafficVoilationMonitoring-main/dashboard run dev
```

For PPO inference (`ppo_v2`, `ppo_v3`), run the corridor backend with an interpreter that has `stable-baselines3` installed (e.g., `Green Corridor\Vichaar2\backend\venv\Scripts\python.exe`).

---

## Testing

All four test suites pass cleanly:

```powershell
# Python integration, safety interlock, audit-chain & replay tests (42 tests)
python -m unittest -v test_traffic_integration

# Node evidence-bundle signing & tamper tests (6 tests)
node --test "TrafficVoilationMonitoring-main/backend/test/evidence_store.test.js"

# Node HTTP auth, session & evidence security check (requires local MongoDB)
node "TrafficVoilationMonitoring-main/backend/security.test.cjs"

# React admin dashboard tests (8 Vitest tests)
npm --prefix "TrafficVoilationMonitoring-main/dashboard" test -- --run
```

End-to-end camera-to-evidence-bundle check:

```powershell
python e2e_camera_to_enforcement.py
```

---

## Reproducing Paper Results & Figures

```powershell
# Multi-seed corridor benchmark, preemption cost, ablation & dropout TTL sweep (use GC venv for real PPO weights)
& ".\Green Corridor\Vichaar2\backend\venv\Scripts\python.exe" run_phase1_v2.py
& ".\Green Corridor\Vichaar2\backend\venv\Scripts\python.exe" run_phase1b_v2.py

# Clock-skew & latency enforcement benchmark (exp4_v2)
python run_phase2_v2.py

# Persistent SQLite WAL+FULL latency & concurrency benchmark (exp6)
python run_phase3_v2.py

# Microscopic SUMO 1.29 equal-clearance benchmark (3 s yellow + 2 s all-red + 10 s min green)
python sumo_paper_eval.py --equal-clearance --steps 300 --seeds 11 22 33 44 55
python sumo_paper_eval.py --equal-clearance --steps 900 --seeds 11 22 33 44 55

# Regenerate IEEE vector PDF figures & rebuild paper/main.pdf
python generate_paper_plots_v2.py
python paper/build_pdf_v2.py
```

See [`paper_revision_v2/CLAIMS_REPORT.md`](paper_revision_v2/CLAIMS_REPORT.md), [`NUMBER_TRACE.md`](paper_revision_v2/NUMBER_TRACE.md), [`CHANGELOG.md`](paper_revision_v2/CHANGELOG.md), and [`TODO_FOR_AUTHORS.md`](paper_revision_v2/TODO_FOR_AUTHORS.md) for full provenance and open limitations.

---

## Author & License

**Ayush Kale** · [GitHub](https://github.com/Imposter069) · [LinkedIn](https://www.linkedin.com/in/ayush-kale-905882335/) · [Email](mailto:kaleayush2006@gmail.com)

Licensed under the [Apache License 2.0](LICENSE).
