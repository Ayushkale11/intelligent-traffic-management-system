import traci
from stable_baselines3 import PPO

from traffic_env_v3 import SumoTrafficEnvV3


# ============================================================
# CONFIGURATION
# ============================================================

MODEL_PATH = "results/models/ppo_v3.zip"

# Accident
ACCIDENT_EDGE = "J1_J2"
NORMAL_SPEED = 13.9
ACCIDENT_SPEED = 0.1
ACCIDENT_STEP = 130

# Simulation
TOTAL_STEPS = 650

# ------------------------------------------------------------
# Adaptive rerouting
# ------------------------------------------------------------

REROUTE_COOLDOWN = 8
REROUTE_BATCH = 1

# Extra traffic allowed above normal alternate-corridor load
ALT_EXTRA_CAPACITY = 4

# Waiting vehicles needed to activate temporary
# J3/J4 congestion relief
ALT_SIGNAL_WAIT_THRESHOLD = 4

# Release temporary priority when waiting falls to this value
ALT_SIGNAL_RELEASE_THRESHOLD = 2

# Maximum duration of temporary J3/J4 priority
ALT_SIGNAL_PRIORITY_DURATION = 8

# ------------------------------------------------------------
# Emergency vehicle
# ------------------------------------------------------------

EMERGENCY_ID = "64"


# ============================================================
# ROUTES
# ============================================================

DIRECT_ROUTE = [
    "N1_J1",
    "J1_J2",
    "J2_N2"
]

ALTERNATE_ROUTE = [
    "N1_J1",
    "J1_S1",
    "S1_J3",
    "J3_J4",
    "J4_S2",
    "S2_J2",
    "J2_N2"
]

ALTERNATE_EDGES = [
    "J1_S1",
    "S1_J3",
    "J3_J4",
    "J4_S2",
    "S2_J2"
]


# ============================================================
# GREEN CORRIDOR ENVIRONMENT
# ============================================================

