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

EV1 = "64"
EV2 = "EV_CONFLICT"

MAX_STEPS = 500
STEP_DELAY = 0.05


# ============================================================
# CONFLICT GREEN CORRIDOR ENVIRONMENT
# ============================================================

class ConflictGreenCorridorEnv(SumoTrafficEnvV3):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.active_vehicle = None

        self.conflict_inserted = False

        self.ev1_color_set = False
        self.ev2_color_set = False

        self.conflict_reported = False

    # ========================================================
    # INSERT SECOND EMERGENCY VEHICLE
    # ========================================================

    def insert_conflict_vehicle(self):

        if self.conflict_inserted:
            return

        # ----------------------------------------------------
        # Create route for vehicle approaching J2 from north
        #
        # N2_J2 -> J2_J1 -> J1_N1
        # ----------------------------------------------------

        traci.route.add(
            "conflict_route",
            [
                "N2_J2",
                "J2_J1",
                "J1_N1"
            ]
        )

        # ----------------------------------------------------
        # Insert vehicle close to J2.
        #
        # This makes the conflict visible instead of waiting
        # for a naturally scheduled vehicle.
        # ----------------------------------------------------

        traci.vehicle.add(
            EV2,
            "conflict_route",
            depart="now",
            departLane="first",
            departPos="300",
            departSpeed="max"
        )

        self.conflict_inserted = True

        print()
        print(
            "CONFLICT SCENARIO: "
            "Second emergency vehicle inserted."
        )

        print(
            "EV_CONFLICT route:"
            " N2_J2 -> J2_J1 -> J1_N1"
        )

    # ========================================================
    # APPLY PPO ACTION + CONFLICT LOGIC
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
        # COLOR ORIGINAL EMERGENCY VEHICLE
        # ====================================================

        if EV1 in vehicle_ids:

            if not self.ev1_color_set:

                traci.vehicle.setColor(
                    EV1,
                    (255, 0, 0, 255)
                )

                self.ev1_color_set = True

                print()
                print(
                    "GREEN CORRIDOR: "
                    "EV64 detected."
                )

        # ====================================================
        # START ORIGINAL CORRIDOR
        # ====================================================

        if EV1 in vehicle_ids:

            ev1_route_index = traci.vehicle.getRouteIndex(
                EV1
            )

            ev1_road = traci.vehicle.getRoadID(
                EV1
            )

            # ------------------------------------------------
            # EV64 approaching/crossing J1
            # ------------------------------------------------

            if ev1_route_index == 0:

                if self.active_vehicle is None:

                    self.active_vehicle = EV1

                    print(
                        "GREEN CORRIDOR: "
                        "EV64 granted priority."
                    )

                if self.active_vehicle == EV1:

                    # J1 phase 0
                    action[0] = 0

            # ------------------------------------------------
            # EV64 travelling toward J2
            # ------------------------------------------------

            elif ev1_route_index == 1:

                if self.active_vehicle is None:

                    self.active_vehicle = EV1

                # ------------------------------------------------
                # Insert the conflicting emergency vehicle NOW.
                # ------------------------------------------------

                if not self.conflict_inserted:

                    self.insert_conflict_vehicle()

                # ------------------------------------------------
                # EV64 gets J2 priority
                # ------------------------------------------------

                if self.active_vehicle == EV1:

                    # J2 phase 2
                    action[1] = 2

                # ------------------------------------------------
                # Check second vehicle
                # ------------------------------------------------

                if (
                    EV2 in traci.vehicle.getIDList()
                    and not self.ev2_color_set
                ):

                    traci.vehicle.setColor(
                        EV2,
                        (255, 165, 0, 255)
                    )

                    self.ev2_color_set = True

                    print(
                        "CONFLICT: "
                        "EV_CONFLICT is waiting for J2."
                    )

                if (
                    EV2 in traci.vehicle.getIDList()
                    and not self.conflict_reported
                ):

                    print(
                        "CONFLICT: "
                        "Both emergency vehicles "
                        "require J2."
                    )

                    print(
                        "CONFLICT RESOLUTION: "
                        "EV64 keeps J2 priority first."
                    )

                    self.conflict_reported = True

            # ------------------------------------------------
            # EV64 has cleared J2
            # ------------------------------------------------

            elif ev1_route_index >= 2:

                if self.active_vehicle == EV1:

                    print()
                    print(
                        "GREEN CORRIDOR: "
                        "EV64 cleared J2."
                    )

                    print(
                        "GREEN CORRIDOR: "
                        "EV64 priority released."
                    )

                    self.active_vehicle = None

        # ====================================================
        # HANDLE SECOND EMERGENCY VEHICLE
        # ====================================================

        vehicle_ids = traci.vehicle.getIDList()

        if EV2 in vehicle_ids:

            ev2_route_index = traci.vehicle.getRouteIndex(
                EV2
            )

            ev2_road = traci.vehicle.getRoadID(
                EV2
            )

            # ------------------------------------------------
            # Second vehicle approaching J2
            # ------------------------------------------------

            if ev2_route_index == 0:

                if (
                    self.active_vehicle == EV1
                ):

                    # EV64 still has priority.
                    # Keep J2 for EV64.
                    action[1] = 2

                elif self.active_vehicle is None:

                    self.active_vehicle = EV2

                    print()
                    print(
                        "GREEN CORRIDOR: "
                        "EV_CONFLICT granted J2 priority."
                    )

                    # J2 phase 0
                    action[1] = 0

            # ------------------------------------------------
            # Second vehicle crossed J2
            # and is approaching J1
            # ------------------------------------------------

            elif ev2_route_index == 1:

                if self.active_vehicle is None:

                    self.active_vehicle = EV2

                    print(
                        "GREEN CORRIDOR: "
                        "EV_CONFLICT granted corridor priority."
                    )

                # Release J2 and give J1 to EV_CONFLICT
                if self.active_vehicle == EV2:

                    action[0] = 2

            # ------------------------------------------------
            # Second vehicle cleared J1
            # ------------------------------------------------

            elif ev2_route_index >= 2:

                if self.active_vehicle == EV2:

                    print(
                        "GREEN CORRIDOR: "
                        "EV_CONFLICT cleared J1."
                    )

                    print(
                        "GREEN CORRIDOR: "
                        "EV_CONFLICT priority released."
                    )

                    self.active_vehicle = None

        # ====================================================
        # SEND FINAL ACTION TO EXISTING V3 ENVIRONMENT
        # ====================================================

        super()._apply_action(action)


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 70)
    print("PPO + GREEN CORRIDOR - CONFLICT 1")
    print("=" * 70)

    print()
    print("Scenario:")
    print(
        "Two emergency vehicles approach the same junction."
    )

    print(
        "First emergency vehicle gets priority."
    )

    print(
        "Second emergency vehicle waits."
    )

    print(
        "Priority switches after the first vehicle clears."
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

    env = ConflictGreenCorridorEnv(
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
        "Conflict Green Corridor is standing by."
    )
    print()

    total_reward = 0.0

    # ========================================================
    # SIMULATION LOOP
    # ========================================================

    try:

        for step in range(MAX_STEPS):

            # ------------------------------------------------
            # PPO predicts normal traffic action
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

                if env.active_vehicle is not None:

                    controller = (
                        f"GREEN CORRIDOR "
                        f"({env.active_vehicle})"
                    )

                emergency_status = []

                # ------------------------------------------------
                # EV64 status
                # ------------------------------------------------

                if EV1 in traci.vehicle.getIDList():

                    emergency_status.append(
                        f"EV64:"
                        f"{traci.vehicle.getRoadID(EV1)}/"
                        f"r{traci.vehicle.getRouteIndex(EV1)}/"
                        f"{traci.vehicle.getSpeed(EV1):.1f}"
                    )

                else:

                    emergency_status.append(
                        "EV64:cleared/not-active"
                    )

                # ------------------------------------------------
                # EV_CONFLICT status
                # ------------------------------------------------

                if EV2 in traci.vehicle.getIDList():

                    emergency_status.append(
                        f"EV_CONFLICT:"
                        f"{traci.vehicle.getRoadID(EV2)}/"
                        f"r{traci.vehicle.getRouteIndex(EV2)}/"
                        f"{traci.vehicle.getSpeed(EV2):.1f}"
                    )

                elif env.conflict_inserted:

                    emergency_status.append(
                        "EV_CONFLICT:cleared/not-active"
                    )

                else:

                    emergency_status.append(
                        "EV_CONFLICT:not-inserted"
                    )

                print(
                    f"Step {step:3d} | "
                    f"Controller: {controller:<30} | "
                    f"Waiting: {waiting:3} | "
                    f"Vehicles: {vehicles:3} | "
                    f"{' | '.join(emergency_status)}"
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

        env.close()

    # ========================================================
    # RESULT
    # ========================================================

    print()
    print("=" * 70)
    print("CONFLICT 1 DEMONSTRATION COMPLETE")
    print(
        f"Total reward: {total_reward:.2f}"
    )
    print("=" * 70)


# ============================================================
# PROGRAM ENTRY
# ============================================================

if __name__ == "__main__":

    main()