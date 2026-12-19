import os
import sys
import tempfile
import threading
import time
import uuid
import requests
from flask import Flask, jsonify, request, send_file
from flask_cors import CORS
from ultralytics import YOLO
from detector import BASE_DIR, VEHICLE_WEIGHTS, get_models, process_video_file

VD_DIR = os.path.join(os.path.dirname(BASE_DIR), "VD")
if VD_DIR not in sys.path:
    sys.path.insert(0, VD_DIR)

from camera_demand import analyze_video_demand

app = Flask(__name__)
CORS(app)

PROCESSED_DIR = os.path.join(BASE_DIR, "processed_videos")
GREEN_CORRIDOR_URL = os.environ.get("GREEN_CORRIDOR_URL", "http://127.0.0.1:5000")
DEFAULT_SAMPLE_VIDEO = os.path.join(BASE_DIR, "input", "traffic (1).mp4")
os.makedirs(PROCESSED_DIR, exist_ok=True)

_demand_lock = threading.Lock()
_demand_model = None


def _get_demand_model():
    """Dedicated YOLO instance for ByteTrack demand counting to avoid tracker collisions."""
    global _demand_model
    if _demand_model is None:
        _demand_model = YOLO(VEHICLE_WEIGHTS if os.path.exists(VEHICLE_WEIGHTS) else "yolov8n.pt")
    return _demand_model

# Preload models at startup
get_models()


def _resolve_signal_snapshot(requested_state, junction_id, approach="N", at_ts_ms=None, skew_ms=250, allow_live_wall_clock=False):
    """
    Resolve capture-time signal state from Green Corridor's signed historical audit chain.
    - Explicit manual values (RED/GREEN/YELLOW/ALL_RED) are ALWAYS marked UNVERIFIED.
    - Recorded clips without `at_ts_ms` NEVER substitute a live playback signal (fail closed: UNKNOWN).
    """
    val = str(requested_state or "AUTO").strip().upper()
    if val in ("RED", "GREEN", "YELLOW", "ALL_RED"):
        return {
            "signal_state": "RED" if val == "ALL_RED" else val,
            "raw_signal_state": val,
            "signal_proof": None,
            "signal_verified": False,
            "signal_verification_status": "UNVERIFIED",
            "reason": "manual_override_unverified",
            "capture_ts_ms": int(at_ts_ms) if at_ts_ms is not None else None,
            "clock_skew_ms": int(skew_ms),
            "ambiguous_transition": False,
        }

    if at_ts_ms is None:
        if not allow_live_wall_clock:
            return {
                "signal_state": "UNKNOWN",
                "raw_signal_state": "UNKNOWN",
                "signal_proof": None,
                "signal_verified": False,
                "signal_verification_status": "UNKNOWN",
                "reason": "missing_capture_timestamp",
                "capture_ts_ms": None,
                "clock_skew_ms": int(skew_ms),
                "ambiguous_transition": False,
            }
        capture_ms = int(time.time() * 1000)
    else:
        capture_ms = int(at_ts_ms)

    try:
        params = {
            "approach": approach,
            "at_ts_ms": capture_ms,
            "skew_ms": int(skew_ms),
            "max_stale_ms": 60000,
        }
        resp = requests.get(
            f"{GREEN_CORRIDOR_URL}/signal-state/{junction_id}",
            params=params,
            timeout=0.8,
        )
        if resp.status_code == 200:
            payload = resp.json()
            state = str(payload.get("signal_state", "UNKNOWN")).upper()
            v_status = str(payload.get("verification_status", "UNKNOWN")).upper()
            proof = payload.get("signal_proof")
            ambiguous = bool(payload.get("ambiguous_transition", False))
            if state == "ALL_RED":
                norm = "RED"
            elif state in ("RED", "GREEN", "YELLOW"):
                norm = state
            else:
                norm = "UNKNOWN"
            verified = (v_status == "VERIFIED") and bool(proof) and not ambiguous and norm in ("RED", "GREEN", "YELLOW")
            return {
                "signal_state": norm,
                "raw_signal_state": state,
                "ambiguous_transition": ambiguous,
                "signal_proof": proof if verified or ambiguous else None,
                "signal_verified": verified,
                "signal_verification_status": v_status,
                "reason": str(payload.get("reason", "")),
                "capture_ts_ms": capture_ms,
                "clock_skew_ms": int(skew_ms),
            }
    except Exception:
        pass
    return {
        "signal_state": "UNKNOWN",
        "raw_signal_state": "UNKNOWN",
        "signal_proof": None,
        "signal_verified": False,
        "signal_verification_status": "UNKNOWN",
        "reason": "audit_lookup_unavailable",
        "capture_ts_ms": capture_ms,
        "clock_skew_ms": int(skew_ms),
        "ambiguous_transition": False,
    }


def _resolve_signal_state(requested_state, junction_id, approach="N", at_ts_ms=None, skew_ms=250):
    """Resolve capture-time signal state from Green Corridor (returns UNKNOWN without capture timestamp)."""
    return _resolve_signal_snapshot(requested_state, junction_id, approach=approach, at_ts_ms=at_ts_ms, skew_ms=skew_ms)["signal_state"]


