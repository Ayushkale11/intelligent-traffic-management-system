import os
import math
import time
from flask import Flask, request, jsonify
import requests
from flask_cors import CORS
import numpy as np

app = Flask(__name__)
CORS(app)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ENFORCEMENT_API_URL = os.environ.get("ENFORCEMENT_API_URL", "http://127.0.0.1:3000")
CAMERA_DEMAND_TTL_S = 120.0
SIGNAL_TTL_S = 5.0

# ── Fair, Density-Based 4-Approach Signal Timing Configuration ─────────────
APPROACHES = ("N", "S", "E", "W")
APPROACH_LABELS = {
    "N": "North",
    "S": "South",
    "E": "East",
    "W": "West",
}
APPROACH_TO_ACTION = {
    "N": 0,
    "S": 1,
    "E": 2,
    "W": 3,
}

# Configurable timing and fairness parameters (durations in seconds)
SIGNAL_CONFIG = {
    "min_green_s": 6.0,            # minimum green turn duration
    "max_green_s": 30.0,           # maximum green turn duration
    "max_wait_s": 45.0,            # max red wait before starvation fairness priority triggers
    "queue_weight": 1.0,           # demand rank weight per queued vehicle
    "wait_weight": 0.15,           # demand rank weight per second waited
    "saturation_queue": 25.0,      # queue size that scales up to max_green_s
    "low_demand_queue": 1.0,       # nearly empty threshold capped at min_green_s
    "skip_empty_approaches": True, # skip 0-queue approaches when others have traffic
    "early_gap_out": True,         # end active phase early after min_green_s once queue empties
    "default_dt_s": 1.0,           # fallback tick interval when dt_s is not supplied
}

# Per-junction live controller state (keyed by junction id)
JUNCTION_CONTROLLERS = {}

# Live camera-derived demand per junction (pushed by VD/camera_demand.py or /analyze_demand)
CAMERA_DEMAND_STORE = {}

# Latest signal decisions per junction (queried by TrafficVoilationMonitoring for signal-aware enforcement)
LATEST_JUNCTION_SIGNALS = {}

# ── Green Corridor proximity thresholds (metres) ──────────────────────────
AMBULANCE_WAVE_M  = 450   # green-wave pre-emption zone ahead of ambulance
AMBULANCE_CLOSE_M = 180   # flush queue ahead of ambulance (rule override)
AMBULANCE_AT_M    = 50    # hard green lock at junction
PASSED_RELEASE_M  = 25    # release junction to normal scheduling once >25m behind ambulance
ROUTE_CORRIDOR_M = 40.0   # junctions must sit within this distance of the remaining route
PREEMPT_ETA_S = 14.0      # request a green override about 12–15 seconds before arrival

ACTION_NAMES = {
    0: "NS_STRAIGHT",
    1: "NS_LEFT",
    2: "EW_STRAIGHT",
    3: "EW_LEFT",
}


def haversine(lat1, lng1, lat2, lng2):
    """Great-circle distance in metres."""
    R = 6371000.0
    phi1, phi2 = np.radians(lat1), np.radians(lat2)
    dphi = np.radians(lat2 - lat1)
    dlambda = np.radians(lng2 - lng1)
    a = np.sin(dphi / 2) ** 2 + np.cos(phi1) * np.cos(phi2) * np.sin(dlambda / 2) ** 2
    return float(R * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a)))


def route_junction_position(route, lat, lng):
    """Return (cross-track metres, remaining route metres, segment heading) for a junction."""
    if len(route) < 2:
        return None
    cumulative = 0.0
    best = None
    for start, end in zip(route, route[1:]):
        seg_len = haversine(start[0], start[1], end[0], end[1])
        if seg_len <= 0.01:
            continue
        # Local tangent-plane projection is accurate for these short route segments.
        scale_x = np.cos(np.radians((start[0] + end[0] + lat) / 3.0))
        dx = (end[1] - start[1]) * scale_x
        dy = end[0] - start[0]
        px = (lng - start[1]) * scale_x
        py = lat - start[0]
        denom = dx * dx + dy * dy
        fraction = min(1.0, max(0.0, (px * dx + py * dy) / denom)) if denom else 0.0
        projected_lat = start[0] + fraction * (end[0] - start[0])
        projected_lng = start[1] + fraction * (end[1] - start[1])
        cross_track = haversine(lat, lng, projected_lat, projected_lng)
        along = cumulative + fraction * seg_len
        seg_heading = (float(np.degrees(np.arctan2(dx, dy))) + 360.0) % 360.0
        if best is None or cross_track < best[0]:
            best = (cross_track, along, seg_heading)
        cumulative += seg_len
    return best


