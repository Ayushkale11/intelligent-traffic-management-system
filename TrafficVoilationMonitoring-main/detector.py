import base64
from difflib import SequenceMatcher
import os
import re
import subprocess
import threading
import cv2
import easyocr
import torch
from ultralytics import YOLO

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CUSTOM_WEIGHTS = os.path.join(BASE_DIR, "best.pt")
HELMET_WEIGHTS = os.path.join(BASE_DIR, "models", "helmet.pt")
PLATE_WEIGHTS = os.path.join(BASE_DIR, "models", "license_plate.pt")
VEHICLE_WEIGHTS = os.path.join(BASE_DIR, "yolov8n.pt")

CUSTOM_CLASS_NAMES = ["with helmet", "without helmet", "rider", "number plate"]
TRAFFIC_CLASSES = {
    0: ("person", (255, 165, 0)),
    1: ("bicycle", (0, 255, 255)),
    2: ("car", (0, 200, 0)),
    3: ("motorcycle", (0, 140, 255)),
    5: ("bus", (255, 100, 0)),
    7: ("truck", (200, 0, 200)),
    9: ("traffic light", (0, 255, 0)),
}

_model_lock = threading.Lock()
_models = None
_ocr_lock = threading.Lock()
_ocr_reader = None


def get_models():
    """Load and cache YOLO models once (prefers custom best.pt, otherwise multi-model pipeline)."""
    global _models
    with _model_lock:
        if _models is None:
            if os.path.exists(CUSTOM_WEIGHTS):
                _models = {
                    "mode": "custom",
                    "custom": YOLO(CUSTOM_WEIGHTS),
                }
                print(f"[detector] Loaded custom model: {CUSTOM_WEIGHTS}")
            else:
                bundle = {"mode": "multi-model"}
                if os.path.exists(VEHICLE_WEIGHTS):
                    bundle["vehicle"] = YOLO(VEHICLE_WEIGHTS)
                if os.path.exists(HELMET_WEIGHTS):
                    bundle["helmet"] = YOLO(HELMET_WEIGHTS)
                if os.path.exists(PLATE_WEIGHTS):
                    bundle["plate"] = YOLO(PLATE_WEIGHTS)
                if len(bundle) == 1:
                    bundle["vehicle"] = YOLO("yolov8n.pt")
                _models = bundle
                print(f"[detector] Loaded multi-model pipeline: {[k for k in bundle if k != 'mode']}")
    return _models


def get_ocr_reader():
    """Lazily initialize and cache EasyOCR reader."""
    global _ocr_reader
    with _ocr_lock:
        if _ocr_reader is None:
            _ocr_reader = easyocr.Reader(["en"], gpu=torch.cuda.is_available())
    return _ocr_reader