class SmartGreenCorridorEnv(SumoTrafficEnvV3):

    def __init__(self):

        super().__init__(
            max_steps=TOTAL_STEPS,
            gui=True
        )

        # Emergency status
        self.emergency_seen = False
        self.emergency_completed = False

        # Green corridor junction states
        self.j1_active = False
        self.j3_active = False
        self.j4_active = False
        self.j2_active = False

        # Adaptive signal control
        self.alt_priority_steps = 0
        self.alt_priority_active = False

    # --------------------------------------------------------
    # GREEN CORRIDOR + ADAPTIVE SIGNAL CONTROL
    # --------------------------------------------------------

    def _apply_action(self, action):

        action = list(action)

        try:
            vehicle_ids = traci.vehicle.getIDList()

        except traci.exceptions.FatalTraCIError:
            return

        emergency_present = (
            EMERGENCY_ID in vehicle_ids
        )

        # ====================================================
        # EMERGENCY GREEN CORRIDOR
        # ====================================================

        if emergency_present:

            # Make EV64 red in SUMO-GUI
            try:
                traci.vehicle.setColor(
                    EMERGENCY_ID,
                    (255, 0, 0, 255)
                )
            except Exception:
                pass

            if not self.emergency_seen:

                self.emergency_seen = True

                print(
                    "\nGREEN CORRIDOR: "
                    "Emergency vehicle 64 detected"
                )

            try:

                route = traci.vehicle.getRoute(
                    EMERGENCY_ID
                )

                route_index = traci.vehicle.getRouteIndex(
                    EMERGENCY_ID
                )

                if (
                    route_index >= 0
                    and route_index < len(route)
                ):

                    current_edge = route[route_index]

                    # =================================================
                    # J1
                    # =================================================

                    if current_edge == "N1_J1":

                        action[0] = 0

                        if not self.j1_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J1 priority activated"
                            )

                            self.j1_active = True

                    elif current_edge == "J1_S1":

                        action[0] = 0

                        if not self.j1_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J1 priority activated "
                                "(alternate route)"
                            )

                            self.j1_active = True

                    # =================================================
                    # J3
                    # =================================================

                    elif current_edge == "S1_J3":

                        if self.j1_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J1 released - PPO resumes"
                            )

                            self.j1_active = False

                        # Required phase for S1_J3 -> J3_J4
                        action[2] = 2

                        if not self.j3_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J3 priority activated"
                            )

                            self.j3_active = True

                    # =================================================
                    # J4
                    # =================================================

                    elif current_edge == "J3_J4":

                        if self.j3_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J3 released"
                            )

                            self.j3_active = False

                        # Required phase
                        action[3] = 0

                        if not self.j4_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J4 priority activated"
                            )

                            self.j4_active = True

                    elif current_edge == "J4_S2":

                        action[3] = 0

                        if not self.j4_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J4 priority activated"
                            )

                            self.j4_active = True

                    # =================================================
                    # J2
                    # =================================================

                    elif current_edge == "S2_J2":

                        if self.j4_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J4 released"
                            )

                            self.j4_active = False

                        # Required phase
                        action[1] = 0

                        if not self.j2_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J2 priority activated"
                            )

                            self.j2_active = True

                    elif current_edge == "J2_N2":

                        if self.j2_active:

                            print(
                                "GREEN CORRIDOR: "
                                "J2 released - PPO resumes"
                            )

                            self.j2_active = False

                        # Print only once
                        if not self.emergency_completed:

                            print(
                                "\nGREEN CORRIDOR: "
                                "Emergency vehicle reached N2"
                            )

                            self.emergency_completed = True

            except Exception as e:

                print(
                    f"Green corridor control error: {e}"
                )

        # ====================================================
        # NORMAL TRAFFIC
        # ====================================================

        else:

            self.j1_active = False
            self.j3_active = False
            self.j4_active = False
            self.j2_active = False

            # ------------------------------------------------
            # Adaptive congestion relief
            # ------------------------------------------------

            try:

                alternate_waiting = (
                    get_alternate_corridor_waiting()
                )

            except Exception:

                alternate_waiting = 0

            # Activate temporary priority
            if (
                not self.alt_priority_active
                and alternate_waiting
                >= ALT_SIGNAL_WAIT_THRESHOLD
            ):

                self.alt_priority_active = True

                self.alt_priority_steps = (
                    ALT_SIGNAL_PRIORITY_DURATION
                )

                print(
                    "\nADAPTIVE SIGNAL CONTROL: "
                    "Alternate corridor congestion detected"
                )

                print(
                    f"ADAPTIVE SIGNAL CONTROL: "
                    f"Waiting vehicles = "
                    f"{alternate_waiting}"
                )

                print(
                    "ADAPTIVE SIGNAL CONTROL: "
                    "Temporary J3/J4 priority activated"
                )

            # Continue temporary priority
            if self.alt_priority_active:

                action[2] = 2
                action[3] = 0

                self.alt_priority_steps -= 1

                # Release when queue clears
                if (
                    alternate_waiting
                    <= ALT_SIGNAL_RELEASE_THRESHOLD
                ):

                    self.alt_priority_active = False
                    self.alt_priority_steps = 0

                    print(
                        "ADAPTIVE SIGNAL CONTROL: "
                        "Alternate corridor recovered - "
                        "PPO resumes"
                    )

                # Release after maximum priority interval
                elif self.alt_priority_steps <= 0:

                    self.alt_priority_active = False

                    print(
                        "ADAPTIVE SIGNAL CONTROL: "
                        "Priority interval completed - "
                        "PPO resumes"
                    )

        # ====================================================
        # ORIGINAL PPO CONTROL
        # ====================================================

        super()._apply_action(action)


# ============================================================
# ACCIDENT
# ============================================================

def activate_accident():

    print("\n" + "=" * 70)
    print("ACCIDENT DETECTED")
    print("=" * 70)

    print(
        f"Accident simulated on edge {ACCIDENT_EDGE}"
    )

    # Slow edge instead of disallowing it.
    # This keeps existing SUMO routes valid.
    traci.edge.setMaxSpeed(
        ACCIDENT_EDGE,
        ACCIDENT_SPEED
    )

    print(
        f"{ACCIDENT_EDGE} speed reduced "
        f"from {NORMAL_SPEED} m/s "
        f"to {ACCIDENT_SPEED} m/s"
    )


# ============================================================
# ALTERNATE CORRIDOR MEASUREMENT
# ============================================================