def is_junction_ahead(amb_lat, amb_lng, amb_heading, j_lat, j_lng, distance_m):
    """
    Returns True if the junction is ahead of (or very close to) the ambulance,
    False if the ambulance has already passed it.
    """
    if distance_m <= PASSED_RELEASE_M:
        return True
    rad = np.radians(amb_heading % 360.0)
    # Heading: 0=North (+lat), 90=East (+lng)
    h_north = np.cos(rad)
    h_east = np.sin(rad)
    d_north = j_lat - amb_lat
    d_east = (j_lng - amb_lng) * np.cos(np.radians(amb_lat))
    return (h_north * d_north + h_east * d_east) >= 0.0


def ambulance_direction(amb_heading):
    """Return dashboard action (0=NS_STRAIGHT, 2=EW_STRAIGHT) for ambulance heading."""
    heading = amb_heading % 360.0
    if (45.0 <= heading < 135.0) or (225.0 <= heading < 315.0):
        return 2  # EW_STRAIGHT
    return 0      # NS_STRAIGHT


def ambulance_incoming_approach(amb_heading):
    """Return the approach ('N','S','E','W') from which the ambulance enters the junction."""
    heading = amb_heading % 360.0
    if 45.0 <= heading < 135.0:
        return "W"  # moving East, entering from West
    if 135.0 <= heading < 225.0:
        return "N"  # moving South, entering from North
    if 225.0 <= heading < 315.0:
        return "E"  # moving West, entering from East
    return "S"      # moving North, entering from South


def corridor_green_approaches(direction_action):
    """Return approaches cleared for emergency corridor override."""
    return ["N", "S"] if int(direction_action) in (0, 1) else ["E", "W"]


def resolve_signal_config(overrides=None):
    """Return validated signal timing config, optionally merged with overrides."""
    cfg = dict(SIGNAL_CONFIG)
    if isinstance(overrides, dict):
        for key in cfg:
            if key in overrides and overrides[key] is not None:
                if isinstance(cfg[key], bool):
                    cfg[key] = bool(overrides[key])
                else:
                    try:
                        cfg[key] = float(overrides[key])
                    except (TypeError, ValueError):
                        pass
    cfg["min_green_s"] = max(1.0, float(cfg["min_green_s"]))
    cfg["max_green_s"] = max(cfg["min_green_s"], float(cfg["max_green_s"]))
    cfg["max_wait_s"] = max(1.0, float(cfg["max_wait_s"]))
    cfg["low_demand_queue"] = max(0.0, float(cfg["low_demand_queue"]))
    cfg["saturation_queue"] = max(cfg["low_demand_queue"] + 1.0, float(cfg["saturation_queue"]))
    cfg["queue_weight"] = max(0.0, float(cfg["queue_weight"]))
    cfg["wait_weight"] = max(0.0, float(cfg["wait_weight"]))
    cfg["default_dt_s"] = max(0.1, float(cfg["default_dt_s"]))
    return cfg


def extract_approach_inputs(j):
    """Extract N/S/E/W queue counts and wait seconds from a junction payload."""
    queues = {}
    waits = {}
    for a in APPROACHES:
        key = a.lower()
        try:
            queues[a] = max(0.0, float(j.get(f"{key}_queue", 0.0)))
        except (TypeError, ValueError):
            queues[a] = 0.0
        try:
            waits[a] = max(0.0, float(j.get(f"{key}_wait", 0.0)))
        except (TypeError, ValueError):
            waits[a] = 0.0
    return queues, waits


def compute_green_duration(queue, cfg, all_empty=False):
    """
    Compute density-based green duration clamped to [min_green_s, max_green_s].
    Empty approaches are skipped (0s) unless all approaches are empty; nearly empty
    approaches (<= low_demand_queue) always receive only min_green_s.
    """
    min_g = cfg["min_green_s"]
    max_g = cfg["max_green_s"]
    low_q = cfg["low_demand_queue"]
    sat_q = cfg["saturation_queue"]

    if queue <= 0.0:
        if all_empty or not cfg.get("skip_empty_approaches", True):
            return round(min_g, 1)
        return 0.0

    if queue <= low_q:
        return round(min_g, 1)

    ratio = min(1.0, max(0.0, (queue - low_q) / (sat_q - low_q)))
    return round(min_g + (max_g - min_g) * ratio, 1)


