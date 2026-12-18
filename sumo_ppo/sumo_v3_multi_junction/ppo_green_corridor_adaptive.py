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

# Adaptive congestion thresholds
#
# We do NOT use 8 anymore because the alternate route already
# contains normal traffic before the accident.
#
# Stop sending more vehicles when load reaches 15.
# Resume only after load falls to 8 or below.
ALT_STOP_THRESHOLD = 15
ALT_RESUME_THRESHOLD = 8

# Only reroute a small number at each decision
REROUTE_BATCH = 1

# Minimum interval between rerouting decisions
REROUTE_COOLDOWN = 10

# Incident considered severely congested when:
INCIDENT_SPEED_THRESHOLD = 2.0
INCIDENT_WAIT_THRESHOLD = 2


# ============================================================
# EMERGENCY VEHICLE
# ============================================================

EMERGENCY_ID = "64"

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


# ============================================================
# ALTERNATE CORRIDOR
# ============================================================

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

class AdaptiveGreenCorridorEnv(SumoTrafficEnvV3):

    def __init__(self):
        # IMPORTANT:
        # Keep GUI enabled and extend V3 episode length.
        super().__init__(
            max_steps=650,
            gui=True
        )

        self.emergency_seen = False
        self.emergency_completed = False

        self.j1_active = False
        self.j3_active = False
        self.j4_active = False
        self.j2_active = False

    # --------------------------------------------------------
    # GREEN CORRIDOR CONTROL
    # --------------------------------------------------------

    def _apply_action(self, action):

        action = list(action)

        try:
            vehicle_ids = traci.vehicle.getIDList()
        except traci.exceptions.FatalTraCIError:
            return

        # ----------------------------------------------------
        # EMERGENCY VEHICLE PRESENT
        # ----------------------------------------------------

        if EMERGENCY_ID in vehicle_ids:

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

                        # Required phase for
                        # S1_J3 -> J3_J4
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

        # ----------------------------------------------------
        # EMERGENCY VEHICLE NO LONGER PRESENT
        # ----------------------------------------------------

        else:

            if (
                self.j1_active
                or self.j3_active
                or self.j4_active
                or self.j2_active
            ):

                print(
                    "GREEN CORRIDOR: "
                    "Emergency vehicle completed corridor"
                )

            self.j1_active = False
            self.j3_active = False
            self.j4_active = False
            self.j2_active = False

        # ----------------------------------------------------
        # NORMAL PPO CONTROL
        # ----------------------------------------------------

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

    # Do NOT use setDisallowed().
    # It can invalidate existing vehicle routes.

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
# INCIDENT MONITORING
# ============================================================

def get_incident_congestion():

    try:

        halted = traci.edge.getLastStepHaltingNumber(
            ACCIDENT_EDGE
        )

        speed = traci.edge.getLastStepMeanSpeed(
            ACCIDENT_EDGE
        )

        return halted, speed

    except Exception:
        return 0, 0.0


def incident_is_congested():

    halted, speed = get_incident_congestion()

    return (
        halted >= INCIDENT_WAIT_THRESHOLD
        or speed <= INCIDENT_SPEED_THRESHOLD
    )


# ============================================================
# ALTERNATE CORRIDOR LOAD
# ============================================================

def get_alternate_corridor_load():

    vehicles = set()

    try:

        for edge in ALTERNATE_EDGES:

            edge_vehicle_ids = (
                traci.edge.getLastStepVehicleIDs(edge)
            )

            for vehicle_id in edge_vehicle_ids:

                if vehicle_id != EMERGENCY_ID:
                    vehicles.add(vehicle_id)

    except Exception:
        pass

    return len(vehicles)


def get_alternate_corridor_waiting():

    waiting = 0

    try:

        for edge in ALTERNATE_EDGES:

            waiting += (
                traci.edge.getLastStepHaltingNumber(edge)
            )

    except Exception:
        pass

    return waiting


# ============================================================
# FIND VEHICLES THAT NEED REROUTING
# ============================================================

