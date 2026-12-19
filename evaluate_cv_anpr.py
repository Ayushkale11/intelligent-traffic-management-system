"""
Real CV & ANPR evaluation harness for Track B paper validation.

Two modes:
  1. Profile mode (default): runs `VD/camera_demand.py` and
     `TrafficVoilationMonitoring-main/detector.py` on a real traffic video
     to record measured throughput, latency, approach counts, detected
     violations, and OCR confidence — AND writes a blank ground-truth
     annotation template CSV (`cv_anpr_ground_truth_template.csv`).
  2. Ground-truth scoring mode (`--ground-truth labels.csv`): computes
     exact Vehicle Count MAE/RMSE, Red-Light Precision/Recall/F1,
     Exact-Match Plate Accuracy, and Character Error Rate (CER).

Usage:
  python evaluate_cv_anpr.py
  python evaluate_cv_anpr.py --ground-truth my_labels.csv
"""

import argparse
import csv
import json
import math
import os
import sys
import tempfile
import time

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
VD_DIR = os.path.join(ROOT_DIR, "VD")
TVM_DIR = os.path.join(ROOT_DIR, "TrafficVoilationMonitoring-main")
RES_DIR = os.path.join(ROOT_DIR, "research_results")
DEFAULT_VIDEO = os.path.join(TVM_DIR, "input", "traffic (1).mp4")

for p in (VD_DIR, TVM_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)