def build_approach_schedule(queues, waits, cfg, last_approach=None):
    """
    Rank N/S/E/W approaches by traffic demand (queue + wait) with max-wait starvation
    protection and compute bounded density-based green durations.
    """
    all_empty = all(queues[a] <= 0.0 for a in APPROACHES)
    last_idx = APPROACHES.index(last_approach) if last_approach in APPROACHES else -1

    entries = []
    for idx, a in enumerate(APPROACHES):
        q = queues[a]
        w = waits[a] if q > 0.0 else 0.0
        is_empty = q <= 0.0
        starving = (not is_empty) and (w >= cfg["max_wait_s"])
        demand_score = 0.0 if is_empty else round(
            q * cfg["queue_weight"] + w * cfg["wait_weight"], 3
        )
        duration_s = compute_green_duration(q, cfg, all_empty=all_empty)
        rr_offset = (idx - (last_idx + 1)) % len(APPROACHES)

        entries.append({
            "approach": a,
            "label": APPROACH_LABELS[a],
            "queue": round(q, 1),
            "wait_s": round(w, 1),
            "demand_score": demand_score,
            "green_duration_s": duration_s,
            "starvation_boosted": starving,
            "skipped": duration_s <= 0.0,
            "_sort_key": (
                0 if is_empty else 1,
                1 if starving else 0,
                w if starving else 0.0,
                demand_score,
                -rr_offset,
            ),
        })

    entries.sort(key=lambda item: item["_sort_key"], reverse=True)
    for rank, item in enumerate(entries, start=1):
        item["rank"] = rank
        item.pop("_sort_key", None)
    return entries


def _new_junction_state():
    return {
        "active_approach": None,
        "last_approach": None,
        "phase_duration_s": 0.0,
        "elapsed_in_phase_s": 0.0,
        "wait_s": {a: 0.0 for a in APPROACHES},
        "max_wait_triggered": False,
        "was_emergency": False,
    }


def step_density_controller(junction_id, queues, payload_waits, dt_s, cfg, stateful=True):
    """
    Advance or initialize the fair 4-approach density-based scheduler for a junction.
    Recalculates the schedule after each phase using updated queue and wait data.
    """
    if not stateful:
        schedule = build_approach_schedule(queues, payload_waits, cfg)
        winner = schedule[0]
        active = winner["approach"]
        phase_dur = max(cfg["min_green_s"], winner["green_duration_s"])
        return {
            "active_approach": active,
            "green_approaches": [active],
            "action": APPROACH_TO_ACTION[active],
            "phase_duration_s": round(phase_dur, 1),
            "elapsed_green_s": 0.0,
            "remaining_green_s": round(phase_dur, 1),
            "max_wait_triggered": bool(winner["starvation_boosted"]),
            "approach_queues": {a: round(queues[a], 1) for a in APPROACHES},
            "approach_waits": {a: round(0.0 if a == active else (payload_waits[a] if queues[a] > 0 else 0.0), 1) for a in APPROACHES},
            "schedule": schedule,
        }

    state = JUNCTION_CONTROLLERS.get(junction_id)
    is_new = state is None
    if is_new:
        state = _new_junction_state()
        JUNCTION_CONTROLLERS[junction_id] = state
        for a in APPROACHES:
            state["wait_s"][a] = payload_waits[a] if queues[a] > 0.0 else 0.0

    need_recalculate = is_new or state["was_emergency"] or (state["active_approach"] is None)

    if not need_recalculate:
        active = state["active_approach"]
        state["elapsed_in_phase_s"] += dt_s
        for a in APPROACHES:
            if a == active:
                state["wait_s"][a] = 0.0
            elif queues[a] > 0.0:
                state["wait_s"][a] = max(state["wait_s"][a] + dt_s, payload_waits[a])
            else:
                state["wait_s"][a] = 0.0

        active_emptied = (
            cfg.get("early_gap_out", True)
            and state["elapsed_in_phase_s"] >= cfg["min_green_s"]
            and queues[active] <= 0.0
            and any(queues[a] > 0.0 for a in APPROACHES if a != active)
        )
        if state["elapsed_in_phase_s"] >= state["phase_duration_s"] or active_emptied:
            need_recalculate = True

    if need_recalculate:
        if state["was_emergency"]:
            for a in APPROACHES:
                if queues[a] <= 0.0:
                    state["wait_s"][a] = 0.0
                else:
                    state["wait_s"][a] = max(state["wait_s"][a], payload_waits[a])
        schedule = build_approach_schedule(
            queues, state["wait_s"], cfg, last_approach=state["active_approach"]
        )
        winner = schedule[0]
        active = winner["approach"]
        state["last_approach"] = state["active_approach"]
        state["active_approach"] = active
        state["phase_duration_s"] = max(cfg["min_green_s"], winner["green_duration_s"])
        state["elapsed_in_phase_s"] = 0.0
        state["wait_s"][active] = 0.0
        state["max_wait_triggered"] = bool(winner["starvation_boosted"])
        state["was_emergency"] = False
    else:
        active = state["active_approach"]
        schedule = build_approach_schedule(
            queues, state["wait_s"], cfg, last_approach=state["active_approach"]
        )

    remaining = max(0.0, state["phase_duration_s"] - state["elapsed_in_phase_s"])
    for item in schedule:
        item["is_active"] = item["approach"] == active

    return {
        "active_approach": active,
        "green_approaches": [active],
        "action": APPROACH_TO_ACTION[active],
        "phase_duration_s": round(state["phase_duration_s"], 1),
        "elapsed_green_s": round(state["elapsed_in_phase_s"], 1),
        "remaining_green_s": round(remaining, 1),
        "max_wait_triggered": state["max_wait_triggered"],
        "approach_queues": {a: round(queues[a], 1) for a in APPROACHES},
        "approach_waits": {a: round(state["wait_s"][a], 1) for a in APPROACHES},
        "schedule": schedule,
    }


