# ITMS Paper Revision Pack

Collected on `2026-12-20` from `E:\EDI TY` (branch `feature/hardening-audit-fixes`, commit `74e882a`, plus local uncommitted `paper/` files). No existing source files were modified.

## Contents Summary

- `answers.md` — Verified answers to sections 1–13 with `path/to/file:line` citations.
- `gap_report.md` — Capability assessment for revision items 1–8 (`YES` / `PARTIAL` / `NO`).
- `requirements_frozen.txt` — `pip freeze` from system Python 3.11.7 (246 packages).
- `requirements_gc_venv_frozen.txt` — `pip freeze` from Green Corridor venv Python 3.11.7 (25 packages).
- `sumo/` — All `.net.xml`, `.rou.xml`, `.edg.xml`, `.nod.xml`, `.trips.xml`, `.settings.xml`, and `.sumocfg` files for `v1`, `v2`, and `v3` (`2×2` grid `J1..J4`).
- `code/controller/` — `app.py`, `benchmark_policies.py`, `signal_audit_store.py`, `traffic_env_v1.py`, `traffic_env_v2.py`, `traffic_env_v3.py`, and Green Corridor SUMO scripts.
- `code/experiments/` — `research_benchmarks.py`, `sumo_paper_eval.py`, `evaluate_cv_anpr.py`, and `v1`/`v2`/`v3` train/eval/network generation scripts.
- `code/enforcement/` — `index.js`, `db.js`, `evidence_store.js`, `package.json`, and `signal_audit_store.py`.
- `code/vision/` — `VD/camera_demand.py`, `detector.py`, `forvideo.py`, `forimage.py`.
- `models/` — All model weights and checkpoints (`≤ 200 MB`; see `models/inventory.md`).
- `results/` — `research_results/*.{csv,json,md}`, `research_results/sumo/*`, `V1_RESULTS.txt`, and `monitor_v2.csv.monitor.csv`.
- `figures/` — All `fig1`–`fig5` PDF/PNG files and `generate_paper_plots.py`.
- `paper/` — `main.tex`, `references.bib`, `build_pdf.py`, `main.html`, `main.pdf`.
- `data/` — 6 pilot count frames (`pilot_frames/f_{0,100,200,300,450,580}.jpg`), `cv_anpr_ground_truth_template.csv`, and `videos_manifest.md` (no large `.mp4` videos copied).
- `tests/` — All 4 test files + verbatim live run output in `tests/test_output.txt`.

## Directory Tree (grouped)

```text
paper_revision_pack/
├── README.md
├── answers.md
├── gap_report.md
├── requirements_frozen.txt
├── requirements_gc_venv_frozen.txt
├── code/
│   ├── controller/       (16 files: app.py, benchmark_policies.py, signal_audit_store.py, traffic_env_v1/v2/v3, GC SUMO scripts)
│   ├── enforcement/      (5 files: index.js, db.js, evidence_store.js, package.json, signal_audit_store.py)
│   ├── experiments/      (15 files: research_benchmarks.py, sumo_paper_eval.py, evaluate_cv_anpr.py, v1/v2/v3 scripts)
│   └── vision/           (4 files: camera_demand.py, detector.py, forvideo.py, forimage.py)
├── data/
│   ├── videos_manifest.md
│   └── research_results/ (cv_anpr_ground_truth_template.csv, pilot_frames/f_{0,100,200,300,450,580}.jpg)
├── figures/
│   ├── generate_paper_plots.py
│   └── research_results/figures/ (fig1..fig5 PDF & PNG)
├── models/
│   ├── inventory.md
│   ├── Green Corridor/Vichaar2/backend/ (ppo_v2.zip, ppo_v3.zip, ppo_model.zip, ppo_final_hybrid/*.pth)
│   ├── TrafficVoilationMonitoring-main/ (yolov8n.pt, models/{helmet,license_plate}.pt, weights/{helmet,license_plate}.pt)
│   └── sumo_ppo/                        (ppo_v1.zip, ppo_v2 checkpoints+model, ppo_v3 checkpoints+model)
├── paper/paper/          (build_pdf.py, main.html, main.pdf, main.tex, references.bib)
├── results/
│   ├── research_results/ (exp1..exp5 CSVs, results.json, SUMMARY.md, cv_eval_metrics.json, cv_pilot_audit.json, sumo/*)
│   └── sumo_ppo/         (V1_RESULTS.txt, monitor_v2.csv.monitor.csv)
├── sumo/sumo_ppo/        (v1/v2/v3 .net.xml, .rou.xml, .edg.xml, .nod.xml, .trips.xml, .settings.xml, .sumocfg)
└── tests/
    ├── test_output.txt   (live run: 31 Python + 6 Node evidence + 1 Node security + 8 Vitest = ALL EXIT_CODE 0)
    ├── test_traffic_integration.py
    └── TrafficVoilationMonitoring-main/ (backend/security.test.cjs, backend/test/evidence_store.test.js, dashboard/src/main.test.jsx)
```

