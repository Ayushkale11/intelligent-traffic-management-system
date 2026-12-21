import base64
import os
import tempfile
import cv2
from flask import Flask, jsonify, request
from flask_cors import CORS
from detector import detect_image, get_models

app = Flask(__name__)
CORS(app)

# Preload models at startup
get_models()


@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"})


@app.route("/detect", methods=["POST"])
def detect_objects():
    if "image" not in request.files:
        return jsonify({"error": "No image file provided"}), 400

    image_file = request.files["image"]
    suffix = os.path.splitext(image_file.filename or "image.jpg")[1] or ".jpg"

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp_image:
        temp_image_path = temp_image.name

    try:
        image_file.save(temp_image_path)
        img = cv2.imread(temp_image_path)
        if img is None:
            return jsonify({"error": "Invalid or unreadable image file"}), 400

        result = detect_image(img)
        _, buffer = cv2.imencode(".jpg", result["annotated_image"], [cv2.IMWRITE_JPEG_QUALITY, 90])
        img_base64 = base64.b64encode(buffer).decode("utf-8")

        return jsonify({
            "image": img_base64,
            "number_plate_text": result["number_plate_text"],
            "violations": result["violations"],
            "observed_plates": result["observed_plates"],
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500
    finally:
        if os.path.exists(temp_image_path):
            try:
                os.remove(temp_image_path)
            except OSError:
                pass


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5003)