def record_emergency_override(junction_id, green_approaches, dt_s, queues, payload_waits, cfg):
    """Track red-wait times during ambulance override so normal scheduling resumes fairly."""
    state = JUNCTION_CONTROLLERS.get(junction_id)
    if state is None:
        state = _new_junction_state()
        JUNCTION_CONTROLLERS[junction_id] = state
    state["was_emergency"] = True
    green_set = set(green_approaches)
    for a in APPROACHES:
        if a in green_set:
            state["wait_s"][a] = 0.0
        elif queues[a] > 0.0:
            state["wait_s"][a] = max(state["wait_s"][a] + dt_s, payload_waits[a])
        else:
            state["wait_s"][a] = 0.0

    schedule = build_approach_schedule(queues, state["wait_s"], cfg)
    for item in schedule:
        item["is_active"] = item["approach"] in green_set

    return {
        "approach_queues": {a: round(queues[a], 1) for a in APPROACHES},
        "approach_waits": {a: round(state["wait_s"][a], 1) for a in APPROACHES},
        "schedule": schedule,
    }


def normal_mode_and_reason(density_state, prefix=""):
    """Format mode string and human-readable reason for normal density scheduling."""
    active_label = APPROACH_LABELS[density_state["active_approach"]]
    rem = density_state["remaining_green_s"]
    dur = density_state["phase_duration_s"]
    if density_state["max_wait_triggered"]:
        mode = "DENSITY_MAX_WAIT"
        detail = f"Max-wait fairness priority: {active_label} green ({rem:.1f}s/{dur:.1f}s)"
    else:
        mode = "DENSITY_FAIR"
        detail = f"Density schedule: {active_label} green ({rem:.1f}s/{dur:.1f}s)"
    return mode, f"{prefix}{detail}" if prefix else detail


