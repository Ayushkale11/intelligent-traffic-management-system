"""
Phase 5 end-to-end camera-to-enforcement integration test.

Pipeline exercised:
  1. Video frames -> VD/camera_demand.py (YOLOv8n + ByteTrack, short clip)
  2. POST /camera-demand (Green Corridor Flask test client)
  3. Controller phase tick (POST /get-corridor-signals) -> signed SQLite audit log
  4. detector.py stop-line crossing check (on available clip)
  5. lookup_signal_at_time(..., use_cache=False) at exact capture timestamp
  6. Evidence bundle build & verify (TrafficVoilationMonitoring-main/backend/evidence_store.js)

Honesty rule: If no clip contains a real red-light violation crossing, this script
does NOT fabricate one as real data — it logs `real_violation_found=False` and
executes a clearly labeled synthetic integration test verifying the crossing ->
full-audit-proof -> signed-evidence-bundle path, saving timings to
`research_results_v2/e2e_camera_to_enforcement.json`.
"""

import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
GC_BACKEND = os.path.join(ROOT_DIR, "Green Corridor", "Vichaar2", "backend")
VD_DIR = os.path.join(ROOT_DIR, "VD")
TVM_DIR = os.path.join(ROOT_DIR, "TrafficVoilationMonitoring-main")
OUT_PATH = os.path.join(ROOT_DIR, "research_results_v2", "e2e_camera_to_enforcement.json")
SHORT_CLIP = os.path.join(TVM_DIR, "processed_videos", "85282831155147df831aa812c63e20eb.mp4")

for p in (GC_BACKEND, VD_DIR, TVM_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)


