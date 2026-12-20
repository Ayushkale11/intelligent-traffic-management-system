# TODO for Authors — Unresolved Items

Items that cannot be resolved from the workspace (`E:\EDI TY`) or git history and remain intentionally excluded from verified claims / abstract:

1. **13-image YOLO11s license-plate validation dataset & annotations (`data.yaml`, `labels/`, source URL/license, train/val split disjointness):** NOT FOUND in workspace or git history. Only trained weights (`license_plate.pt`) and the blank template `research_results/cv_anpr_ground_truth_template.csv` exist. Wrapped as `% AUTHOR-DECISION` in `paper/main.tex`.
2. **YOLO11s training script, weights, and hyperparameters (`conf`, `iou`, `imgsz`):** NOT FOUND in workspace or git history.
3. **Real red-light violation video clip:** NOT FOUND. Both the full 4K clip (`cv_eval_metrics.json`) and the short clip (`e2e_camera_to_enforcement.json`) produced **0 real red-light violations**. Supply a real annotated violation clip to replace the synthetic crossing-to-bundle integration test.
4. **Original 2×2 paired SUMO study (`A0, A1, B0, B1`, 350–1,000 vehicles) and mixed-demand PPO training script (`ppo_model.zip` / `ppo_final_hybrid/`, SB3 2.3.2):** NOT FOUND in workspace (`v3.net.xml` uses `J1–J4`). Kept as `% AUTHOR-DECISION` comment and omitted from abstract.
5. **Target venue and page limit:** Currently built as a 7-page IEEEtran-styled draft via headless Chrome (`paper/build_pdf_v2.py`; `latexmk`/`pdflatex` not installed on this host). Compile `paper/main.tex` on Overleaf/TeX Live and trim to the venue's exact page limit (e.g., 6 pages) if required.
6. **Per-session body HMAC (key issued at login):** Deferred as future work — requires coordinated signing changes across `login.html`, `dashboard.html`, and external dispatch clients.
7. **Live server `CAMERA_DEMAND_TTL_S`:** Currently `120.0 s` (`app.py:40`), which prevents `FAILSAFE_LOCAL` from firing during 15–60 s camera outages. Consider lowering in production deployments.
8. **External audit checkpoint deployment:** Store `SIGNAL_AUDIT_CHECKPOINT_PATH` outside the SQLite host/filesystem boundary (e.g., remote append-only log or WORM bucket) to guarantee rollback detection against host-level attackers.