def decide_junction_signal(j_lat, j_lng, amb_lat, amb_lng, amb_heading, amb_active, density_state):
    """Apply green-corridor wave logic on top of the fair 4-approach density schedule."""
    distance = haversine(amb_lat, amb_lng, j_lat, j_lng)
    ahead = is_junction_ahead(amb_lat, amb_lng, amb_heading, j_lat, j_lng, distance) if amb_active else False
    normal_action = density_state["action"]
    normal_mode, normal_reason = normal_mode_and_reason(density_state)

    if not amb_active:
        return normal_action, normal_mode, normal_reason, distance, False, density_state["green_approaches"], density_state["active_approach"]

    if not ahead:
        return normal_action, normal_mode, f"Ambulance passed ({distance:.0f}m behind) — {normal_reason}", distance, False, density_state["green_approaches"], density_state["active_approach"]

    if distance > AMBULANCE_WAVE_M:
        return normal_action, normal_mode, f"Ambulance {distance:.0f}m ahead — {normal_reason}", distance, True, density_state["green_approaches"], density_state["active_approach"]

    rule_action = ambulance_direction(amb_heading)
    rule_approaches = corridor_green_approaches(rule_action)
    rule_axis = "NS" if rule_action == 0 else "EW"

    if distance <= AMBULANCE_AT_M:
        return rule_action, "RULE_HARD_LOCK", f"Ambulance {distance:.0f}m ahead — HARD GREEN LOCK", distance, True, rule_approaches, rule_axis

    if distance <= AMBULANCE_CLOSE_M:
        return rule_action, "RULE_OVERRIDE", f"Ambulance {distance:.0f}m ahead — flushing queue for green corridor", distance, True, rule_approaches, rule_axis

    # Zone 2: Green-wave pre-emption (180m - 450m ahead)
    needed_approach = ambulance_incoming_approach(amb_heading)
    if needed_approach in density_state["green_approaches"]:
        return normal_action, "DENSITY_AMBULANCE_AWARE", f"Ambulance {distance:.0f}m ahead — {APPROACH_LABELS[needed_approach]} green aligns with wave", distance, True, density_state["green_approaches"], density_state["active_approach"]

    return rule_action, "RULE_OVERRIDE", f"Ambulance {distance:.0f}m ahead — green-wave pre-emption", distance, True, rule_approaches, rule_axis


@app.route("/signal-config", methods=["GET", "POST"])
def signal_config():
    """Inspect or update density-based signal timing parameters."""
    if request.method == "POST":
        updated = resolve_signal_config(request.json or {})
        SIGNAL_CONFIG.update(updated)
    return jsonify({"config": dict(SIGNAL_CONFIG)})


@app.route("/get-route", methods=["POST"])
def get_route():
    data = request.json
    start = data["start"]
    end = data["end"]

    url = (
        f"https://router.project-osrm.org/route/v1/driving/"
        f"{start['lng']},{start['lat']};{end['lng']},{end['lat']}"
        f"?overview=full&geometries=geojson"
    )
    response = requests.get(url, timeout=15)
    print("OSRM STATUS:", response.status_code)
    return jsonify(response.json())


@app.route("/get-signal", methods=["POST"])
def get_signal():
    data = request.json or {}
    j_lat = float(data.get("junction_lat", 0))
    j_lng = float(data.get("junction_lng", 0))
    amb_lat = float(data.get("amb_lat", 0))
    amb_lng = float(data.get("amb_lng", 0))
    amb_heading = float(data.get("amb_heading", 0))
    amb_active = bool(data.get("amb_active", False))

    cfg = resolve_signal_config(data.get("config"))
    try:
        dt_s = max(0.1, float(data.get("dt_s", cfg["default_dt_s"])))
    except (TypeError, ValueError):
        dt_s = cfg["default_dt_s"]

    queues, waits = extract_approach_inputs(data)
    has_id = "id" in data and data["id"] is not None
    junction_id = data["id"] if has_id else f"single_{j_lat:.5f}_{j_lng:.5f}"

    # Allow stateless single-shot evaluation when neither id nor dt_s is passed
    stateful = has_id or ("dt_s" in data)
    density_state = step_density_controller(
        junction_id, queues, waits, dt_s, cfg, stateful=stateful
    )

    action, mode, reason, distance, ahead, green_approaches, active_approach = decide_junction_signal(
        j_lat, j_lng, amb_lat, amb_lng, amb_heading, amb_active, density_state
    )

    is_override = mode in ("RULE_HARD_LOCK", "RULE_OVERRIDE")
    if is_override and stateful:
        override_info = record_emergency_override(
            junction_id, green_approaches, dt_s, queues, waits, cfg
        )
        approach_waits = override_info["approach_waits"]
        schedule = override_info["schedule"]
        phase_duration_s = None
        elapsed_green_s = None
        remaining_green_s = None
        max_wait_triggered = False
    else:
        approach_waits = density_state["approach_waits"]
        schedule = density_state["schedule"]
        phase_duration_s = density_state["phase_duration_s"]
        elapsed_green_s = density_state["elapsed_green_s"]
        remaining_green_s = density_state["remaining_green_s"]
        max_wait_triggered = density_state["max_wait_triggered"]

    return jsonify({
        "action": action,
        "action_name": ACTION_NAMES[action],
        "mode": mode,
        "reason": reason,
        "distance_m": round(distance, 1),
        "ahead": ahead,
        "active_approach": active_approach,
        "green_approaches": green_approaches,
        "phase_duration_s": phase_duration_s,
        "elapsed_green_s": elapsed_green_s,
        "remaining_green_s": remaining_green_s,
        "max_wait_triggered": max_wait_triggered,
        "approach_queues": density_state["approach_queues"],
        "approach_waits": approach_waits,
        "schedule": schedule,
    })


