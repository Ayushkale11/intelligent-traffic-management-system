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
EV2 = "EV_J3J4"

MAX_STEPS = 500
STEP_DELAY = 0.05


# ============================================================
# INDEPENDENT GREEN CORRIDOR ENVIRONMENT
# ============================================================

class IndependentCorridorEnv(SumoTrafficEnvV3):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.ev2_inserted = False

        self.ev1_active = False
        self.ev2_active = False

        self.ev1_color_set = False
        self.ev2_color_set = False

    # ========================================================
    # INSERT SECOND EMERGENCY VEHICLE
    # ========================================================

    def insert_ev2(self):

        if self.ev2_inserted:
            return

        traci.route.add(
            "j3j4_emergency_route",
            [
                "W2_J3",
                "J3_J4",
                "J4_E2"
            ]
        )

        traci.vehicle.add(
            EV2,
            "j3j4_emergency_route",
            depart="now",
            departLane="first",
            departPos="base",
            departSpeed="max"
        )

        self.ev2_inserted = True

        print()
        print(
            "SCENARIO: Second emergency vehicle inserted."
        )

        print(
            "EV_J3J4 route: "
            "W2_J3 -> J3_J4 -> J4_E2"
        )

    # ========================================================
    # APPLY PPO ACTION + TWO INDEPENDENT CORRIDORS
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
        # EV64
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
                    "GREEN CORRIDOR: EV64 detected."
                )

            ev1_route_index = traci.vehicle.getRouteIndex(
                EV1
            )

            ev1_road = traci.vehicle.getRoadID(
                EV1
            )

            # ------------------------------------------------
            # EV64 on N1_J1
            # ------------------------------------------------

            if ev1_route_index == 0:

                if not self.ev1_active:

                    self.ev1_active = True

                    print(
                        "GREEN CORRIDOR: "
                        "EV64 -> J1 priority"
                    )

                # J1 phase 0
                action[0] = 0

            # ------------------------------------------------
            # EV64 on J1_J2
            # ------------------------------------------------

            elif ev1_route_index == 1:

                if self.ev1_active:

                    self.ev1_active = False

                    print(
                        "GREEN CORRIDOR: "
                        "EV64 J1 released"
                    )

                if not self.ev2_inserted:

                    self.insert_ev2()

                # J2 phase 2
                action[1] = 2

                if not self.ev2_active:

                    self.ev2_active = True

                    print(
                        "GREEN CORRIDOR: "
                        "EV_J3J4 -> J3/J4 corridor active"
                    )

                print(
                    f"EV64 road={ev1_road}"
                )

            # ------------------------------------------------
            # EV64 cleared J2
            # ------------------------------------------------

            elif ev1_route_index >= 2:

                if self.ev1_active:

                    self.ev1_active = False

                    print(
                        "GREEN CORRIDOR: "
                        "EV64 corridor completed"
                    )

        # ====================================================
        # EV_J3J4
        # ====================================================

        vehicle_ids = traci.vehicle.getIDList()

        if EV2 in vehicle_ids:

            if not self.ev2_color_set:

                traci.vehicle.setColor(
                    EV2,
                    (255, 165, 0, 255)
                )

                self.ev2_color_set = True

                print(
                    "GREEN CORRIDOR: "
                    "EV_J3J4 detected."
                )

            ev2_route_index = traci.vehicle.getRouteIndex(
                EV2
            )

            # ------------------------------------------------
            # EV2 on W2_J3
            # ------------------------------------------------

            if ev2_route_index == 0:

                self.ev2_active = True

                # J3 phase 0
                action[2] = 0

            # ------------------------------------------------
            # EV2 on J3_J4
            # ------------------------------------------------

            elif ev2_route_index == 1:

                self.ev2_active = True

                # J4 phase 0
                action[3] = 0

            # ------------------------------------------------
            # EV2 cleared J4
            # ------------------------------------------------

            elif ev2_route_index >= 2:

                if self.ev2_active:

                    self.ev2_active = False

                    print(
                        "GREEN CORRIDOR: "
                        "EV_J3J4 corridor completed"
                    )

        # ====================================================
        # APPLY FINAL ACTION THROUGH V3
        # ====================================================

        super()._apply_action(action)


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 70)
    print("PPO + GREEN CORRIDOR - CONFLICT 2")
    print("=" * 70)

    print()
    print("Scenario:")
    print(
        "Two emergency vehicles use different corridors."
    )

    print(
        "EV64 -> J1/J2"
    )

    print(
        "EV_J3J4 -> J3/J4"
    )

    print(
        "Both corridors can operate independently."
    )

    print()
    print("Model:")
    print(MODEL_PATH)

    if not os.path.exists(MODEL_PATH):

        raise FileNotFoundError(
            f"PPO model not found:\n{MODEL_PATH}"
        )

    # ========================================================
    # ENVIRONMENT
    # ========================================================

    print()
    print("Creating SUMO-GUI environment...")

    env = IndependentCorridorEnv(
        project_dir=PROJECT_DIR,
        gui=True,
        max_steps=MAX_STEPS,
        step_length=1.0
    )

    print("Environment created.")

    # ========================================================
    # PPO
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
        "Independent Green Corridors are standing by."
    )
    print()

    total_reward = 0.0

    # ========================================================
    # SIMULATION
    # ========================================================

    try:

        for step in range(MAX_STEPS):

            # PPO action

            action, _ = model.predict(
                observation,
                deterministic=True
            )

            action = np.asarray(
                action,
                dtype=np.int64
            ).flatten()

            # Environment step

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

                active_corridors = []

                if env.ev1_active:

                    active_corridors.append(
                        "EV64:J1/J2"
                    )

                if env.ev2_active:

                    active_corridors.append(
                        "EV_J3J4:J3/J4"
                    )

                if not active_corridors:

                    controller = "PPO"

                else:

                    controller = (
                        "PPO + "
                        + " + ".join(active_corridors)
                    )

                ev_status = []

                # EV64

                if EV1 in traci.vehicle.getIDList():

                    ev_status.append(
                        f"EV64:"
                        f"{traci.vehicle.getRoadID(EV1)}/"
                        f"r{traci.vehicle.getRouteIndex(EV1)}/"
                        f"{traci.vehicle.getSpeed(EV1):.1f}"
                    )

                else:

                    ev_status.append(
                        "EV64:inactive"
                    )

                # EV_J3J4

                if EV2 in traci.vehicle.getIDList():

                    ev_status.append(
                        f"EV_J3J4:"
                        f"{traci.vehicle.getRoadID(EV2)}/"
                        f"r{traci.vehicle.getRouteIndex(EV2)}/"
                        f"{traci.vehicle.getSpeed(EV2):.1f}"
                    )

                elif env.ev2_inserted:

                    ev_status.append(
                        "EV_J3J4:inactive"
                    )

                else:

                    ev_status.append(
                        "EV_J3J4:not-inserted"
                    )

                print(
                    f"Step {step:3d} | "
                    f"Controller: {controller:<35} | "
                    f"Waiting: {waiting:3} | "
                    f"Vehicles: {vehicles:3} | "
                    f"{' | '.join(ev_status)}"
                )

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

    print()
    print("=" * 70)
    print("CONFLICT 2 DEMONSTRATION COMPLETE")
    print(
        f"Total reward: {total_reward:.2f}"
    )
    print("=" * 70)


# ============================================================
# PROGRAM ENTRY
# ============================================================

if __name__ == "__main__":

    main()