def get_reroute_candidates(rerouted_ids):

    candidates = []

    try:

        vehicle_ids = traci.vehicle.getIDList()

    except traci.exceptions.FatalTraCIError:

        return candidates

    for vehicle_id in vehicle_ids:

        # Never reroute emergency vehicle here.
        if vehicle_id == EMERGENCY_ID:
            continue

        try:

            route = list(
                traci.vehicle.getRoute(vehicle_id)
            )

            route_index = traci.vehicle.getRouteIndex(
                vehicle_id
            )

            if not route:
                continue

            if route_index < 0:
                continue

            # Vehicle must still have accident edge in its
            # remaining route.
            if ACCIDENT_EDGE not in route:
                continue

            accident_index = route.index(
                ACCIDENT_EDGE
            )

            # Vehicle already passed accident edge.
            if route_index >= accident_index:
                continue

            # Already rerouted.
            if vehicle_id in rerouted_ids:
                continue

            current_edge = traci.vehicle.getRoadID(
                vehicle_id
            )

            destination_edge = route[-1]

            # ------------------------------------------------
            # Find current best route using SUMO travel times.
            # ------------------------------------------------

            result = traci.simulation.findRoute(
                current_edge,
                destination_edge
            )

            if not result.edges:
                continue

            new_route = list(result.edges)

            # We specifically need a route that avoids the
            # accident edge.
            if ACCIDENT_EDGE in new_route:
                continue

            candidates.append(
                (
                    vehicle_id,
                    current_edge,
                    destination_edge,
                    new_route,
                    result.travelTime
                )
            )

        except Exception:
            continue

    return candidates


# ============================================================
# ADAPTIVE REROUTING
# ============================================================

def adaptive_rerouting(
    rerouted_ids,
    step,
    last_reroute_step,
    rerouting_paused
):

    # --------------------------------------------------------
    # Wait for cooldown
    # --------------------------------------------------------

    if (
        step - last_reroute_step
        < REROUTE_COOLDOWN
    ):

        return (
            last_reroute_step,
            rerouting_paused
        )

    # --------------------------------------------------------
    # Check accident congestion
    # --------------------------------------------------------

    if not incident_is_congested():

        return (
            last_reroute_step,
            rerouting_paused
        )

    # --------------------------------------------------------
    # Current alternate corridor condition
    # --------------------------------------------------------

    alternate_load = (
        get_alternate_corridor_load()
    )

    alternate_waiting = (
        get_alternate_corridor_waiting()
    )

    # --------------------------------------------------------
    # HYSTERESIS
    #
    # Once alternate corridor is full, stop rerouting.
    # Do not resume until congestion falls significantly.
    # --------------------------------------------------------

    if rerouting_paused:

        if alternate_load <= ALT_RESUME_THRESHOLD:

            print(
                f"ADAPTIVE CONTROL: "
                f"Alternate corridor recovered "
                f"(load={alternate_load}), "
                f"rerouting resumed"
            )

            rerouting_paused = False

        else:

            return (
                last_reroute_step,
                rerouting_paused
            )

    # --------------------------------------------------------
    # Stop before alternate corridor becomes overloaded.
    # --------------------------------------------------------

    if alternate_load >= ALT_STOP_THRESHOLD:

        print(
            f"ADAPTIVE CONTROL: "
            f"Alternate corridor congested "
            f"(load={alternate_load}, "
            f"waiting={alternate_waiting})"
        )

        print(
            "ADAPTIVE CONTROL: "
            "Stopping additional rerouting"
        )

        rerouting_paused = True

        return (
            last_reroute_step,
            rerouting_paused
        )

    # --------------------------------------------------------
    # Find affected vehicles
    # --------------------------------------------------------

    candidates = get_reroute_candidates(
        rerouted_ids
    )

    if not candidates:

        return (
            last_reroute_step,
            rerouting_paused
        )

    # --------------------------------------------------------
    # Best candidates first.
    # Smaller travel time is preferred.
    # --------------------------------------------------------

    candidates.sort(
        key=lambda item: item[4]
    )

    selected = candidates[:REROUTE_BATCH]

    rerouted_this_cycle = 0

    # --------------------------------------------------------
    # Reroute
    # --------------------------------------------------------

    for (
        vehicle_id,
        current_edge,
        destination_edge,
        new_route,
        new_time
    ) in selected:

        try:

            # Final safety check.
            current_load = (
                get_alternate_corridor_load()
            )

            if current_load >= ALT_STOP_THRESHOLD:

                print(
                    "ADAPTIVE CONTROL: "
                    "Alternate corridor reached limit "
                    "during rerouting"
                )

                rerouting_paused = True
                break

            old_route = list(
                traci.vehicle.getRoute(
                    vehicle_id
                )
            )

            traci.vehicle.setRoute(
                vehicle_id,
                new_route
            )

            rerouted_ids.add(
                vehicle_id
            )

            rerouted_this_cycle += 1

            print(
                "\nADAPTIVE REROUTE:"
            )

            print(
                f"Vehicle: {vehicle_id}"
            )

            print(
                f"From edge: {current_edge}"
            )

            print(
                f"Old route: {old_route}"
            )

            print(
                f"New route: {new_route}"
            )

            print(
                f"New estimated travel time: "
                f"{new_time:.1f}s"
            )

            print(
                f"Alternate corridor load after "
                f"decision: "
                f"{get_alternate_corridor_load()}"
            )

        except Exception as e:

            print(
                f"Reroute failed for "
                f"{vehicle_id}: {e}"
            )

    if rerouted_this_cycle > 0:

        return (
            step,
            rerouting_paused
        )

    return (
        last_reroute_step,
        rerouting_paused
    )