def _levenshtein(a, b):
    a, b = str(a or ""), str(b or "")
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr[j] = min(curr[j - 1] + 1, prev[j] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[-1]


def score_ground_truth_csv(csv_path):
    """Compute MAE, RMSE, P/R/F1, Exact-Match Plate Accuracy, and CER from labeled CSV."""
    count_errs = []
    tp = fp = fn = 0
    plate_exact = 0
    plate_total = 0
    char_errs = 0
    char_total = 0

    with open(csv_path, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            gt_c = row.get("gt_vehicle_count", "").strip()
            pr_c = row.get("pred_vehicle_count", "").strip()
            if gt_c != "" and pr_c != "":
                count_errs.append(float(pr_c) - float(gt_c))

            gt_v = row.get("gt_violation", "").strip().lower()
            pr_v = row.get("pred_violation", "").strip().lower()
            if gt_v in ("0", "1", "true", "false") and pr_v in ("0", "1", "true", "false"):
                gt_b = gt_v in ("1", "true")
                pr_b = pr_v in ("1", "true")
                if gt_b and pr_b:
                    tp += 1
                elif not gt_b and pr_b:
                    fp += 1
                elif gt_b and not pr_b:
                    fn += 1

            gt_p = row.get("gt_plate", "").strip().upper().replace(" ", "")
            pr_p = row.get("pred_plate", "").strip().upper().replace(" ", "")
            if gt_p:
                plate_total += 1
                if gt_p == pr_p:
                    plate_exact += 1
                char_errs += _levenshtein(gt_p, pr_p)
                char_total += len(gt_p)

    mae = sum(abs(e) for e in count_errs) / len(count_errs) if count_errs else None
    rmse = math.sqrt(sum(e * e for e in count_errs) / len(count_errs)) if count_errs else None
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None
    f1 = (2 * precision * recall / (precision + recall)) if (precision and recall) else None
    exact_acc = plate_exact / plate_total if plate_total else None
    cer = char_errs / char_total if char_total else None

    return {
        "labels_file": csv_path,
        "count_samples": len(count_errs),
        "count_mae": round(mae, 3) if mae is not None else None,
        "count_rmse": round(rmse, 3) if rmse is not None else None,
        "violation_tp": tp, "violation_fp": fp, "violation_fn": fn,
        "violation_precision": round(precision, 4) if precision is not None else None,
        "violation_recall": round(recall, 4) if recall is not None else None,
        "violation_f1": round(f1, 4) if f1 is not None else None,
        "plate_samples": plate_total,
        "plate_exact_accuracy": round(exact_acc, 4) if exact_acc is not None else None,
        "plate_cer": round(cer, 4) if cer is not None else None,
    }


def run_profile(video_path, max_frames=45, frame_stride=3):
    from camera_demand import analyze_video_demand
    from detector import process_video_file

    os.makedirs(RES_DIR, exist_ok=True)
    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video not found: {video_path}")

    print(f"[cv-eval] Profiling camera_demand on {os.path.basename(video_path)} (max_frames={max_frames}, stride={frame_stride})...")
    t0 = time.perf_counter()
    demand = analyze_video_demand(video_path, max_frames=max_frames, frame_stride=frame_stride)
    demand_s = time.perf_counter() - t0
    frames_d = max(1, int(demand.get("frames_analyzed", max_frames)))

    print(f"[cv-eval] Profiling violation detector (RED signal, stop_line_ratio=0.85)...")
    import cv2
    with tempfile.TemporaryDirectory() as tmp:
        clip_mp4 = os.path.join(tmp, "clip.mp4")
        cap = cv2.VideoCapture(video_path)
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        writer = cv2.VideoWriter(clip_mp4, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
        clip_frames = max(15, max_frames * frame_stride)
        written = 0
        while written < clip_frames:
            ok, frm = cap.read()
            if not ok:
                break
            writer.write(frm)
            written += 1
        cap.release()
        writer.release()

        out_mp4 = os.path.join(tmp, "eval_out.mp4")
        t1 = time.perf_counter()
        det_res = process_video_file(
            clip_mp4,
            out_mp4,
            signal_state="RED",
            frame_stride=frame_stride,
            stop_line_ratio=0.85,
            direction="down",
            junction_id="J0",
        )
        viol_s = time.perf_counter() - t1

    violations = det_res.get("violations", [])
    confs = [float(v.get("confidence", 0.0)) for v in violations if v.get("confidence") is not None]
    avg_conf = round(sum(confs) / len(confs), 4) if confs else None

    template_path = os.path.join(RES_DIR, "cv_anpr_ground_truth_template.csv")
    with open(template_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "sample_id", "video_file", "frame", "approach",
                "gt_vehicle_count", "pred_vehicle_count",
                "gt_violation", "pred_violation",
                "gt_plate", "pred_plate", "pred_confidence",
            ],
        )
        writer.writeheader()
        if violations:
            for idx, v in enumerate(violations, 1):
                writer.writerow({
                    "sample_id": idx,
                    "video_file": os.path.basename(video_path),
                    "frame": v.get("frame", ""),
                    "approach": "N",
                    "gt_vehicle_count": "",
                    "pred_vehicle_count": "",
                    "gt_violation": "",
                    "pred_violation": 1,
                    "gt_plate": "",
                    "pred_plate": v.get("plate_text", ""),
                    "pred_confidence": v.get("confidence", ""),
                })
        else:
            for idx, a in enumerate(("N", "S", "E", "W"), 1):
                writer.writerow({
                    "sample_id": idx,
                    "video_file": os.path.basename(video_path),
                    "frame": frames_d,
                    "approach": a,
                    "gt_vehicle_count": "",
                    "pred_vehicle_count": demand.get("queues", {}).get(a, 0),
                    "gt_violation": "",
                    "pred_violation": 0,
                    "gt_plate": "",
                    "pred_plate": "",
                    "pred_confidence": "",
                })

    summary = {
        "video": os.path.basename(video_path),
        "max_frames": max_frames,
        "frame_stride": frame_stride,
        "demand": {
            "queues": demand.get("queues", {}),
            "entries": demand.get("entries", {}),
            "frames_analyzed": demand.get("frames_analyzed", 0),
        },
        "detector": {
            "frames_processed": det_res.get("frames_processed", 0),
            "violations_detected": len(violations),
            "observed_plates": len(det_res.get("observed_plates", [])),
            "avg_plate_confidence": avg_conf,
        },
        "latency_summary": {
            "demand_total_s": round(demand_s, 3),
            "demand_ms_per_frame": round((demand_s * 1000.0) / frames_d, 2),
            "demand_fps": round(frames_d / max(0.001, demand_s), 2),
            "violation_total_s": round(viol_s, 3),
        },
        "ground_truth_template": template_path,
        "note": "Fill gt_* columns in cv_anpr_ground_truth_template.csv and run with --ground-truth to compute MAE/RMSE/P/R/F1/CER.",
    }

    out_json = os.path.join(RES_DIR, "cv_eval_metrics.json")
    with open(out_json, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print(f"[cv-eval] Saved {out_json} and {template_path}")
    return summary


def main():
    parser = argparse.ArgumentParser(description="CV & ANPR evaluation harness.")
    parser.add_argument("--video", default=DEFAULT_VIDEO)
    parser.add_argument("--max-frames", type=int, default=45)
    parser.add_argument("--frame-stride", type=int, default=3)
    parser.add_argument("--ground-truth", default="")
    args = parser.parse_args()

    if args.ground_truth:
        metrics = score_ground_truth_csv(args.ground_truth)
        out = os.path.join(RES_DIR, "cv_ground_truth_scores.json")
        os.makedirs(RES_DIR, exist_ok=True)
        with open(out, "w", encoding="utf-8") as f:
            json.dump(metrics, f, indent=2)
        print(json.dumps(metrics, indent=2))
    else:
        print(json.dumps(run_profile(args.video, args.max_frames, args.frame_stride), indent=2))


if __name__ == "__main__":
    main()