@app.route("/get-corridor-signals", methods=["POST"])
def get_corridor_signals():
    """Batched multi-junction fair density-based scheduling + green-wave ambulance priority."""
    data = request.json or {}
    amb_lat = float(data.get("amb_lat", 0))
    amb_lng = float(data.get("amb_lng", 0))
    amb_heading = float(data.get("amb_heading", 0))
    amb_active = bool(data.get("amb_active", False))
    # A camera publishes observations only. The dashboard advances the controller
    # clock with route context, so a feed cannot cancel emergency priority.
    if "queues" in data and "junctions" not in data:
        return camera_demand()
    junctions = data.get("junctions", [])
    route = data.get("route_coordinates", [])
    cfg = resolve_signal_config(data.get("config"))
    try:
        dt_s = max(0.1, float(data.get("dt_s", cfg["default_dt_s"])))
    except (TypeError, ValueError):
        dt_s = cfg["default_dt_s"]
    try:
        speed_mps = max(0.5, min(float(data.get("speed_mps", 0)), 40.0))
    except (TypeError, ValueError):
        speed_mps = 0.5

    # Route geometry is authoritative: only route junctions enter the ambulance
    # green-wave check so parallel streets keep normal fair density control.
    route_positions = {}
    if amb_active and len(route) >= 2:
        for idx, j in enumerate(junctions):
            try:
                position = route_junction_position(route, float(j["lat"]), float(j["lng"]))
            except (KeyError, TypeError, ValueError):
                continue
            if position and position[0] <= ROUTE_CORRIDOR_M:
                route_positions[idx] = position

    signals = []
    active_wave_count = 0
    max_wait_active_count = 0
    next_ahead = None

    for idx, j in enumerate(junctions):
        j_id = j.get("id", idx)
        j_lat = float(j.get("lat", 0))
        j_lng = float(j.get("lng", 0))
        distance = haversine(amb_lat, amb_lng, j_lat, j_lng)
        position = route_positions.get(idx)
        on_route = position is not None
        route_distance = position[1] if on_route else None
        junction_heading = position[2] if on_route else amb_heading
        eta_s = route_distance / speed_mps if on_route else None

        queues, waits = extract_approach_inputs(j)
        cam_entry = CAMERA_DEMAND_STORE.get(str(j_id))
        demand_source = "simulated"
        cam_queues = {}
        if (
            cam_entry
            and cam_entry.get("enabled", True)
            and (time.time() - cam_entry.get("updated_at", 0)) <= CAMERA_DEMAND_TTL_S
        ):
            cam_queues = cam_entry.get("queues", {})
            for a in APPROACHES:
                if a in cam_queues:
                    queues[a] = max(0.0, float(cam_queues[a]))
                    waits[a] = cam_entry["waits"].get(a, 0.0)
            demand_source = f"camera:{cam_entry.get('source', 'live')}"
        # Drop simulated waiting history when an approach first switches to a camera.
        controller = JUNCTION_CONTROLLERS.get(j_id)
        prior = LATEST_JUNCTION_SIGNALS.get(str(j_id), {})
        if controller:
            for a in cam_queues.keys() - set(prior.get("camera_approaches", [])):
                controller["wait_s"][a] = 0.0
        ahead = bool(amb_active and on_route)

        if amb_active and on_route and eta_s <= PREEMPT_ETA_S:
            direction = ambulance_direction(junction_heading)
            action = direction
            mode = "RULE_HARD_LOCK" if distance <= AMBULANCE_AT_M else "RULE_OVERRIDE"
            reason = f"Ambulance ETA {eta_s:.1f}s — route green-wave pre-emption"
            green_approaches = corridor_green_approaches(direction)
            active_approach = "NS" if direction == 0 else "EW"
            override_info = record_emergency_override(
                j_id, green_approaches, dt_s, queues, waits, cfg
            )
            phase_duration_s = None
            elapsed_green_s = None
            remaining_green_s = None
            max_wait_triggered = False
            approach_queues = override_info["approach_queues"]
            approach_waits = override_info["approach_waits"]
            schedule = override_info["schedule"]
        else:
            density_state = step_density_controller(
                j_id, queues, waits, dt_s, cfg, stateful=True
            )
            action = density_state["action"]
            active_approach = density_state["active_approach"]
            green_approaches = density_state["green_approaches"]
            mode, reason = normal_mode_and_reason(density_state)
            phase_duration_s = density_state["phase_duration_s"]
            elapsed_green_s = density_state["elapsed_green_s"]
            remaining_green_s = density_state["remaining_green_s"]
            max_wait_triggered = density_state["max_wait_triggered"]
            approach_queues = density_state["approach_queues"]
            approach_waits = density_state["approach_waits"]
            schedule = density_state["schedule"]

            if amb_active and on_route and eta_s <= 30.0:
                needed_approach = ambulance_incoming_approach(junction_heading)
                if needed_approach in green_approaches:
                    mode = "DENSITY_AMBULANCE_AWARE"
                    reason = (
                        f"On route (ETA {eta_s:.1f}s) — "
                        f"{APPROACH_LABELS[needed_approach]} green aligns with wave"
                    )
                else:
                    reason = f"On route (ETA {eta_s:.1f}s) — {reason}"

        if mode in ("RULE_HARD_LOCK", "RULE_OVERRIDE", "DENSITY_AMBULANCE_AWARE"):
            active_wave_count += 1
        if max_wait_triggered:
            max_wait_active_count += 1

        if ahead and (next_ahead is None or route_distance < next_ahead["route_distance_m"]):
            next_ahead = {
                "id": j_id,
                "distance_m": round(distance, 1),
                "route_distance_m": round(route_distance, 1),
                "eta_s": round(eta_s, 1),
                "mode": mode,
                "action_name": ACTION_NAMES[action],
                "active_approach": active_approach,
                "green_approaches": green_approaches,
                "phase_duration_s": phase_duration_s,
                "remaining_green_s": remaining_green_s,
            }

        sig_payload = {
            "id": j_id,
            "action": action,
            "action_name": ACTION_NAMES[action],
            "mode": mode,
            "reason": reason,
            "distance_m": round(distance, 1),
            "route_distance_m": round(route_distance, 1) if route_distance is not None else None,
            "eta_s": round(eta_s, 1) if eta_s is not None else None,
            "route_distance_from_path_m": round(position[0], 1) if position else None,
            "ahead": ahead,
            "active_approach": active_approach,
            "green_approaches": green_approaches,
            "phase_duration_s": phase_duration_s,
            "elapsed_green_s": elapsed_green_s,
            "remaining_green_s": remaining_green_s,
            "max_wait_triggered": max_wait_triggered,
            "approach_queues": approach_queues,
            "approach_waits": approach_waits,
            "schedule": schedule,
            "demand_source": demand_source,
            "camera_approaches": list(cam_queues),
        }
        signals.append(sig_payload)
        LATEST_JUNCTION_SIGNALS[str(j_id)] = {
            "junction_id": j_id,
            "mode": mode,
            "active_approach": active_approach,
            "green_approaches": green_approaches,
            "action_name": ACTION_NAMES[action],
            "demand_source": demand_source,
            "camera_approaches": list(cam_queues),
            "updated_at": time.time(),
        }

    return jsonify({
        "signals": signals,
        "corridor_summary": {
            "active_wave_count": active_wave_count,
            "max_wait_active_count": max_wait_active_count,
            "route_junction_count": len(route_positions),
            "next_junction": next_ahead,
            "model": "density_fair_4phase",
            "config": cfg,
            "camera_feed_count": sum(v["active"] for v in _serialize_camera_feeds().values()),
        },
    })


