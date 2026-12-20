"""
Camera-to-signal vehicle demand extractor derived from VD/CV_basics (1).ipynb.

Uses YOLOv8 + ByteTrack tracking with 4 polygon approach regions (N, S, E, W)
to compute real-time per-approach vehicle queue occupancy and unique track counts,
and optionally pushes updates to the Green Corridor Flask backend (/camera-demand).
"""

import argparse
import json
import os
import time
import cv2
import numpy as np
import requests
from ultralytics import YOLO

VEHICLE_CLASSES = {2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}
APPROACHES = ("N", "S", "E", "W")

# Default normalized 4-approach polygons (x_frac, y_frac) covering N, S, E, W road quadrants
DEFAULT_NORMALIZED_ROIS = {
    "N": [(0.34, 0.04), (0.66, 0.04), (0.62, 0.44), (0.38, 0.44)],
    "S": [(0.34, 0.56), (0.66, 0.56), (0.72, 0.96), (0.28, 0.96)],
    "W": [(0.02, 0.34), (0.38, 0.38), (0.38, 0.64), (0.02, 0.68)],
    "E": [(0.62, 0.38), (0.98, 0.34), (0.98, 0.68), (0.62, 0.64)],
}


def build_rois(width, height, normalized_rois=None):
    """Validate and scale normalized [0..1] polygons to pixel coordinates for (width, height)."""
    if width <= 0 or height <= 0:
        raise ValueError("Frame dimensions must be positive")
    spec = normalized_rois if normalized_rois is not None else DEFAULT_NORMALIZED_ROIS
    if not isinstance(spec, dict):
        raise ValueError("ROI configuration must be a dict keyed by N/S/E/W")
    rois = {}
    for approach in APPROACHES:
        pts = spec.get(approach, DEFAULT_NORMALIZED_ROIS[approach])
        if not isinstance(pts, (list, tuple)) or len(pts) < 3:
            raise ValueError(f"ROI polygon for {approach} must contain at least 3 points")
        scaled = []
        for pt in pts:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2:
                raise ValueError(f"Invalid ROI point for {approach}: {pt!r}")
            x, y = float(pt[0]), float(pt[1])
            if not (np.isfinite(x) and np.isfinite(y) and 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
                raise ValueError(f"ROI point for {approach} out of normalized [0, 1] bounds: {(x, y)}")
            scaled.append([int(x * width), int(y * height)])
        rois[approach] = np.array(scaled, dtype=np.int32)
    return rois


def get_bottom_center(xyxy_row):
    """Return ground-contact bottom-center (x, y) of a bounding box."""
    x1, y1, x2, y2 = xyxy_row
    return (int((x1 + x2) / 2), int(y2))


def point_in_polygon(point, polygon):
    """Return True if point (x, y) lies inside or on the polygon boundary."""
    return cv2.pointPolygonTest(polygon, (float(point[0]), float(point[1])), False) >= 0


def analyze_video_demand(
    video_path,
    model=None,
    weights_path=None,
    junction_id=0,
    max_frames=90,
    frame_stride=3,
    conf=0.30,
    normalized_rois=None,
    push_url=None,
    publish_interval=0,
    source_name=None,
):
    """
    Analyze a video clip with YOLO + ByteTrack and return N/S/E/W approach queue counts.

    Samples up to `max_frames` (stepping by `frame_stride`) so demand extraction
    completes quickly for interactive dashboard sync.
    """
    live = isinstance(video_path, int) or str(video_path).startswith(("rtsp://", "http://", "https://"))
    if not live and not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    if model is None:
        default_weights = weights_path or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "TrafficVoilationMonitoring-main",
            "yolov8n.pt",
        )
        model = YOLO(default_weights if os.path.exists(default_weights) else "yolov8n.pt")

    # ByteTrack persists between calls on a cached model. Start each clip cleanly.
    for tracker in getattr(getattr(model, "predictor", None), "trackers", []):
        tracker.reset()
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise ValueError(f"Cannot open video: {video_path}")

    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if width <= 0 or height <= 0:
        cap.release()
        raise ValueError("Invalid video dimensions")

    rois = build_rois(width, height, normalized_rois=normalized_rois)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    counted_ids = {a: set() for a in APPROACHES}
    peak_queues = dict.fromkeys(APPROACHES, 0)
    stopped = {}
    frames_read = frames_analyzed = 0
    last_push = None
    payload = None

    def publish(sample):
        resp = requests.post(push_url, json=sample, timeout=5)
        resp.raise_for_status()
        sample.update(pushed=True, corridor_response=resp.json())

    try:
        while max_frames == 0 or frames_read < max_frames:
            ok, frame = cap.read()
            if not ok:
                break
            if frames_read % max(1, frame_stride) != 0:
                frames_read += 1
                continue

            results = model.track(
                frame,
                persist=True,
                tracker="bytetrack.yaml",
                conf=conf,
                classes=list(VEHICLE_CLASSES.keys()),
                verbose=False,
            )
            frames_analyzed += 1
            occupancy = {a: 0 for a in APPROACHES}

            now = time.monotonic() if live else frames_read / fps
            waits = dict.fromkeys(APPROACHES, 0.0)
            current = {}
            last_total_vehicles = 0
            if results and results[0].boxes is not None:
                boxes = results[0].boxes
                xyxy_list = boxes.xyxy.cpu().tolist()
                cls_list = boxes.cls.cpu().tolist()
                id_list = boxes.id.cpu().tolist() if boxes.id is not None else [None] * len(xyxy_list)
                last_total_vehicles = len(xyxy_list)

                for xyxy, cls_id, track_id in zip(xyxy_list, cls_list, id_list):
                    pt = get_bottom_center(xyxy)
                    for a in APPROACHES:
                        if point_in_polygon(pt, rois[a]):
                            occupancy[a] += 1
                            if track_id is not None:
                                key = (a, int(track_id))
                                counted_ids[a].add(key[1])
                                anchor, since = stopped.get(key, (pt, now))
                                # Longest continuous near-stationary track on this approach.
                                if np.hypot(pt[0]-anchor[0], pt[1]-anchor[1]) > 0.01 * height:
                                    anchor, since = pt, now
                                current[key] = (anchor, since)
                                waits[a] = max(waits[a], round(now - since, 2))
                            break

            stopped = current
            for a in APPROACHES:
                peak_queues[a] = max(peak_queues[a], occupancy[a])
            frames_read += 1
            payload = {
                "junction_id": junction_id,
                # Backward-compatible field names plus explicit uncalibrated units:
                "queues": occupancy,
                "waits": waits,
                "latest_queues": occupancy,
                "peak_queues": peak_queues.copy(),
                "entries": {a: len(counted_ids[a]) for a in APPROACHES},
                "vehicle_count_last_frame": last_total_vehicles,
                "roi_occupancy_vehicles": occupancy,
                "roi_entries_cumulative": {a: len(counted_ids[a]) for a in APPROACHES},
                "demand_calibrated": False,
                "queue_unit": "vehicles_in_uncalibrated_roi",
                "frames_analyzed": frames_analyzed,
                "total_detections_last_frame": last_total_vehicles,
                "source": "live camera" if live else (source_name or os.path.basename(video_path)),
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            if push_url and publish_interval and (last_push is None or now-last_push >= publish_interval):
                publish(payload)
                last_push = now
    finally:
        cap.release()

    if payload is None:
        raise ValueError("No decodable video frames")
    if push_url and not payload.get("pushed"):
        publish(payload)
    return payload


def main():
    parser = argparse.ArgumentParser(description="Extract 4-approach vehicle demand for Green Corridor.")
    parser.add_argument("--video", required=True, help="Video file, stream URL or webcam index")
    parser.add_argument("--junction-id", type=int, default=0, help="Target junction ID (default: 0)")
    parser.add_argument("--max-frames", type=int, default=90, help="Max frames to inspect")
    parser.add_argument("--rois", help="JSON file of normalized N/S/E/W polygons")
    parser.add_argument("--continuous", action="store_true", help="Publish every second until EOF or Ctrl+C")
    parser.add_argument("--stride", type=int, default=3, help="Frame stride")
    parser.add_argument(
        "--push-url",
        default="http://127.0.0.1:5000/get-corridor-signals",
        help="Controller or /camera-demand URL",
    )
    args = parser.parse_args()
    rois = None
    if args.rois:
        with open(args.rois, encoding="utf8") as stream:
            rois = json.load(stream)

    result = analyze_video_demand(
        video_path=int(args.video) if args.video.isdecimal() else args.video,
        normalized_rois=rois,
        publish_interval=1 if args.continuous else 0,
        junction_id=args.junction_id,
        max_frames=0 if args.continuous else args.max_frames,
        frame_stride=args.stride,
        push_url=args.push_url,
    )
    print(result)


if __name__ == "__main__":
    main()