def _cleanup_old_videos(max_age_seconds=3600):
    now = time.time()
    for name in os.listdir(PROCESSED_DIR):
        path = os.path.join(PROCESSED_DIR, name)
        if os.path.isfile(path) and (now - os.path.getmtime(path)) > max_age_seconds:
            try:
                os.remove(path)
            except OSError:
                pass


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/process_video", methods=["POST"])
def process_video():
    if "video" not in request.files:
        return jsonify({"error": "No video file provided"}), 400

    _cleanup_old_videos()
    video_file = request.files["video"]
    suffix = os.path.splitext(video_file.filename or "input.mp4")[1] or ".mp4"

    junction_id = (request.form.get("junction_id") or "J0").strip()
    approach = (request.form.get("approach") or "N").strip().upper()
    mode = (request.form.get("signal_state") or "AUTO").strip().upper()
    direction = request.form.get("direction", "down")
    if mode == "ALL_RED":
        mode = "RED"
    if mode not in ("AUTO", "RED", "GREEN", "YELLOW") or approach not in ("N", "S", "E", "W") or direction not in ("up", "down"):
        return jsonify(error="Invalid signal, approach or crossing direction"), 400

    temp_in = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    temp_in_path = temp_in.name
    temp_in.close()

    video_id = f"{uuid.uuid4().hex}.mp4"
    out_path = os.path.join(PROCESSED_DIR, video_id)

    start_ts_raw = request.form.get("video_start_ts_ms")
    video_start_ts_ms = None
    if start_ts_raw not in (None, ""):
        try:
            video_start_ts_ms = int(start_ts_raw)
        except (TypeError, ValueError):
            return jsonify(error="video_start_ts_ms must be an integer epoch millisecond timestamp"), 400
    try:
        clock_skew_ms = max(0, min(5000, int(request.form.get("clock_skew_ms", 250))))
    except (TypeError, ValueError):
        return jsonify(error="clock_skew_ms must be an integer"), 400
    allow_live_clock = str(request.form.get("live_capture", "false")).lower() == "true"

    last_snapshot = _resolve_signal_snapshot(
        mode, junction_id, approach, at_ts_ms=video_start_ts_ms, skew_ms=clock_skew_ms, allow_live_wall_clock=allow_live_clock
    )

    def capture_time_signal(frame_ts_ms=None):
        nonlocal last_snapshot
        last_snapshot = _resolve_signal_snapshot(
            "AUTO", junction_id, approach, at_ts_ms=frame_ts_ms, skew_ms=clock_skew_ms, allow_live_wall_clock=allow_live_clock
        )
        return last_snapshot

    try:
        stop_line_ratio = min(0.95, max(0.2, float(request.form.get("stop_line_ratio", 0.85))))
    except (TypeError, ValueError):
        stop_line_ratio = 0.85

    try:
        video_file.save(temp_in_path)
        result = process_video_file(
            temp_in_path,
            out_path,
            signal_state=mode,
            signal_provider=capture_time_signal if mode == "AUTO" else None,
            direction=direction,
            approach=approach,
            junction_id=junction_id,
            stop_line_ratio=stop_line_ratio,
            video_start_ts_ms=video_start_ts_ms,
        )
        return jsonify({
            "video_id": video_id,
            "video_url": f"/video/{video_id}",
            "approach": approach,
            "video_start_ts_ms": video_start_ts_ms,
            "signal_proof": last_snapshot.get("signal_proof"),
            "signal_verified": bool(last_snapshot.get("signal_verified", False)),
            "signal_verification_status": last_snapshot.get("signal_verification_status", "UNKNOWN"),
            "capture_ts_ms": last_snapshot.get("capture_ts_ms"),
            "clock_skew_ms": clock_skew_ms,
            **result,
        })
    except Exception as exc:
        if os.path.exists(out_path):
            try:
                os.remove(out_path)
            except OSError:
                pass
        return jsonify({"error": str(exc)}), 500
    finally:
        if os.path.exists(temp_in_path):
            try:
                os.remove(temp_in_path)
            except OSError:
                pass


@app.route("/video/<video_id>", methods=["GET"])
def get_processed_video(video_id):
    safe_name = os.path.basename(video_id)
    path = os.path.join(PROCESSED_DIR, safe_name)
    if not os.path.exists(path):
        return jsonify({"error": "Processed video not found"}), 404
    return send_file(path, mimetype="video/mp4", conditional=True)


@app.route("/analyze_demand", methods=["POST"])
def analyze_demand():
    """Extract N/S/E/W queue counts from uploaded or sample footage and push to Green Corridor."""
    temp_in_path = None
    data = request.get_json(silent=True) or {}
    junction_id = request.form.get("junction_id", data.get("junction_id", 0))
    try:
        junction_id = int(junction_id)
    except (TypeError, ValueError):
        pass
    try:
        max_frames = int(request.form.get("max_frames", data.get("max_frames", 45)))
        frame_stride = int(request.form.get("frame_stride", data.get("frame_stride", 3)))
    except (ValueError, TypeError):
        return jsonify(error="Frame limit and stride must be integers"), 400
    push_enabled = str(request.form.get("push", data.get("push", True))).lower() != "false"

    try:
        if "video" in request.files:
            vf = request.files["video"]
            suffix = os.path.splitext(vf.filename or "sample.mp4")[1] or ".mp4"
            tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
            temp_in_path = tmp.name
            tmp.close()
            vf.save(temp_in_path)
            source_path = temp_in_path
        else:
            source_path = DEFAULT_SAMPLE_VIDEO

        if not os.path.exists(source_path):
            return jsonify({"error": f"Sample video not found: {source_path}"}), 404

        push_url = f"{GREEN_CORRIDOR_URL}/get-corridor-signals" if push_enabled else None

        with _demand_lock:
            result = analyze_video_demand(
                video_path=source_path,
                model=_get_demand_model(),
                junction_id=junction_id,
                max_frames=max(1, min(max_frames, 180)),
                frame_stride=max(1, min(frame_stride, 10)),
                push_url=push_url,
                source_name="uploaded clip" if temp_in_path else None,
            )
        return jsonify({"status": "ok", **result})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500
    finally:
        if temp_in_path and os.path.exists(temp_in_path):
            try:
                os.remove(temp_in_path)
            except OSError:
                pass


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)