def _serialize_camera_feeds():
    now = time.time()
    feeds = {}
    for j_key, entry in CAMERA_DEMAND_STORE.copy().items():
        age_s = round(max(0.0, now - entry.get("updated_at", now)), 1)
        feeds[j_key] = {
            **entry,
            "age_s": age_s,
            "active": bool(entry.get("enabled", True) and age_s <= CAMERA_DEMAND_TTL_S),
        }
    return feeds


@app.route("/camera-demand", methods=["GET", "POST"])
def camera_demand():
    """Receive or inspect camera-derived N/S/E/W vehicle queue counts per junction."""
    if request.method == "GET":
        return jsonify({"feeds": _serialize_camera_feeds()})

    data = request.json or {}
    j_id = str(data.get("junction_id", 0)).upper().removeprefix("J")
    raw_queues = data.get("queues", {})
    raw_waits = data.get("waits", {})
    if not j_id.isdecimal() or not isinstance(raw_queues, dict) or not isinstance(raw_waits, dict):
        return jsonify(error="Invalid junction, queues or waits"), 400
    j_id = int(j_id)
    queues, waits = {}, {}
    for a in APPROACHES:
        key = a.lower()
        value = raw_queues.get(a, raw_queues.get(key, data.get(f"{key}_queue")))
        if value is None:
            continue
        try:
            q = float(value)
            wait = float(raw_waits.get(a, raw_waits.get(key, data.get(f"{key}_wait", 0))))
            if not (math.isfinite(q) and math.isfinite(wait) and min(q, wait) >= 0):
                raise ValueError
            queues[a] = round(q)
            waits[a] = wait if queues[a] else 0
        except (TypeError, ValueError, OverflowError):
            return jsonify(error=f"Invalid demand for {a}"), 400
    if not queues:
        return jsonify(error="Missing approach counts"), 400
    previous = CAMERA_DEMAND_STORE.get(str(j_id), {})
    entry = {
        "junction_id": j_id,
        "queues": queues,
        "waits": waits,
        "entries": data.get("entries", {}),
        "frames_analyzed": data.get("frames_analyzed", 0),
        "source": str(data.get("source", "camera")),
        "timestamp": data.get("timestamp", ""),
        "enabled": previous.get("enabled", True),
        "updated_at": time.time(),
    }
    CAMERA_DEMAND_STORE[str(j_id)] = entry
    return jsonify({"status": "ok", "feed": _serialize_camera_feeds()[str(j_id)]})