## Items Marked `NOT FOUND`

1. **13-image license plate validation dataset and annotations (`data.yaml`, `labels/`, source metadata):** Not found anywhere in `E:\EDI TY` (excluding `node_modules`, `venv`, `.git`). Only trained weights (`license_plate.pt`) and the blank `cv_anpr_ground_truth_template.csv` exist.
2. **YOLO11s training script, weights, and hyperparameters (`conf`, `iou`, `imgsz`):** Zero matches across all `.py` files and `VD/CV_basics (1).ipynb`.
3. **Mixed-demand / legacy PPO training script for `ppo_model.zip` and `ppo_final_hybrid/`:** Weights exist (trained under SB3 2.3.2 on Linux Colab/cloud), but no training script exists in this workspace.
4. **Original earlier-PDF 2×2 grid network with node IDs `A0, A1, B0, B1`:** Not found. The present 4-junction 2×2 grid (`v3.net.xml`) uses node IDs `J1, J2, J3, J4`.

## Questions That Cannot Be Answered From the Workspace

1. What dataset (URL/Roboflow version/license) was used to train `license_plate.pt` and `helmet.pt`, and was the 13-image validation set disjoint from training (by file hash/scene)?
2. Where is the original Colab notebook/script that trained `ppo_model.zip` and `ppo_final_hybrid/` (SB3 `2.3.2`, Python `3.12.12`)?
3. What real-world NTP/camera clock-skew distribution and network latency profile should replace the uniform oracle bound (`skew_ms=skew_ms`) in `exp4_clock_skew_enforcement`?
4. Should `sumo_paper_eval.py` be updated to enforce identical yellow + all-red clearance for `fixed_time`, `actuated`, and `max_pressure` and convert `getFuelConsumption()` from mg/s to g (or mL) before rerunning the SUMO 1.29 table?

## Reproduction Commands (from `E:\EDI TY`)

```powershell
# 1. Test suites (all verified passing; outputs in tests/test_output.txt)
python -m unittest -v test_traffic_integration
node --test "TrafficVoilationMonitoring-main/backend/test/evidence_store.test.js"
node "TrafficVoilationMonitoring-main/backend/security.test.cjs"
Set-Location "TrafficVoilationMonitoring-main\dashboard"; npm test -- --run

# 2. Track B CPU benchmarks (exp1–exp5)
python research_benchmarks.py

# 3. SUMO 1.29 multi-seed corridor & emissions evaluation
python sumo_paper_eval.py --sumocfg "sumo_ppo\sumo_v3_multi_junction\v3.sumocfg" --steps 300 --seeds 11 22 33 44 55

# 4. CV/ANPR latency profile (short clip) & plot regeneration
python evaluate_cv_anpr.py
python generate_paper_plots.py
```
