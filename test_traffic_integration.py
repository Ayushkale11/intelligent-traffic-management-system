"""Local regression checks. No database writes, external requests or model downloads."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np
import torch

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT / "Green Corridor/Vichaar2/backend"), str(ROOT / "TrafficVoilationMonitoring-main")]
import app
import detector


class CorridorTests(unittest.TestCase):
    def setUp(self):
        for cache in (app.CAMERA_DEMAND_STORE, app.LATEST_JUNCTION_SIGNALS, app.JUNCTION_CONTROLLERS):
            cache.clear()
        self.client = app.app.test_client()
        self.url = "/get-corridor-signals"
        self.feed = {"junction_id": "J0", "queues": {"N": 2}, "waits": {"N": 60}}

    def tick(self):
        response = self.client.post(self.url, json={"junctions": [{"id": 0, "n_queue": 0, "s_queue": 20}]})
        return response.get_json()["signals"][0]

    def test_feed_and_signal(self):
        self.client.post(self.url, json=self.feed)
        self.assertFalse(app.LATEST_JUNCTION_SIGNALS)
        decision = self.tick()
        self.assertEqual(decision["active_approach"], "N")
        self.assertEqual(decision["approach_queues"]["S"], 20)
        for approach, expected in (("N", "GREEN"), ("S", "RED")):
            state = self.client.get("/signal-state/J0?approach=" + approach).get_json()
            self.assertEqual(state["signal_state"], expected)
        app.LATEST_JUNCTION_SIGNALS["0"]["updated_at"] -= 10
        self.assertEqual(self.client.get("/signal-state/J0?approach=S").json["signal_state"], "UNKNOWN")

    def test_pause_expiry_and_invalid_data(self):
        self.client.post("/camera-demand", json=self.feed)
        self.client.post("/camera-demand/toggle", json={"enabled": False})
        self.client.post(self.url, json=self.feed)
        self.assertEqual(self.tick()["demand_source"], "simulated")
        app.CAMERA_DEMAND_STORE["0"]["updated_at"] -= 150
        self.client.post("/camera-demand/toggle", json={"enabled": True})
        self.assertEqual(self.tick()["demand_source"], "simulated")
        self.assertEqual(self.client.post(self.url, json={"queues": {"N": "nan"}}).status_code, 400)

    def test_emergency_priority(self):
        self.client.post(self.url, json=self.feed)
        result = self.client.post(self.url, json={
            "junctions": [{"id": 0, "lat": 1, "lng": 1}],
            "amb_active": True, "amb_lat": 1, "amb_lng": 1,
            "route_coordinates": [[1, 1], [1, 1.001]], "speed_mps": 10,
        }).json
        self.assertEqual(result["signals"][0]["mode"], "RULE_HARD_LOCK")


class CrossingTests(unittest.TestCase):
    def run_clip(self, signals, direction="down"):
        def tracked(y):
            boxes = SimpleNamespace(xyxy=torch.tensor([[10, 10, 60, y]]), cls=torch.tensor([2]),
                                    conf=torch.tensor([0.95]), id=torch.tensor([7]))
            return [SimpleNamespace(boxes=boxes)]

        with tempfile.TemporaryDirectory() as directory:
            src = directory + "/in.mp4"
            writer = cv2.VideoWriter(src, cv2.VideoWriter_fourcc(*"mp4v"), 10, (100, 100))
            for _ in signals:
                writer.write(np.zeros((100, 100, 3), np.uint8))
            writer.release()
            with patch.object(detector, "get_models", return_value={"mode": "custom"}), \
                 patch.object(detector, "YOLO") as yolo, \
                 patch.object(detector, "_run_frame_detectors", return_value=([], [], [], [], [])), \
                 patch.object(detector, "_transcode_to_h264", side_effect=OSError):
                yolo.return_value.track.side_effect = [tracked(y) for y in (40, 60, 40, 60)]
                return detector.process_video_file(
                    src, directory + "/out.mp4", frame_stride=1, stop_line_ratio=0.5,
                    direction=direction, signal_provider=iter(signals).__next__,
                )["violations"]

    def test_direction_dedup_and_unreadable_plate(self):
        events = self.run_clip(["RED"] * 4)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["frame"], 1)
        self.assertEqual(events[0]["plate_text"], "")
        self.assertEqual(self.run_clip(["RED"] * 4, "up")[0]["frame"], 2)

    def test_no_crossing_across_phase_change(self):
        for state in ("GREEN", "UNKNOWN"):
            self.assertFalse(self.run_clip([state, "RED"]))
            self.assertFalse(self.run_clip([state, state]))

    def test_distinct_offenses(self):
        events = [{"plate_text": "AB1234", "violation_type": "Red Light Violation", "confidence": 0.8}]
        detector._record_unique_plate(events, dict(events[0], violation_type="Without Helmet"))
        self.assertEqual(len(events), 2)


if __name__ == "__main__":
    unittest.main()