def get_alternate_corridor_load():

    vehicles = set()

    try:

        for edge in ALTERNATE_EDGES:

            ids = traci.edge.getLastStepVehicleIDs(
                edge
            )

            for vehicle_id in ids:

                if vehicle_id != EMERGENCY_ID:

                    vehicles.add(
                        vehicle_id
                    )

    except Exception:
        pass

    return len(vehicles)


def get_alternate_corridor_waiting():

    waiting = 0

    try:

        for edge in ALTERNATE_EDGES:

            waiting += (
                traci.edge.getLastStepHaltingNumber(
                    edge
                )
            )

    except Exception:
        pass

    return waiting


# ============================================================
# INCIDENT MEASUREMENT
# ============================================================

def get_incident_congestion():

    try:

        halted = (
            traci.edge.getLastStepHaltingNumber(
                ACCIDENT_EDGE
            )
        )

        speed = (
            traci.edge.getLastStepMeanSpeed(
                ACCIDENT_EDGE
            )
        )

        return halted, speed

    except Exception:

        return 0, 0.0


# ============================================================
# ADAPTIVE CAPACITY
# ============================================================

def calculate_adaptive_capacity(
    baseline_samples
):

    if not baseline_samples:

        return 10

    average_load = (
        sum(baseline_samples)
        / len(baseline_samples)
    )

    capacity = (
        int(round(average_load))
        + ALT_EXTRA_CAPACITY
    )

    return max(
        capacity,
        8
    )


# ============================================================
# ROUTE TRAVEL TIME
# ============================================================

def calculate_route_time(
    edges
):

    total_time = 0.0

    for edge in edges:

        try:

            travel_time = (
                traci.edge.getTraveltime(
                    edge
                )
            )

            if travel_time > 0:

                total_time += (
                    travel_time
                )

            else:

                length = (
                    traci.edge.getLength(
                        edge
                    )
                )

                speed = (
                    traci.edge.getMaxSpeed(
                        edge
                    )
                )

                if speed <= 0:

                    return float("inf")

                total_time += (
                    length / speed
                )

        except Exception:

            return float("inf")

    return total_time


# ============================================================
# FIND AFFECTED VEHICLES
# ============================================================

def get_affected_candidates(
    rerouted_ids
):

    candidates = []

    try:

        vehicle_ids = (
            traci.vehicle.getIDList()
        )

    except traci.exceptions.FatalTraCIError:

        return candidates

    for vehicle_id in vehicle_ids:

        # Never reroute EV64 using normal traffic logic
        if vehicle_id == EMERGENCY_ID:

            continue

        # Already rerouted
        if vehicle_id in rerouted_ids:

            continue

        try:

            route = list(
                traci.vehicle.getRoute(
                    vehicle_id
                )
            )

            route_index = (
                traci.vehicle.getRouteIndex(
                    vehicle_id
                )
            )

            if not route:

                continue

            if route_index < 0:

                continue

            # Vehicle route must contain accident edge
            if ACCIDENT_EDGE not in route:

                continue

            accident_index = (
                route.index(
                    ACCIDENT_EDGE
                )
            )

            # Vehicle already passed accident
            if route_index >= accident_index:

                continue

            current_edge = (
                traci.vehicle.getRoadID(
                    vehicle_id
                )
            )

            # ------------------------------------------------
            # Only consider vehicles close enough to accident
            # ------------------------------------------------

            distance_to_accident = (
                accident_index
                - route_index
            )

            if distance_to_accident > 2:

                continue

            destination_edge = route[-1]

            # ------------------------------------------------
            # Current remaining route
            # ------------------------------------------------

            remaining_route = route[
                route_index:
            ]

            direct_time = (
                calculate_route_time(
                    remaining_route
                )
            )

            # ------------------------------------------------
            # SUMO dynamically finds another route
            # ------------------------------------------------

            result = traci.simulation.findRoute(
                current_edge,
                destination_edge
            )

            if not result.edges:

                continue

            new_route = list(
                result.edges
            )

            # New route must avoid accident edge
            if ACCIDENT_EDGE in new_route:

                continue

            alternate_time = (
                result.travelTime
            )

            if alternate_time <= 0:

                alternate_time = (
                    calculate_route_time(
                        new_route
                    )
                )

            savings = (
                direct_time
                - alternate_time
            )

            # Require meaningful benefit
            if savings < 20:

                continue

            candidates.append(
                {
                    "vehicle_id": vehicle_id,
                    "current_edge": current_edge,
                    "destination": destination_edge,
                    "old_route": route,
                    "new_route": new_route,
                    "direct_time": direct_time,
                    "alternate_time": alternate_time,
                    "savings": savings
                }
            )

        except Exception:

            continue

    # Highest benefit first
    candidates.sort(
        key=lambda item: item["savings"],
        reverse=True
    )

    return candidates