@app.route("/camera-demand/toggle", methods=["POST"])
def toggle_camera_demand():
    """Enable or disable live camera queue override for a junction."""
    data = request.json or {}
    j_key = str(data.get("junction_id", 0)).upper().removeprefix("J")
    if j_key not in CAMERA_DEMAND_STORE:
        return jsonify({"error": f"No camera demand recorded for junction {j_key}"}), 404
    enabled = bool(data.get("enabled", not CAMERA_DEMAND_STORE[j_key].get("enabled", True)))
    CAMERA_DEMAND_STORE[j_key]["enabled"] = enabled
    return jsonify({"status": "ok", "feed": _serialize_camera_feeds()[j_key]})


@app.route("/signal-state", methods=["GET"])
@app.route("/signal-state/<junction_id>", methods=["GET"])
def signal_state(junction_id=None):
    """Expose latest junction signal state for signal-aware violation monitoring."""
    approach = (request.args.get("approach") or "N").strip().upper()
    if junction_id is None:
        return jsonify({"junctions": LATEST_JUNCTION_SIGNALS})

    if approach not in APPROACHES:
        return jsonify(error="Invalid approach"), 400
    normalized_id = str(junction_id).strip().upper().removeprefix("JUNCTION").removeprefix("J").strip()
    state = LATEST_JUNCTION_SIGNALS.get(normalized_id)
    if not state or time.time() - state["updated_at"] > SIGNAL_TTL_S:
        return jsonify(junction_id=junction_id, approach=approach, signal_state="UNKNOWN",
                       mode="STALE" if state else "UNTRACKED", green_approaches=[])

    green_set = set(state.get("green_approaches") or [])
    signal_color = "GREEN" if approach in green_set else "RED"
    return jsonify({
        **state,
        "approach": approach,
        "signal_state": signal_color,
    })


@app.route("/integration/overview", methods=["GET"])
def integration_overview():
    """Unified control-center summary combining camera feeds, signals, and e-challans."""
    enforcement = {"available": False, "summary": None, "recent": []}
    try:
        resp = requests.get(f"{ENFORCEMENT_API_URL}/api/public-summary", timeout=2.5)
        if resp.status_code == 200:
            payload = resp.json()
            enforcement = {
                "available": True,
                "summary": payload.get("summary"),
                "recent": payload.get("recent", []),
            }
    except Exception as exc:
        enforcement["error"] = str(exc)

    return jsonify({
        "camera_feeds": _serialize_camera_feeds(),
        "junction_signals": LATEST_JUNCTION_SIGNALS,
        "enforcement": enforcement,
    })


if __name__ == "__main__":
    app.run(debug=True)
