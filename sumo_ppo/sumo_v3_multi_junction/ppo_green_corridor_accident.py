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
ACCIDENT_SPEED = 0.1

MAX_STEPS = 600
STEP_DELAY = 0.05


# ============================================================
# ACCIDENT GREEN CORRIDOR ENVIRONMENT
# ============================================================

class AccidentGreenCorridorEnv(SumoTrafficEnvV3):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.accident_triggered = False
        self.reroute_completed = False

        self.emergency_color_set = False

        self.active_junction = None

    # ========================================================
    # TRIGGER ACCIDENT + REROUTE
    # ========================================================

    def trigger_accident(self):

        if self.accident_triggered:
            return

        print()
        print("=" * 65)
        print("ACCIDENT DETECTED")
        print("=" * 65)

        print(
            f"Blocked road: {ACCIDENT_EDGE}"
        )

        # ----------------------------------------------------
        # Simulate accident by making the road extremely slow
        # ----------------------------------------------------

        traci.edge.setMaxSpeed(
            ACCIDENT_EDGE,
            ACCIDENT_SPEED
        )

        print(
            f"ACCIDENT: {ACCIDENT_EDGE} "
            f"speed reduced to {ACCIDENT_SPEED} m/s"
        )

        # ----------------------------------------------------
        # Original route
        # ----------------------------------------------------

        old_route = traci.vehicle.getRoute(
            EMERGENCY_VEHICLE
        )

        print()
        print("Original emergency route:")
        print(" -> ".join(old_route))

        # ----------------------------------------------------
        # Reroute based on travel time
        # ----------------------------------------------------

        traci.vehicle.rerouteTraveltime(
            EMERGENCY_VEHICLE
        )

        new_route = traci.vehicle.getRoute(
            EMERGENCY_VEHICLE
        )

        print()
        print("REROUTING: Alternate route calculated.")

        print("New emergency route:")
        print(" -> ".join(new_route))

        self.accident_triggered = True
        self.reroute_completed = True

        print()
        print(
            "GREEN CORRIDOR: "
            "Following alternate route."
        )

        print("=" * 65)
        print()

    # ========================================================
    # APPLY PPO ACTION + ACCIDENT GREEN CORRIDOR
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
            # Color vehicle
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

                # Trigger accident once EV64 appears
                self.trigger_accident()

            # ------------------------------------------------
            # Current route position
            # ------------------------------------------------

            route_index = traci.vehicle.getRouteIndex(
                EMERGENCY_VEHICLE
            )

            road = traci.vehicle.getRoadID(
                EMERGENCY_VEHICLE
            )

            # =================================================
            # ALTERNATE ROUTE
            #
            # 0 N1_J1
            # 1 J1_S1
            # 2 S1_J3
            # 3 J3_J4
            # 4 J4_S2
            # 5 S2_J2
            # 6 J2_N2
            # =================================================

            if route_index == 0:

                if self.active_junction != "J1":

                    self.active_junction = "J1"

                    print(
                        "GREEN CORRIDOR: "
                        "J1 priority active."
                    )

                action[0] = 0

            elif route_index == 1:

                if self.active_junction != "J1":

                    self.active_junction = "J1"

                    print(
                        "GREEN CORRIDOR: "
                        "J1 priority active."
                    )

                action[0] = 0

            elif route_index == 2:

                if self.active_junction != "J3":

                    self.active_junction = "J3"

                    print(
                        "GREEN CORRIDOR: "
                        "J3 priority active."
                    )

                action[2] = 2

            elif route_index == 3:

                if self.active_junction != "J4":

                    self.active_junction = "J4"

                    print(
                        "GREEN CORRIDOR: "
                        "J4 priority active."
                    )

                action[3] = 0

            elif route_index == 4:

                if self.active_junction != "J4":

                    self.active_junction = "J4"

                    print(
                        "GREEN CORRIDOR: "
                        "J4 priority active."
                    )

                action[3] = 0

            elif route_index == 5:

                if self.active_junction != "J2":

                    self.active_junction = "J2"

                    print(
                        "GREEN CORRIDOR: "
                        "J2 priority active."
                    )

                action[1] = 0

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
        # APPLY FINAL ACTION THROUGH EXISTING V3
        # ====================================================

        super()._apply_action(action)


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 70)
    print("PPO + GREEN CORRIDOR - ACCIDENT / REROUTING")
    print("=" * 70)

    print()
    print("Scenario:")
    print(
        "Emergency vehicle 64 is travelling toward J2."
    )
    print(
        "An accident severely slows J1_J2."
    )
    print(
        "SUMO calculates an alternate route."
    )
    print(
        "Green Corridor follows the alternate route."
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

    env = AccidentGreenCorridorEnv(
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
    print("PPO adaptive traffic control running.")
    print(
        "Accident Green Corridor is standing by."
    )
    print()

    total_reward = 0.0

    # ========================================================
    # SIMULATION LOOP
    # ========================================================

    try:

        for step in range(MAX_STEPS):

            # ------------------------------------------------
            # PPO action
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

                accident_status = (
                    "BLOCKED + REROUTED"
                    if env.accident_triggered
                    else "waiting"
                )

                print(
                    f"Step {step:3d} | "
                    f"Controller: {controller:<25} | "
                    f"Waiting: {waiting:3} | "
                    f"Vehicles: {vehicles:3} | "
                    f"Accident: {accident_status:<18} | "
                    f"Emergency: {emergency_status}"
                )

            # ------------------------------------------------
            # Termination
            # ------------------------------------------------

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
        # Restore J1_J2 normal speed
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
                    f"{ACCIDENT_EDGE} restored."
                )

        except Exception:

            pass

        env.close()

    # ========================================================
    # RESULT
    # ========================================================

    print()
    print("=" * 70)
    print("ACCIDENT / REROUTING DEMONSTRATION COMPLETE")
    print(
        f"Total reward: {total_reward:.2f}"
    )
    print("=" * 70)


# ============================================================
# PROGRAM ENTRY
# ============================================================

if __name__ == "__main__":

    main()