# ============================================================
# MAIN
# ============================================================

def main():

    print("\n" + "=" * 70)

    print(
        "PPO + ADAPTIVE GREEN CORRIDOR "
        "+ ACCIDENT + CONGESTION CONTROL"
    )

    print("=" * 70)

    print(
        "Loading PPO model..."
    )

    model = PPO.load(
        MODEL_PATH
    )

    env = AdaptiveGreenCorridorEnv()

    observation, info = env.reset()

    accident_active = False

    rerouted_ids = set()

    rerouting_paused = False

    last_reroute_step = (
        -REROUTE_COOLDOWN
    )

    total_steps = 650

    print(
        f"\nSimulation started for "
        f"{total_steps} steps."
    )

    for step in range(total_steps):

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

                    # Force known alternate route.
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
        # ADAPTIVE NORMAL VEHICLE REROUTING
        # ====================================================

        if accident_active:

            (
                last_reroute_step,
                rerouting_paused
            ) = adaptive_rerouting(
                rerouted_ids,
                step,
                last_reroute_step,
                rerouting_paused
            )

        # ====================================================
        # PPO CONTROL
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
        ) = env.step(action)

        # ====================================================
        # IMPORTANT:
        # Check episode termination BEFORE making any new
        # TraCI calls. This prevents the "Connection already
        # closed" error at the final step.
        # ====================================================

        if terminated or truncated:
            break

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
                f"Incident halt={incident_halted:2d} | "
                f"Incident speed={incident_speed:5.2f} | "
                f"Alt load={alternate_load:2d} | "
                f"Alt waiting={alternate_waiting:2d} | "
                f"Rerouted={len(rerouted_ids):2d}"
            )

        # ====================================================
        # EMERGENCY STATUS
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

                    route = traci.vehicle.getRoute(
                        EMERGENCY_ID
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
    # FINISH
    # ========================================================

    print("\n" + "=" * 70)

    print(
        "SIMULATION FINISHED"
    )

    print("=" * 70)

    print(
        f"Total normal vehicles rerouted: "
        f"{len(rerouted_ids)}"
    )

    print(
    "Alternate corridor monitoring completed."
)

    print(
        "PPO signal control remained active "
        "for normal traffic."
    )

    env.close()


if __name__ == "__main__":
    main()