def _draw_box(img, box, label, color):
    """Draw bounding box with filled label badge."""
    x1, y1, x2, y2 = (int(v) for v in box)
    cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
    (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
    top = max(0, y1 - th - 8)
    cv2.rectangle(img, (x1, top), (x1 + tw + 6, y1), color, -1)
    cv2.putText(img, label, (x1 + 3, max(th, y1 - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)


def _box_iou(a, b):
    ix1 = max(a[0], b[0])
    iy1 = max(a[1], b[1])
    ix2 = min(a[2], b[2])
    iy2 = min(a[3], b[3])
    iw = max(0, ix2 - ix1)
    ih = max(0, iy2 - iy1)
    inter = iw * ih
    if inter == 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(area_a + area_b - inter)


def _intersection_ratio_small(inner, outer):
    """Fraction of `inner` box area that lies inside `outer` box."""
    ix1 = max(inner[0], outer[0])
    iy1 = max(inner[1], outer[1])
    ix2 = min(inner[2], outer[2])
    iy2 = min(inner[3], outer[3])
    inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
    area_inner = max(1, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return inter / float(area_inner)


def _expand_box(box, pad_x, pad_top, pad_bottom, w, h):
    x1, y1, x2, y2 = box
    bw = x2 - x1
    bh = y2 - y1
    return (
        max(0, int(x1 - bw * pad_x)),
        max(0, int(y1 - bh * pad_top)),
        min(w, int(x2 + bw * pad_x)),
        min(h, int(y2 + bh * pad_bottom)),
    )


def _merge_boxes(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _clean_plate_text(raw_text):
    cleaned = re.sub(r"[^A-Z0-9]", "", raw_text.upper())
    if cleaned.startswith("IND") and len(cleaned) >= 10:
        cleaned = cleaned[3:]
    if len(cleaned) in (9, 10) and cleaned[:2].isalpha():
        to_digit = str.maketrans({"O": "0", "Q": "0", "I": "1"})
        district = cleaned[2:4].translate(to_digit)
        series = cleaned[4:-4]
        serial = cleaned[-4:].translate(to_digit)
        cleaned = cleaned[:2] + district + series + serial
    return cleaned if len(cleaned) >= 4 else ""


def _encode_evidence_frame(proc_img, draw_items, max_w=640):
    """Render a compact annotated frame JPEG base64 for Admin Dashboard evidence review."""
    canvas = proc_img.copy()
    for box, label, color in draw_items:
        _draw_box(canvas, box, label, color)
    h, w = canvas.shape[:2]
    if w > max_w:
        nh = max(1, int(h * (max_w / float(w))))
        canvas = cv2.resize(canvas, (max_w, nh), interpolation=cv2.INTER_AREA)
    _, buf = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 75])
    return base64.b64encode(buf).decode("utf-8")


def _preprocess_plate_crop(crop):
    """Upscale and contrast-enhance a license plate crop before EasyOCR."""
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape[:2]
    scale = max(2.0, min(4.0, 260.0 / max(1, w)))
    resized = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(resized)
    denoised = cv2.bilateralFilter(enhanced, 5, 45, 45)
    return denoised


def _read_plate_ocr(src_img, box_on_proc, proc_shape):
    """Map box to full-resolution source frame, preprocess crop, run EasyOCR, and return (text, crop_b64)."""
    src_h, src_w = src_img.shape[:2]
    proc_h, proc_w = proc_shape[:2]
    sx = src_w / float(proc_w)
    sy = src_h / float(proc_h)

    x1 = max(0, int(box_on_proc[0] * sx) - 4)
    y1 = max(0, int(box_on_proc[1] * sy) - 4)
    x2 = min(src_w, int(box_on_proc[2] * sx) + 4)
    y2 = min(src_h, int(box_on_proc[3] * sy) + 4)
    crop = src_img[y1:y2, x1:x2]
    if crop.size == 0 or crop.shape[0] < 8 or crop.shape[1] < 16:
        return "", ""

    preprocessed = _preprocess_plate_crop(crop)
    results = get_ocr_reader().readtext(
        preprocessed,
        allowlist="ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
        detail=1,
    )
    raw = "".join(item[1] for item in results)
    plate_text = _clean_plate_text(raw)

    _, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 90])
    crop_b64 = base64.b64encode(buf).decode("utf-8")
    return plate_text, crop_b64


def _run_frame_detectors(proc_img, models, vehicle_result=None):
    """Run loaded YOLO models on `proc_img` and normalize detections."""
    h, w = proc_img.shape[:2]
    riders = []
    with_helmets = []
    without_helmets = []
    plates = []
    draw_items = []

    if models["mode"] == "custom":
        res = models["custom"](proc_img, conf=0.35, verbose=False)[0]
        if res.boxes is not None:
            for box in res.boxes:
                conf = float(box.conf[0])
                cls = int(box.cls[0])
                coords = tuple(int(v) for v in box.xyxy[0].tolist())
                label = CUSTOM_CLASS_NAMES[cls] if cls < len(CUSTOM_CLASS_NAMES) else str(cls)
                if cls == 0:
                    with_helmets.append((coords, conf))
                    draw_items.append((coords, f"With Helmet {conf:.2f}", (0, 200, 0)))
                elif cls == 1:
                    without_helmets.append((coords, conf))
                    draw_items.append((coords, f"Without Helmet {conf:.2f}", (0, 0, 255)))
                elif cls == 2:
                    riders.append((coords, conf))
                    draw_items.append((coords, f"Rider {conf:.2f}", (255, 120, 0)))
                elif cls == 3:
                    plates.append((coords, conf))
                    draw_items.append((coords, f"Number Plate {conf:.2f}", (0, 220, 255)))
        return riders, with_helmets, without_helmets, plates, draw_items

    persons = []
    two_wheelers = []
    if vehicle_result is not None or "vehicle" in models:
        vres = vehicle_result if vehicle_result is not None else models["vehicle"](proc_img, conf=0.35, verbose=False)[0]
        if vres.boxes is not None:
            for box in vres.boxes:
                conf = float(box.conf[0])
                cls = int(box.cls[0])
                if cls not in TRAFFIC_CLASSES:
                    continue
                coords = tuple(int(v) for v in box.xyxy[0].tolist())
                name, color = TRAFFIC_CLASSES[cls]
                draw_items.append((coords, f"{name} {conf:.2f}", color))
                if cls == 0:
                    persons.append((coords, conf))
                elif cls in (1, 3):
                    two_wheelers.append((coords, conf))

    # Build spatial rider+two-wheeler regions by pairing persons with overlapping motorcycles/bicycles
    used_persons = set()
    for tw_box, tw_conf in two_wheelers:
        merged = tw_box
        for idx, (p_box, _) in enumerate(persons):
            expanded_tw = _expand_box(tw_box, 0.25, 0.9, 0.1, w, h)
            if _intersection_ratio_small(p_box, expanded_tw) > 0.2 or _box_iou(p_box, expanded_tw) > 0.05:
                merged = _merge_boxes(merged, p_box)
                used_persons.add(idx)
        riders.append((merged, tw_conf))

    # Include standalone person boxes as fallback rider candidates for helmet-only images
    for idx, (p_box, p_conf) in enumerate(persons):
        if idx not in used_persons:
            riders.append((_expand_box(p_box, 0.15, 0.1, 0.35, w, h), p_conf))

    if "helmet" in models:
        hres = models["helmet"](proc_img, conf=0.35, verbose=False)[0]
        if hres.boxes is not None:
            for box in hres.boxes:
                conf = float(box.conf[0])
                cls = int(box.cls[0])
                coords = tuple(int(v) for v in box.xyxy[0].tolist())
                raw_name = models["helmet"].names[cls].strip().lower()
                if "without" in raw_name or "no" in raw_name:
                    without_helmets.append((coords, conf))
                    draw_items.append((coords, f"Without Helmet {conf:.2f}", (0, 0, 255)))
                else:
                    with_helmets.append((coords, conf))
                    draw_items.append((coords, f"With Helmet {conf:.2f}", (0, 200, 0)))

    if "plate" in models:
        pres = models["plate"](proc_img, conf=0.40, verbose=False)[0]
        if pres.boxes is not None:
            for box in pres.boxes:
                conf = float(box.conf[0])
                coords = tuple(int(v) for v in box.xyxy[0].tolist())
                plates.append((coords, conf))
                draw_items.append((coords, f"Plate {conf:.2f}", (0, 220, 255)))

    return riders, with_helmets, without_helmets, plates, draw_items


def _match_violations(without_helmets, riders, plates, proc_shape):
    """Spatially match each without-helmet head box to its rider/two-wheeler and license plate."""
    h, w = proc_shape[:2]
    matched_violations = []
    matched_plate_indices = set()

    for nh_box, nh_conf in without_helmets:
        nh_cx = (nh_box[0] + nh_box[2]) / 2.0
        nh_cy = (nh_box[1] + nh_box[3]) / 2.0
        nh_w = max(1, nh_box[2] - nh_box[0])
        nh_h = max(1, nh_box[3] - nh_box[1])

        # Find best overlapping rider/two-wheeler box
        best_rider = None
        best_rider_score = 0.0
        for r_box, _ in riders:
            expanded_r = _expand_box(r_box, 0.15, 0.2, 0.1, w, h)
            score = _intersection_ratio_small(nh_box, expanded_r)
            if score > best_rider_score:
                best_rider_score = score
                best_rider = expanded_r

        # Search for matching license plate inside rider box or below the head box
        search_region = (
            _expand_box(best_rider, 0.15, 0.05, 0.25, w, h)
            if best_rider is not None
            else (
                max(0, int(nh_cx - nh_w * 3.0)),
                max(0, int(nh_cy)),
                min(w, int(nh_cx + nh_w * 3.0)),
                min(h, int(nh_cy + nh_h * 10.0)),
            )
        )

        best_plate_idx = None
        best_plate_score = 0.0
        for p_idx, (p_box, _) in enumerate(plates):
            overlap = _intersection_ratio_small(p_box, search_region)
            if overlap > 0.3:
                p_cx = (p_box[0] + p_box[2]) / 2.0
                p_cy = (p_box[1] + p_box[3]) / 2.0
                dist_penalty = (abs(p_cx - nh_cx) + max(0.0, p_cy - nh_cy) * 0.25) / max(1.0, float(w))
                score = overlap - dist_penalty
                if score > best_plate_score:
                    best_plate_score = score
                    best_plate_idx = p_idx

        plate_entry = None
        if best_plate_idx is not None:
            matched_plate_indices.add(best_plate_idx)
            plate_entry = plates[best_plate_idx]

        matched_violations.append({
            "nh_box": nh_box,
            "nh_conf": nh_conf,
            "rider_box": best_rider,
            "plate_box": plate_entry[0] if plate_entry else None,
            "plate_conf": plate_entry[1] if plate_entry else nh_conf,
        })

    return matched_violations, matched_plate_indices


def _record_unique_plate(collection, item):
    """Deduplicate OCR plate readings across video frames, keeping highest-confidence version."""
    text = item["plate_text"]
    if not text:
        return
    for existing in collection:
        if existing.get("violation_type") == item.get("violation_type") and existing["plate_text"] == text:
            if item["confidence"] > existing["confidence"]:
                existing.update(item)
            return
    for existing in collection:
        if (
            existing.get("violation_type") == item.get("violation_type")
            and len(text) >= 5
            and len(existing["plate_text"]) >= 5
            and SequenceMatcher(None, existing["plate_text"], text).ratio() >= 0.78
        ):
            if item["confidence"] > existing["confidence"] or (
                len(text) > len(existing["plate_text"]) and item["confidence"] >= existing["confidence"] - 0.1
            ):
                existing.update(item)
            return
    collection.append(item)


def detect_image(img):
    """Detect helmets, riders, license plates, spatial violations, and OCR plate text on an image."""
    models = get_models()
    src_img = img.copy()
    riders, with_helmets, without_helmets, plates, draw_items = _run_frame_detectors(img, models)
    matched_violations, matched_plate_indices = _match_violations(without_helmets, riders, plates, img.shape)

    violations = []
    observed_plates = []

    for mv in matched_violations:
        plate_text = ""
        plate_b64 = ""
        if mv["plate_box"] is not None:
            plate_text, plate_b64 = _read_plate_ocr(src_img, mv["plate_box"], img.shape)
            if plate_b64:
                cv2.imwrite(os.path.join(BASE_DIR, "cropped_number_plate.jpg"), src_img[
                    max(0, mv["plate_box"][1]):mv["plate_box"][3],
                    max(0, mv["plate_box"][0]):mv["plate_box"][2],
                ])
        violations.append({
            "violation_type": "Without Helmet",
            "plate_text": plate_text or "Plate unreadable",
            "confidence": round(mv["plate_conf"], 2),
            "plate_image": plate_b64,
        })

    for p_idx, (p_box, p_conf) in enumerate(plates):
        if p_idx in matched_plate_indices:
            continue
        plate_text, plate_b64 = _read_plate_ocr(src_img, p_box, img.shape)
        if plate_text:
            observed_plates.append({
                "plate_text": plate_text,
                "confidence": round(p_conf, 2),
                "plate_image": plate_b64,
            })

    for box, label, color in draw_items:
        _draw_box(img, box, label, color)

    primary_plate = ""
    for v in violations:
        if v["plate_text"] and v["plate_text"] != "Plate unreadable":
            primary_plate = v["plate_text"]
            break
    if not primary_plate and observed_plates:
        primary_plate = observed_plates[0]["plate_text"]
    if not primary_plate:
        primary_plate = "No number plate detected"

    return {
        "annotated_image": img,
        "number_plate_text": primary_plate,
        "violations": violations,
        "observed_plates": observed_plates,
    }


def _transcode_to_h264(raw_path, out_path):
    """Transcode OpenCV output to browser-playable H.264 MP4 using ffmpeg."""
    cmd = [
        "ffmpeg",
        "-y",
        "-i",
        raw_path,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        out_path,
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise RuntimeError(f"ffmpeg failed: {proc.stderr.decode('utf-8', errors='ignore')[-500:]}")


def _format_timestamp(frame_idx, fps):
    secs = frame_idx / max(1.0, fps)
    mins = int(secs // 60)
    rem = secs % 60
    return f"{mins:02d}:{rem:05.2f}"


def _match_vehicle_plate(vehicle_box, plates, w, h):
    """Find best license plate inside or just below a violating vehicle bounding box."""
    search_region = _expand_box(vehicle_box, 0.12, 0.05, 0.2, w, h)
    best_plate = None
    best_score = 0.0
    for p_box, p_conf in plates:
        overlap = _intersection_ratio_small(p_box, search_region)
        if overlap > 0.25 and p_conf > best_score:
            best_score = p_conf
            best_plate = (p_box, p_conf)
    return best_plate


def process_video_file(
    input_path,
    output_path,
    max_width=1280,
    frame_stride=2,
    ocr_stride=6,
    signal_state="GREEN",
    junction_id="J0",
    stop_line_ratio=0.85,
    signal_provider=None,
    direction="down",
    approach="N",
    video_start_ts_ms=None,
):
    """Process an input video file, detect helmet & red-light violations + plates, and write H.264 MP4."""
    models = get_models()
    # Keep tracker state private to this recording, including with custom helmet weights.
    tracker = None
    if signal_provider or str(signal_state).upper() == "RED":
        tracker = YOLO(VEHICLE_WEIGHTS if os.path.exists(VEHICLE_WEIGHTS) else "yolov8n.pt")
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        raise ValueError(f"Unable to open video file: {input_path}")

    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    if fps <= 0 or fps > 120:
        fps = 25.0
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if src_w <= 0 or src_h <= 0:
        cap.release()
        raise ValueError("Invalid video dimensions")

    if src_w > max_width:
        scale = max_width / float(src_w)
        out_w = max_width - (max_width % 2)
        out_h = int(src_h * scale) - (int(src_h * scale) % 2)
    else:
        out_w = src_w - (src_w % 2)
        out_h = src_h - (src_h % 2)

    normalized_signal = str(signal_state or "GREEN").strip().upper()
    if normalized_signal not in ("RED", "GREEN", "YELLOW"):
        normalized_signal = "UNKNOWN"
    current_snapshot = {
        "signal_state": normalized_signal,
        "signal_proof": None,
        "signal_verified": False,
        "signal_verification_status": "UNVERIFIED" if normalized_signal in ("RED", "GREEN", "YELLOW") else "UNKNOWN",
        "capture_ts_ms": None,
        "reason": "manual_override_unverified" if normalized_signal in ("RED", "GREEN", "YELLOW") else "no_signal_proof",
    }
    stop_line_y = int(out_h * float(stop_line_ratio))

    raw_output_path = output_path + ".raw.mp4"
    writer = cv2.VideoWriter(
        raw_output_path,
        cv2.VideoWriter_fourcc(*"mp4v"),
        fps,
        (out_w, out_h),
    )
    if not writer.isOpened():
        cap.release()
        raise RuntimeError("Failed to initialize OpenCV VideoWriter")

    last_draw_items = []
    last_violation_count = 0
    violations = []
    observed_plates = []
    prev_vehicle_y = {}
    crossed_track_ids = set()
    frame_idx = 0

    try:
        while True:
            ret, src_frame = cap.read()
            if not ret:
                break

            proc_frame = (
                cv2.resize(src_frame, (out_w, out_h), interpolation=cv2.INTER_AREA)
                if (src_frame.shape[1], src_frame.shape[0]) != (out_w, out_h)
                else src_frame.copy()
            )

            if frame_idx % frame_stride == 0:
                frame_offset_ms = int(round((frame_idx / fps) * 1000.0))
                pos_msec = cap.get(cv2.CAP_PROP_POS_MSEC)
                if pos_msec and pos_msec > 0 and abs(pos_msec - frame_offset_ms) < 5000:
                    frame_offset_ms = int(round(pos_msec))
                frame_capture_ts_ms = (
                    int(video_start_ts_ms) + frame_offset_ms
                    if video_start_ts_ms is not None
                    else None
                )
                if signal_provider:
                    try:
                        provided = signal_provider(frame_capture_ts_ms)
                    except TypeError:
                        provided = signal_provider()
                    if isinstance(provided, dict):
                        current_snapshot = {
                            "signal_state": str(provided.get("signal_state", "UNKNOWN")).upper(),
                            "signal_proof": provided.get("signal_proof"),
                            "signal_verified": bool(provided.get("signal_verified", False)),
                            "signal_verification_status": str(provided.get("signal_verification_status", "UNKNOWN")).upper(),
                            "capture_ts_ms": provided.get("capture_ts_ms", frame_capture_ts_ms),
                            "reason": str(provided.get("reason", "")),
                        }
                    else:
                        s_val = str(provided or "UNKNOWN").upper()
                        current_snapshot = {
                            "signal_state": s_val,
                            "signal_proof": None,
                            "signal_verified": False,
                            "signal_verification_status": "UNVERIFIED" if s_val in ("RED", "GREEN", "YELLOW") else "UNKNOWN",
                            "capture_ts_ms": frame_capture_ts_ms,
                            "reason": "callback_string_only",
                        }
                    current = current_snapshot["signal_state"]
                    if current != normalized_signal:
                        prev_vehicle_y.clear()
                    normalized_signal = current
                vehicle_result = None
                if tracker is not None:
                    vehicle_result = tracker.track(
                        proc_frame, persist=True, tracker="bytetrack.yaml",
                        conf=0.35, classes=list(TRAFFIC_CLASSES), verbose=False,
                    )[0]
                riders, with_helmets, without_helmets, plates, draw_items = _run_frame_detectors(
                    proc_frame, models, vehicle_result
                )
                matched_violations, matched_plate_indices = _match_violations(
                    without_helmets, riders, plates, proc_frame.shape
                )
                last_draw_items = list(draw_items)
                last_violation_count = len(matched_violations)
                timestamp = _format_timestamp(frame_idx, fps)

                # Always run OCR when a helmet violation has a matched plate; throttle general plate OCR
                frame_evidence_b64 = None
                for mv in matched_violations:
                    if mv["plate_box"] is not None:
                        plate_text, plate_b64 = _read_plate_ocr(src_frame, mv["plate_box"], proc_frame.shape)
                        if plate_text:
                            if frame_evidence_b64 is None:
                                frame_evidence_b64 = _encode_evidence_frame(proc_frame, last_draw_items)
                            _record_unique_plate(violations, {
                                "violation_type": "Without Helmet",
                                "vehicle_class": "motorcycle",
                                "signal_state": normalized_signal,
                                "signal_proof": current_snapshot.get("signal_proof"),
                                "signal_verified": bool(current_snapshot.get("signal_verified", False)),
                                "signal_verification_status": current_snapshot.get("signal_verification_status", "UNKNOWN"),
                                "capture_ts_ms": current_snapshot.get("capture_ts_ms", frame_capture_ts_ms),
                                "frame_offset_ms": frame_offset_ms,
                                "junction_id": str(junction_id),
                                "approach": str(approach).upper(),
                                "plate_text": plate_text,
                                "frame": frame_idx,
                                "timestamp": timestamp,
                                "confidence": round(mv["plate_conf"], 2),
                                "detection_confidence": round(mv["plate_conf"], 2),
                                "ocr_confidence": round(mv["plate_conf"], 2) if plate_text else 0.0,
                                "plate_image": plate_b64,
                                "evidence_image": frame_evidence_b64,
                            })

                # Signal-aware stop-line enforcement when traffic signal is RED
                if normalized_signal == "RED" and vehicle_result is not None:
                    boxes = vehicle_result.boxes
                    previous, prev_vehicle_y = prev_vehicle_y, {}
                    if boxes is not None and boxes.id is not None:
                        for xyxy, cls_id, tid_val, conf_val in zip(
                            boxes.xyxy.cpu().tolist(),
                            boxes.cls.cpu().tolist(),
                            boxes.id.cpu().tolist(),
                            boxes.conf.cpu().tolist(),
                        ):
                            if int(cls_id) not in (1, 2, 3, 5, 7):
                                continue
                            tid = int(tid_val)
                            vbox = tuple(int(v) for v in xyxy)
                            bottom_y = vbox[3]
                            prev_y = previous.get(tid)
                            prev_vehicle_y[tid] = bottom_y
                            vname = TRAFFIC_CLASSES.get(int(cls_id), ("vehicle", (0, 200, 0)))[0]

                            if (
                                prev_y is not None
                                and tid not in crossed_track_ids
                                and (
                                    (direction == "down" and prev_y < stop_line_y <= bottom_y)
                                    or (direction == "up" and prev_y > stop_line_y >= bottom_y)
                                )
                            ):
                                crossed_track_ids.add(tid)
                                last_violation_count += 1
                                last_draw_items.append((vbox, f"RED LIGHT VIOLATION #{tid}", (0, 0, 255)))
                                plate_match = _match_vehicle_plate(vbox, plates, out_w, out_h)
                                plate_text = ""
                                plate_b64 = ""
                                p_conf = float(conf_val)
                                if plate_match is not None:
                                    p_box, p_conf = plate_match
                                    plate_text, plate_b64 = _read_plate_ocr(src_frame, p_box, proc_frame.shape)
                                evidence = proc_frame.copy()
                                cv2.line(evidence, (0, stop_line_y), (out_w, stop_line_y), (0, 0, 255), 2)
                                frame_evidence_b64 = _encode_evidence_frame(evidence, last_draw_items)
                                violations.append({
                                    "violation_type": "Red Light Violation",
                                    "vehicle_class": vname,
                                    "signal_state": "RED",
                                    "signal_proof": current_snapshot.get("signal_proof"),
                                    "signal_verified": bool(current_snapshot.get("signal_verified", False)),
                                    "signal_verification_status": current_snapshot.get("signal_verification_status", "UNKNOWN"),
                                    "capture_ts_ms": current_snapshot.get("capture_ts_ms", frame_capture_ts_ms),
                                    "frame_offset_ms": frame_offset_ms,
                                    "junction_id": str(junction_id),
                                    "approach": str(approach).upper(),
                                    "tracking_id": str(tid),
                                    "plate_text": plate_text,
                                    "frame": frame_idx,
                                    "timestamp": timestamp,
                                    "confidence": round(p_conf, 2),
                                    "detection_confidence": round(float(conf_val), 2),
                                    "ocr_confidence": round(p_conf, 2) if plate_text else 0.0,
                                    "plate_image": plate_b64,
                                    "evidence_image": frame_evidence_b64,
                                })

                if frame_idx % ocr_stride == 0:
                    for p_idx, (p_box, p_conf) in enumerate(plates):
                        if p_idx in matched_plate_indices or p_conf < 0.50:
                            continue
                        plate_text, plate_b64 = _read_plate_ocr(src_frame, p_box, proc_frame.shape)
                        if plate_text:
                            if frame_evidence_b64 is None:
                                frame_evidence_b64 = _encode_evidence_frame(proc_frame, last_draw_items)
                            _record_unique_plate(observed_plates, {
                                "plate_text": plate_text,
                                "frame": frame_idx,
                                "timestamp": timestamp,
                                "confidence": round(p_conf, 2),
                                "plate_image": plate_b64,
                                "evidence_image": frame_evidence_b64,
                            })

            for box, label, color in last_draw_items:
                _draw_box(proc_frame, box, label, color)

            line_color = {"RED": (0, 0, 255), "GREEN": (0, 220, 100), "YELLOW": (0, 220, 255)}.get(normalized_signal, (160, 160, 160))
            cv2.line(proc_frame, (0, stop_line_y), (out_w, stop_line_y), line_color, 2)
            cv2.putText(
                proc_frame,
                f"STOP LINE | {junction_id} SIGNAL: {normalized_signal}",
                (16, max(24, stop_line_y - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                line_color,
                2,
            )

            hud = (
                f"{junction_id} [{normalized_signal}] | Violations: {len(violations)} "
                f"(Frame: {last_violation_count}) | Observed Plates: {len(observed_plates)}"
            )
            cv2.putText(proc_frame, hud, (16, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (0, 255, 255), 2)
            writer.write(proc_frame)
            frame_idx += 1
    finally:
        cap.release()
        writer.release()

    try:
        _transcode_to_h264(raw_output_path, output_path)
    except Exception:
        os.replace(raw_output_path, output_path)
    finally:
        if os.path.exists(raw_output_path):
            os.remove(raw_output_path)

    return {
        "frames_processed": frame_idx,
        "fps": round(fps, 2),
        "duration_seconds": round(frame_idx / max(1.0, fps), 2),
        "mode": models["mode"],
        "signal_state": normalized_signal,
        "junction_id": str(junction_id),
        "violations": violations,
        "observed_plates": observed_plates,
    }