# ============================================================
# SMART REROUTING
# ============================================================

def smart_rerouting(
    rerouted_ids,
    step,
    last_reroute_step,
    alternate_capacity
):

    # --------------------------------------------------------
    # Cooldown
    # --------------------------------------------------------

    if (
        step - last_reroute_step
        < REROUTE_COOLDOWN
    ):

        return last_reroute_step

    # --------------------------------------------------------
    # Incident condition
    # --------------------------------------------------------

    incident_halted, incident_speed = (
        get_incident_congestion()
    )

    # Accident must actually be causing delay
    if (
        incident_halted < 1
        and incident_speed > 2.0
    ):

        return last_reroute_step

    # --------------------------------------------------------
    # Alternate corridor state
    # --------------------------------------------------------

    alternate_load = (
        get_alternate_corridor_load()
    )

    alternate_waiting = (
        get_alternate_corridor_waiting()
    )

    # Do not add vehicles if alternate corridor is full
    if alternate_load >= alternate_capacity:

        return last_reroute_step

    # Do not add vehicles while alternate queue is high
    if (
        alternate_waiting
        >= ALT_SIGNAL_WAIT_THRESHOLD + 2
    ):

        return last_reroute_step

    # --------------------------------------------------------
    # Find affected vehicles
    # --------------------------------------------------------

    candidates = get_affected_candidates(
        rerouted_ids
    )

    if not candidates:

        return last_reroute_step

    selected = candidates[
        :REROUTE_BATCH
    ]

    rerouted_count = 0

    for candidate in selected:

        try:

            current_load = (
                get_alternate_corridor_load()
            )

            if current_load >= alternate_capacity:

                break

            vehicle_id = (
                candidate["vehicle_id"]
            )

            traci.vehicle.setRoute(
                vehicle_id,
                candidate["new_route"]
            )

            rerouted_ids.add(
                vehicle_id
            )

            rerouted_count += 1

            print(
                "\nSMART REROUTE:"
            )

            print(
                f"Vehicle: {vehicle_id}"
            )

            print(
                f"Current edge: "
                f"{candidate['current_edge']}"
            )

            print(
                f"Old route: "
                f"{candidate['old_route']}"
            )

            print(
                f"New route: "
                f"{candidate['new_route']}"
            )

            print(
                f"Estimated direct time: "
                f"{candidate['direct_time']:.1f}s"
            )

            print(
                f"Estimated alternate time: "
                f"{candidate['alternate_time']:.1f}s"
            )

            print(
                f"Estimated saving: "
                f"{candidate['savings']:.1f}s"
            )

        except Exception as e:

            print(
                f"Smart reroute failed for "
                f"{candidate['vehicle_id']}: {e}"
            )

    if rerouted_count > 0:

        return step

    return last_reroute_step


# ============================================================
# MAIN
# ============================================================

