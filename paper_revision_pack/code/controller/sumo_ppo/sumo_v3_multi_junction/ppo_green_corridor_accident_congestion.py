import os
import sys
import time
import numpy as np
import traci

from stable_baselines3 import PPO


# ============================================================
# PROJECT PATH
# ============================================================

PROJECT_DIR = os.path.dirname(
    os.path.abspath(__file__)
)

if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)


from traffic_env_v3 import SumoTrafficEnvV3


# ============================================================
# CONFIGURATION
# ============================================================

MODEL_PATH = os.path.join(
    PROJECT_DIR,
    "results",
    "models",
    "ppo_v3.zip"
)

EMERGENCY_VEHICLE = "64"

ACCIDENT_EDGE = "J1_J2"

NORMAL_EDGE_SPEED = 13.9

ACCIDENT_EDGE_SPEED = 0.1

MAX_STEPS = 600

STEP_DELAY = 0.05


# ============================================================
# ACCIDENT GREEN CORRIDOR ENVIRONMENT
# ============================================================

class AccidentCongestionEnv(SumoTrafficEnvV3):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.accident_triggered = False

        self.reroute_completed = False

        self.emergency_color_set = False

        self.active_junction = None

        # Vehicles that have already been rerouted
        self.rerouted_vehicles = set()

    # ========================================================
    # EMERGENCY VEHICLE REROUTING
    # ========================================================

    def reroute_emergency_vehicle(self):

        old_route = traci.vehicle.getRoute(
            EMERGENCY_VEHICLE
        )

        print()
        print("Original emergency route:")
        print(" -> ".join(old_route))

        # Recalculate route using current travel times
        traci.vehicle.rerouteTraveltime(
            EMERGENCY_VEHICLE
        )

        new_route = traci.vehicle.getRoute(
            EMERGENCY_VEHICLE
        )

        print()
        print(
            "REROUTING: Emergency alternate route calculated."
        )

        print("New emergency route:")
        print(" -> ".join(new_route))

        self.reroute_completed = True

    # ========================================================
    # TRIGGER ACCIDENT
    # ========================================================

    def trigger_accident(self):

        if self.accident_triggered:
            return

        print()
        print("=" * 70)
        print("ACCIDENT DETECTED")
        print("=" * 70)

        print(
            f"Incident location: {ACCIDENT_EDGE}"
        )

        # ----------------------------------------------------
        # Make the accident road extremely slow
        # ----------------------------------------------------

        traci.edge.setMaxSpeed(
            ACCIDENT_EDGE,
            ACCIDENT_EDGE_SPEED
        )

        print(
            f"ACCIDENT: {ACCIDENT_EDGE} "
            f"speed reduced to "
            f"{ACCIDENT_EDGE_SPEED} m/s"
        )

        # ----------------------------------------------------
        # Reroute emergency vehicle
        # ----------------------------------------------------

        self.reroute_emergency_vehicle()

        self.accident_triggered = True

        print()
        print(
            "CONGESTION MANAGEMENT: "
            "Scanning normal vehicles affected by incident."
        )

        print("=" * 70)
        print()

    # ========================================================
    # REROUTE NORMAL VEHICLES
    # ========================================================

    def reroute_congested_vehicles(self):

        if not self.accident_triggered:
            return

        vehicle_ids = traci.vehicle.getIDList()

        rerouted_now = 0

        for vehicle_id in vehicle_ids:

            # ------------------------------------------------
            # Never reroute the emergency vehicle here
            # ------------------------------------------------

            if vehicle_id == EMERGENCY_VEHICLE:
                continue

            # ------------------------------------------------
            # Only passenger vehicles
            # ------------------------------------------------

            try:

                if (
                    traci.vehicle.getVehicleClass(
                        vehicle_id
                    ) != "passenger"
                ):
                    continue

            except Exception:

                continue

            # ------------------------------------------------
            # Don't reroute same vehicle repeatedly
            # ------------------------------------------------

            if vehicle_id in self.rerouted_vehicles:
                continue

            try:

                route = traci.vehicle.getRoute(
                    vehicle_id
                )

                route_index = traci.vehicle.getRouteIndex(
                    vehicle_id
                )

            except Exception:

                continue

            # ------------------------------------------------
            # Is the accident edge part of this route?
            # ------------------------------------------------

            if ACCIDENT_EDGE not in route:
                continue

            accident_index = route.index(
                ACCIDENT_EDGE
            )

            # ------------------------------------------------
            # Only vehicles that have NOT yet entered
            # the accident edge should be rerouted.
            # ------------------------------------------------

            if route_index >= accident_index:
                continue

            # ------------------------------------------------
            # Calculate alternate route
            # ------------------------------------------------

            try:

                old_route = route

                traci.vehicle.rerouteTraveltime(
                    vehicle_id
                )

                new_route = traci.vehicle.getRoute(
                    vehicle_id
                )

                # ------------------------------------------------
                # Only count it when route actually changed
                # ------------------------------------------------

                if new_route != old_route:

                    self.rerouted_vehicles.add(
                        vehicle_id
                    )

                    rerouted_now += 1

                    print(
                        "CONGESTION MANAGEMENT: "
                        f"Vehicle {vehicle_id} rerouted."
                    )

                    print(
                        f"    Old: {' -> '.join(old_route)}"
                    )

                    print(
                        f"    New: {' -> '.join(new_route)}"
                    )

            except Exception:

                continue

        if rerouted_now > 0:

            print(
                "CONGESTION MANAGEMENT: "
                f"{rerouted_now} vehicle(s) diverted."
            )

    # ========================================================
    # APPLY PPO ACTION + ACCIDENT + CONGESTION MANAGEMENT
    # ========================================================

    def _apply_action(self, action):

        action = np.asarray(
            action,
            dtype=np.int64
        ).flatten().copy()

        if len(action) != 4:

            raise ValueError(
                "Expected PPO action [J1, J2, J3, J4]"
            )

        vehicle_ids = traci.vehicle.getIDList()

        # ====================================================
        # EMERGENCY VEHICLE DETECTION
        # ====================================================

        if EMERGENCY_VEHICLE in vehicle_ids:

            # ------------------------------------------------
            # Color emergency vehicle
            # ------------------------------------------------

            if not self.emergency_color_set:

                traci.vehicle.setColor(
                    EMERGENCY_VEHICLE,
                    (255, 0, 0, 255)
                )

                self.emergency_color_set = True

                print()
                print(
                    "GREEN CORRIDOR: "
                    "Emergency vehicle 64 detected."
                )

                # ------------------------------------------------
                # Trigger accident
                # ------------------------------------------------

                self.trigger_accident()

            # ------------------------------------------------
            # Read emergency vehicle route position
            # ------------------------------------------------

            road = traci.vehicle.getRoadID(
                EMERGENCY_VEHICLE
            )

            route_index = traci.vehicle.getRouteIndex(
                EMERGENCY_VEHICLE
            )

            # =================================================
            # ALTERNATE ROUTE STAGE 1
            #
            # N1_J1
            # =================================================

            if route_index == 0:

                if self.active_junction != "J1":

                    self.active_junction = "J1"

                    print(
                        "GREEN CORRIDOR: "
                        "J1 priority active."
                    )

                action[0] = 0

            # =================================================
            # STAGE 2
            #
            # J1_S1
            # =================================================

            elif route_index == 1:

                if self.active_junction != "J1":

                    self.active_junction = "J1"

                    print(
                        "GREEN CORRIDOR: "
                        "J1 priority active."
                    )

                action[0] = 0

            # =================================================
            # STAGE 3
            #
            # S1_J3
            # =================================================

            elif route_index == 2:

                if self.active_junction != "J3":

                    self.active_junction = "J3"

                    print(
                        "GREEN CORRIDOR: "
                        "J3 priority active."
                    )

                action[2] = 2

            # =================================================
            # STAGE 4
            #
            # J3_J4
            # =================================================

            elif route_index == 3:

                if self.active_junction != "J4":

                    self.active_junction = "J4"

                    print(
                        "GREEN CORRIDOR: "
                        "J4 priority active."
                    )

                action[3] = 0

            # =================================================
            # STAGE 5
            #
            # J4_S2
            # =================================================

            elif route_index == 4:

                if self.active_junction != "J4":

                    self.active_junction = "J4"

                    print(
                        "GREEN CORRIDOR: "
                        "J4 priority active."
                    )

                action[3] = 0

            # =================================================
            # STAGE 6
            #
            # S2_J2
            # =================================================

            elif route_index == 5:

                if self.active_junction != "J2":

                    self.active_junction = "J2"

                    print(
                        "GREEN CORRIDOR: "
                        "J2 priority active."
                    )

                action[1] = 0

            # =================================================
            # STAGE 7
            #
            # J2_N2
            # =================================================

            elif route_index >= 6:

                if self.active_junction is not None:

                    print()
                    print(
                        "GREEN CORRIDOR: "
                        "Emergency vehicle reached N2."
                    )

                    print(
                        "GREEN CORRIDOR: "
                        f"Releasing {self.active_junction}."
                    )

                    self.active_junction = None

        # ====================================================
        # CONGESTION MANAGEMENT
        # ====================================================

        if self.accident_triggered:

            self.reroute_congested_vehicles()

        # ====================================================
        # APPLY FINAL ACTION THROUGH V3
        # ====================================================

        super()._apply_action(action)


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 75)
    print("PPO + GREEN CORRIDOR + ACCIDENT + CONGESTION")
    print("=" * 75)

    print()
    print("Scenario:")
    print(
        "1. Accident occurs on J1_J2."
    )
    print(
        "2. Emergency vehicle is rerouted."
    )
    print(
        "3. Emergency vehicle receives Green Corridor."
    )
    print(
        "4. Normal vehicles affected by J1_J2 are rerouted."
    )
    print(
        "5. PPO continues controlling normal signals."
    )

    print()
    print("Model:")
    print(MODEL_PATH)

    if not os.path.exists(MODEL_PATH):

        raise FileNotFoundError(
            f"PPO model not found:\n{MODEL_PATH}"
        )

    # ========================================================
    # CREATE ENVIRONMENT
    # ========================================================

    print()
    print("Creating SUMO-GUI environment...")

    env = AccidentCongestionEnv(
        project_dir=PROJECT_DIR,
        gui=True,
        max_steps=MAX_STEPS,
        step_length=1.0
    )

    print("Environment created.")

    # ========================================================
    # LOAD PPO
    # ========================================================

    model = PPO.load(
        MODEL_PATH,
        env=env
    )

    print("PPO V3 model loaded.")

    # ========================================================
    # RESET
    # ========================================================

    print()
    print("Starting SUMO-GUI...")

    observation, info = env.reset()

    print()
    print("SUMO-GUI connected.")
    print()
    print(
        "PPO adaptive traffic control running."
    )
    print(
        "Accident + congestion management standing by."
    )
    print()

    total_reward = 0.0

    # ========================================================
    # SIMULATION LOOP
    # ========================================================

    try:

        for step in range(MAX_STEPS):

            # ------------------------------------------------
            # PPO prediction
            # ------------------------------------------------

            action, _ = model.predict(
                observation,
                deterministic=True
            )

            action = np.asarray(
                action,
                dtype=np.int64
            ).flatten()

            # ------------------------------------------------
            # Environment step
            # ------------------------------------------------

            (
                observation,
                reward,
                terminated,
                truncated,
                info
            ) = env.step(action)

            total_reward += float(reward)

            # =================================================
            # STATUS
            # =================================================

            if step % 10 == 0:

                waiting = info.get(
                    "total_waiting",
                    0
                )

                vehicles = info.get(
                    "total_vehicles",
                    0
                )

                controller = "PPO"

                if env.active_junction is not None:

                    controller = (
                        f"GREEN CORRIDOR "
                        f"({env.active_junction})"
                    )

                if (
                    EMERGENCY_VEHICLE
                    in traci.vehicle.getIDList()
                ):

                    emergency_status = (
                        f"road="
                        f"{traci.vehicle.getRoadID(EMERGENCY_VEHICLE)} "
                        f"speed="
                        f"{traci.vehicle.getSpeed(EMERGENCY_VEHICLE):.1f} "
                        f"routeIndex="
                        f"{traci.vehicle.getRouteIndex(EMERGENCY_VEHICLE)}"
                    )

                else:

                    emergency_status = "inactive"

                print(
                    f"Step {step:3d} | "
                    f"Controller: {controller:<25} | "
                    f"Waiting: {waiting:3} | "
                    f"Vehicles: {vehicles:3} | "
                    f"Rerouted vehicles: "
                    f"{len(env.rerouted_vehicles):3} | "
                    f"Accident: "
                    f"{'ACTIVE' if env.accident_triggered else 'waiting':<8} | "
                    f"Emergency: {emergency_status}"
                )

            # =================================================
            # TERMINATION
            # =================================================

            if terminated or truncated:

                print()
                print("Simulation finished.")

                break

            time.sleep(STEP_DELAY)

    except KeyboardInterrupt:

        print()
        print("Stopped by user.")

    finally:

        # ----------------------------------------------------
        # Restore accident road speed
        # ----------------------------------------------------

        try:

            if env.accident_triggered:

                traci.edge.setMaxSpeed(
                    ACCIDENT_EDGE,
                    NORMAL_EDGE_SPEED
                )

                print()
                print(
                    f"ACCIDENT CLEARED: "
                    f"{ACCIDENT_EDGE} speed restored."
                )

        except Exception:

            pass

        env.close()

    # ========================================================
    # FINAL RESULT
    # ========================================================

    print()
    print("=" * 75)
    print(
        "PPO + GREEN CORRIDOR + "
        "ACCIDENT + CONGESTION DEMONSTRATION COMPLETE"
    )
    print(
        f"Total reward: {total_reward:.2f}"
    )
    print(
        f"Vehicles rerouted: "
        f"{len(env.rerouted_vehicles)}"
    )
    print("=" * 75)


# ============================================================
# PROGRAM ENTRY
# ============================================================

if __name__ == "__main__":

    main()