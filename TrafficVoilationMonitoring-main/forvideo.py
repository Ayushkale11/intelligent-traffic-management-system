import os
import tempfile
import time
import uuid
from flask import Flask, jsonify, request, send_file
from flask_cors import CORS
from detector import BASE_DIR, get_models, process_video_file

app = Flask(__name__)
CORS(app)

PROCESSED_DIR = os.path.join(BASE_DIR, "processed_videos")
os.makedirs(PROCESSED_DIR, exist_ok=True)

# Preload models at startup
get_models()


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

    temp_in = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    temp_in_path = temp_in.name
    temp_in.close()

    video_id = f"{uuid.uuid4().hex}.mp4"
    out_path = os.path.join(PROCESSED_DIR, video_id)

    try:
        video_file.save(temp_in_path)
        result = process_video_file(temp_in_path, out_path)
        return jsonify({
            "video_id": video_id,
            "video_url": f"/video/{video_id}",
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


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5002)