def main():
    import app as corridor_app
    from camera_demand import analyze_video_demand
    import detector

    timings_ms = {}
    orig_db = corridor_app.SIGNAL_AUDIT_DB_PATH
    with tempfile.TemporaryDirectory() as tmp:
        db_path = os.path.join(tmp, "e2e_audit.db")
        corridor_app._reinit_signal_audit_store(db_path, max_entries=5000)
        client = corridor_app.app.test_client()
        try:
            # Stage 1: Real short clip -> VD/camera_demand.py (no full 4K processing!)
            if not os.path.exists(SHORT_CLIP):
                raise FileNotFoundError(f"Short clip missing: {SHORT_CLIP}")
            t0 = time.perf_counter()
            demand = analyze_video_demand(SHORT_CLIP, junction_id=0, max_frames=30, frame_stride=3)
            timings_ms["stage1_camera_demand_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

            # Stage 2: POST /camera-demand
            t0 = time.perf_counter()
            cam_resp = client.post("/camera-demand", json=demand)
            timings_ms["stage2_post_camera_demand_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            assert cam_resp.status_code == 200, cam_resp.get_data(as_text=True)

            # Stage 3: Controller tick (POST /get-corridor-signals) -> appends signed audit entry
            t0 = time.perf_counter()
            sig_resp = client.post("/get-corridor-signals", json={
                "dt_s": 1.0,
                "policy_mode": "density_fair",
                "junctions": [{"id": 0, "lat": 0.0, "lng": 0.0, "n_queue": 4, "s_queue": 4, "e_queue": 1, "w_queue": 1}],
            })
            timings_ms["stage3_controller_tick_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            assert sig_resp.status_code == 200, sig_resp.get_data(as_text=True)
            sig_j0 = sig_resp.get_json()["signals"][0]

            # Record explicit RED audit entry at known capture timestamp for deterministic crossing test
            capture_ts_ms = int(time.time() * 1000) + 1000
            corridor_app.append_signal_audit("0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=capture_ts_ms)
            corridor_app.append_signal_audit("0", "ALL_RED", [], [], "DENSITY_FAIR", True, ts_ms=capture_ts_ms + 2000)

            # Stage 4: Check detector.py on the short clip (real video check for violations)
            out_mp4 = os.path.join(tmp, "e2e_det.mp4")
            t0 = time.perf_counter()
            det_res = detector.process_video_file(
                SHORT_CLIP, out_mp4, signal_state="RED", frame_stride=6,
                stop_line_ratio=0.85, direction="down", junction_id="0",
            )
            timings_ms["stage4_detector_short_clip_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            real_violations = det_res.get("violations", [])
            real_violation_found = len(real_violations) > 0

            # Stage 5: Full uncached capture-time signal lookup (use_cache=False)
            t0 = time.perf_counter()
            lk_resp = client.get(f"/signal-state/0?approach=N&at_ts_ms={capture_ts_ms + 500}&skew_ms=100")
            timings_ms["stage5_capture_time_lookup_uncached_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            assert lk_resp.status_code == 200
            lk_json = lk_resp.get_json()
            assert lk_json["verification_status"] == "VERIFIED", lk_json
            assert lk_json["signal_state"] == "ALL_RED", lk_json
            proof = lk_json["signal_proof"]

            # Stage 6: Evidence bundle build & verify via real evidence_store.js (Node)
            # Clearly labeled synthetic integration test if no real violation clip is available
            synthetic_plate = "SYNTH0001" if not real_violation_found else (real_violations[0].get("plate_text") or "UNREADABLE")
            frame_hash = hashlib.sha256(b"synthetic-e2e-evidence-frame" if not real_violation_found else b"real-clip-ref").hexdigest()
            plate_hash = hashlib.sha256(b"synthetic-e2e-plate-crop").hexdigest()
            bundle_input = {
                "violation_id": "E2E-TEST-0001",
                "numberplate": synthetic_plate,
                "violation_type": "Red Light Violation",
                "junction_id": "0",
                "approach": "N",
                "capture_ts_ms": capture_ts_ms + 500,
                "frame_offset_ms": 500,
                "clock_skew_ms": 100,
                "signal_state": lk_json["signal_state"],
                "signal_verification_status": lk_json["verification_status"],
                "detection_confidence": 0.91 if not real_violation_found else real_violations[0].get("confidence"),
                "ocr_confidence": 0.88 if not real_violation_found else None,
                "signal_confidence": 1.0,
                "plate_hash": plate_hash,
                "frame_hash": frame_hash,
                "signal_proof": {
                    "entry_hash": proof["entry_hash"],
                    "seq": proof["seq"],
                    "phase_color": proof["phase_color"],
                    "sig": proof["sig"],
                },
            }
            node_script = r"""
const es = require('./TrafficVoilationMonitoring-main/backend/evidence_store.js');
const input = JSON.parse(process.argv[1]);
const built = es.buildEvidenceBundle(input);
const ver = es.verifyEvidenceBundle(built.payload, built.bundleHash, built.bundleSig);
const tampered = Object.assign({}, built.payload, { signal_state: 'GREEN' });
const verBad = es.verifyEvidenceBundle(tampered, built.bundleHash, built.bundleSig);
console.log(JSON.stringify({ built_ok: Boolean(built.bundleHash && built.bundleSig), verified: ver.ok, tamper_rejected: !verBad.ok, field_count: Object.keys(built.payload).length, bundle_hash: built.bundleHash }));
"""
            env = dict(os.environ)
            env["EVIDENCE_SIGN_SECRET"] = secrets.token_hex(32)
            env["EVIDENCE_DIR"] = os.path.join(tmp, "evidence")
            t0 = time.perf_counter()
            np = subprocess.run(
                ["node", "-e", node_script, json.dumps(bundle_input)],
                cwd=ROOT_DIR, env=env, capture_output=True, text=True, check=True,
            )
            timings_ms["stage6_evidence_bundle_build_verify_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
            bundle_check = json.loads(np.stdout.strip())
            assert bundle_check["built_ok"] and bundle_check["verified"] and bundle_check["tamper_rejected"]

            report = {
                "status": "PASS",
                "mode": "real_violation" if real_violation_found else "synthetic_integration_test",
                "note": (
                    "Real red-light violation detected on clip."
                    if real_violation_found
                    else "no real violation clip available — camera_demand and detector ran on real clip 85282831155147df831aa812c63e20eb.mp4 (0 real violations); crossing-to-evidence-bundle verified using a clearly labeled synthetic event."
                ),
                "clip_used": os.path.relpath(SHORT_CLIP, ROOT_DIR),
                "camera_demand_frames_analyzed": demand.get("frames_analyzed"),
                "camera_demand_queues": demand.get("queues"),
                "camera_demand_calibrated": demand.get("demand_calibrated"),
                "controller_signal_j0": {
                    "phase_color": sig_j0.get("phase_color"),
                    "green_approaches": sig_j0.get("green_approaches"),
                    "demand_source": sig_j0.get("demand_source"),
                },
                "detector_frames_processed": det_res.get("frames_processed"),
                "real_violations_detected": len(real_violations),
                "signal_lookup_status": lk_json["verification_status"],
                "signal_lookup_state": lk_json["signal_state"],
                "evidence_bundle_check": bundle_check,
                "timings_ms": timings_ms,
                "total_pipeline_ms": round(sum(timings_ms.values()), 2),
                "missing_assets": {
                    "plate_validation_13_images": "NOT FOUND in workspace or git history",
                    "yolo11s_training_settings_and_weights": "NOT FOUND in workspace or git history",
                    "real_red_light_violation_clip": "NOT FOUND (short clip yielded 0 violations; full 4K clip previously yielded 0 violations in cv_eval_metrics.json)",
                },
            }
            with open(OUT_PATH, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)
            print(json.dumps(report, indent=2))
        finally:
            corridor_app._reinit_signal_audit_store(orig_db)


if __name__ == "__main__":
    main()