def main():

    print("\n" + "=" * 70)

    print(
        "PPO + SMART GREEN CORRIDOR "
        "+ ACCIDENT + CONGESTION MANAGEMENT"
    )

    print("=" * 70)

    # --------------------------------------------------------
    # Load PPO
    # --------------------------------------------------------

    print(
        "Loading PPO model..."
    )

    model = PPO.load(
        MODEL_PATH
    )

    # --------------------------------------------------------
    # Create environment
    # --------------------------------------------------------

    env = SmartGreenCorridorEnv()

    observation, info = (
        env.reset()
    )

    accident_active = False

    rerouted_ids = set()

    last_reroute_step = (
        -REROUTE_COOLDOWN
    )

    # ========================================================
    # PERFORMANCE METRICS
    # ========================================================

    baseline_waiting_samples = []

    accident_waiting_samples = []

    emergency_start_step = None

    emergency_arrival_step = None

    # ========================================================
    # BASELINE TRAFFIC
    # ========================================================

    baseline_samples = []

    alternate_capacity = 10

    print(
        "\nCollecting pre-accident traffic baseline..."
    )

    for step in range(
        ACCIDENT_STEP
    ):

        # ----------------------------------------------------
        # PPO prediction
        # ----------------------------------------------------

        action, _ = model.predict(
            observation,
            deterministic=True
        )

        # ----------------------------------------------------
        # Advance simulation
        # ----------------------------------------------------

        (
            observation,
            reward,
            terminated,
            truncated,
            info
        ) = env.step(
            action
        )

        # ----------------------------------------------------
        # Waiting-time metric
        # ----------------------------------------------------

        try:

            vehicle_ids = (
                traci.vehicle.getIDList()
            )

            if vehicle_ids:

                avg_waiting = (
                    sum(
                        traci.vehicle.getWaitingTime(v)
                        for v in vehicle_ids
                    )
                    / len(vehicle_ids)
                )

                if step >= 90:

                    baseline_waiting_samples.append(
                        avg_waiting
                    )

        except Exception:

            pass

        # ----------------------------------------------------
        # Alternate corridor baseline
        # ----------------------------------------------------

        if step >= 90:

            baseline_samples.append(
                get_alternate_corridor_load()
            )

        # ----------------------------------------------------
        # Progress display
        # ----------------------------------------------------

        if step % 10 == 0:

            print(
                f"BASELINE STEP {step:3d} | "
                f"Alternate load="
                f"{get_alternate_corridor_load():2d}"
            )

        # ----------------------------------------------------
        # Stop if environment ends
        # ----------------------------------------------------

        if terminated or truncated:

            break

    # ========================================================
    # CALCULATE ADAPTIVE CAPACITY
    # ========================================================

    alternate_capacity = (
        calculate_adaptive_capacity(
            baseline_samples
        )
    )

    average_baseline_load = (
        sum(baseline_samples)
        / len(baseline_samples)
        if baseline_samples
        else 0
    )

    print(
        "\nADAPTIVE BASELINE:"
    )

    print(
        f"Average alternate load = "
        f"{average_baseline_load:.1f}"
    )

    print(
        f"Adaptive alternate capacity = "
        f"{alternate_capacity}"
    )

    # ========================================================
    # POST-ACCIDENT LOOP
    # ========================================================

    for step in range(
        ACCIDENT_STEP,
        TOTAL_STEPS
    ):

        # ====================================================
        # ACCIDENT
        # ====================================================

        if (
            step == ACCIDENT_STEP
            and not accident_active
        ):

            activate_accident()

            accident_active = True

            env.accident_active = True

            # ------------------------------------------------
            # Record emergency start
            # ------------------------------------------------

            emergency_start_step = step

            # ------------------------------------------------
            # Emergency vehicle rerouting
            # ------------------------------------------------

            try:

                vehicle_ids = (
                    traci.vehicle.getIDList()
                )

                if EMERGENCY_ID in vehicle_ids:

                    old_route = list(
                        traci.vehicle.getRoute(
                            EMERGENCY_ID
                        )
                    )

                    print(
                        "\nEmergency vehicle "
                        "original route:"
                    )

                    print(
                        old_route
                    )

                    # Force known valid alternate route
                    traci.vehicle.setRoute(
                        EMERGENCY_ID,
                        ALTERNATE_ROUTE
                    )

                    print(
                        "Emergency vehicle rerouted:"
                    )

                    print(
                        ALTERNATE_ROUTE
                    )

            except Exception as e:

                print(
                    f"Emergency rerouting error: {e}"
                )

        # ====================================================
        # SMART NORMAL VEHICLE REROUTING
        # ====================================================

        if accident_active:

            last_reroute_step = (
                smart_rerouting(
                    rerouted_ids,
                    step,
                    last_reroute_step,
                    alternate_capacity
                )
            )

        # ====================================================
        # PPO
        # ====================================================

        action, _ = model.predict(
            observation,
            deterministic=True
        )

        (
            observation,
            reward,
            terminated,
            truncated,
            info
        ) = env.step(
            action
        )

        # ====================================================
        # CHECK TERMINATION BEFORE EXTRA TRACI CALLS
        # ====================================================

        if terminated or truncated:

            break

        # ====================================================
        # WAITING-TIME METRIC AFTER ACCIDENT
        # ====================================================

        try:

            vehicle_ids = (
                traci.vehicle.getIDList()
            )

            if vehicle_ids:

                avg_waiting = (
                    sum(
                        traci.vehicle.getWaitingTime(v)
                        for v in vehicle_ids
                    )
                    / len(vehicle_ids)
                )

                accident_waiting_samples.append(
                    avg_waiting
                )

        except Exception:

            pass

        # ====================================================
        # MONITORING
        # ====================================================

        if step % 10 == 0:

            incident_halted, incident_speed = (
                get_incident_congestion()
            )

            alternate_load = (
                get_alternate_corridor_load()
            )

            alternate_waiting = (
                get_alternate_corridor_waiting()
            )

            print(
                f"STEP {step:3d} | "
                f"Incident halt="
                f"{incident_halted:2d} | "
                f"Incident speed="
                f"{incident_speed:5.2f} | "
                f"Alt load="
                f"{alternate_load:2d} | "
                f"Alt waiting="
                f"{alternate_waiting:2d} | "
                f"Alt capacity="
                f"{alternate_capacity:2d} | "
                f"Rerouted="
                f"{len(rerouted_ids):2d}"
            )

        # ====================================================
        # EMERGENCY ARRIVAL
        # ====================================================

        if (
            accident_active
            and not env.emergency_completed
        ):

            try:

                vehicle_ids = (
                    traci.vehicle.getIDList()
                )

                if EMERGENCY_ID in vehicle_ids:

                    route = (
                        traci.vehicle.getRoute(
                            EMERGENCY_ID
                        )
                    )

                    route_index = (
                        traci.vehicle.getRouteIndex(
                            EMERGENCY_ID
                        )
                    )

                    if (
                        route_index >= 0
                        and route_index < len(route)
                        and route[route_index] == "J2_N2"
                    ):

                        emergency_arrival_step = step

                        print(
                            "\nGREEN CORRIDOR: "
                            "Emergency vehicle reached N2"
                        )

                        env.emergency_completed = True

            except traci.exceptions.FatalTraCIError:

                break

            except Exception:

                pass

    # ========================================================
    # FINAL METRICS
    # ========================================================

    baseline_avg_waiting = (
        sum(baseline_waiting_samples)
        / len(baseline_waiting_samples)
        if baseline_waiting_samples
        else 0
    )

    accident_avg_waiting = (
        sum(accident_waiting_samples)
        / len(accident_waiting_samples)
        if accident_waiting_samples
        else 0
    )

    print(
        "\n" + "=" * 70
    )

    print(
        "PERFORMANCE METRICS"
    )

    print(
        "=" * 70
    )

    print(
        f"Average waiting before accident : "
        f"{baseline_avg_waiting:.2f} s"
    )

    print(
        f"Average waiting after accident  : "
        f"{accident_avg_waiting:.2f} s"
    )

    print(
        f"Normal vehicles rerouted        : "
        f"{len(rerouted_ids)}"
    )

    print(
        f"Adaptive alternate capacity     : "
        f"{alternate_capacity}"
    )

    if (
        emergency_start_step is not None
        and emergency_arrival_step is not None
    ):

        emergency_response_time = (
            emergency_arrival_step
            - emergency_start_step
        )

        print(
            f"Emergency response time        : "
            f"{emergency_response_time} steps"
        )

    else:

        print(
            "Emergency response time        : "
            "Not recorded"
        )

    print(
        "\nPPO signal control remained active "
        "for normal traffic."
    )

    print(
        "Adaptive signal control was used "
        "when alternate-corridor congestion increased."
    )

    print(
        "Adaptive rerouting diverted affected "
        "vehicles away from the accident edge."
    )

    print(
        "=" * 70
    )

    # ========================================================
    # CLOSE ENVIRONMENT SAFELY
    # ========================================================

    try:

        env.close()

    except Exception:

        pass


# ============================================================
# PROGRAM ENTRY
# ============================================================

if __name__ == "__main__":

    main()