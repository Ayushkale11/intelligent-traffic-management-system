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

MAX_STEPS = 500

STEP_DELAY = 0.05


# ============================================================
# GREEN CORRIDOR ENVIRONMENT
# ============================================================

class GreenCorridorEnv(SumoTrafficEnvV3):

    def __init__(self, *args, **kwargs):

        super().__init__(*args, **kwargs)

        self.j1_active = False
        self.j2_active = False

        self.emergency_color_set = False

    # ========================================================
    # APPLY PPO ACTION + GREEN CORRIDOR OVERRIDE
    # ========================================================

    def _apply_action(self, action):

        # Convert PPO action to NumPy array
        action = np.asarray(
            action,
            dtype=np.int64
        ).flatten().copy()

        # We expect:
        # [J1, J2, J3, J4]

        if len(action) != 4:

            raise ValueError(
                "Expected PPO action [J1, J2, J3, J4]"
            )

        # ====================================================
        # CHECK FOR EMERGENCY VEHICLE
        # ====================================================

        vehicle_ids = traci.vehicle.getIDList()

        if EMERGENCY_VEHICLE in vehicle_ids:

            # ------------------------------------------------
            # Color emergency vehicle red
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
                    "Emergency vehicle 64 detected"
                )

            # ------------------------------------------------
            # Get vehicle route information
            # ------------------------------------------------

            route_index = traci.vehicle.getRouteIndex(
                EMERGENCY_VEHICLE
            )

            road = traci.vehicle.getRoadID(
                EMERGENCY_VEHICLE
            )

            # =================================================
            # STAGE 1
            # Vehicle is approaching / crossing J1
            #
            # Route:
            # N1_J1 -> J1_J2 -> J2_N2
            # =================================================

            if route_index == 0:

                if not self.j1_active:

                    self.j1_active = True

                    print(
                        f"GREEN CORRIDOR: "
                        f"J1 priority activated "
                        f"(road={road})"
                    )

                # ------------------------------------------------
                # Force J1 emergency direction
                # ------------------------------------------------

                action[0] = 0

            # =================================================
            # STAGE 2
            # Vehicle is travelling from J1 to J2
            # =================================================

            elif route_index == 1:

                # ------------------------------------------------
                # Release J1
                # ------------------------------------------------

                if self.j1_active:

                    self.j1_active = False

                    print(
                        "GREEN CORRIDOR: "
                        "J1 released - PPO resumes"
                    )

                # ------------------------------------------------
                # Activate J2
                # ------------------------------------------------

                if not self.j2_active:

                    self.j2_active = True

                    print(
                        f"GREEN CORRIDOR: "
                        f"J2 priority activated "
                        f"(road={road})"
                    )

                # ------------------------------------------------
                # Force J2 emergency direction
                # ------------------------------------------------

                action[1] = 2

            # =================================================
            # STAGE 3
            # Vehicle has cleared J2
            # =================================================

            elif route_index >= 2:

                if self.j2_active:

                    self.j2_active = False

                    print(
                        "GREEN CORRIDOR: "
                        "J2 released - PPO resumes"
                    )

        # ====================================================
        # SEND FINAL ACTION TO EXISTING V3 ENVIRONMENT
        # ====================================================

        super()._apply_action(action)


# ============================================================
# MAIN
# ============================================================

def main():

    print()
    print("=" * 65)
    print("PPO + GREEN CORRIDOR V3 DEMONSTRATION")
    print("=" * 65)

    # ========================================================
    # MODEL
    # ========================================================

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

    env = GreenCorridorEnv(
        project_dir=PROJECT_DIR,
        gui=True,
        max_steps=MAX_STEPS,
        step_length=1.0
    )

    print("Environment created.")

    # ========================================================
    # LOAD PPO MODEL
    # ========================================================

    model = PPO.load(
        MODEL_PATH,
        env=env
    )

    print("PPO V3 model loaded.")

    # ========================================================
    # RESET ENVIRONMENT
    # ========================================================

    print()
    print("Starting SUMO-GUI...")

    observation, info = env.reset()

    print()
    print("SUMO-GUI connected.")
    print()
    print("PPO adaptive traffic control running.")
    print(
        "Green Corridor is standing by "
        "for Vehicle 64."
    )
    print()

    total_reward = 0.0

    # ========================================================
    # RUN SIMULATION
    # ========================================================

    try:

        for step in range(MAX_STEPS):

            # ------------------------------------------------
            # PPO predicts normal traffic signal action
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
            #
            # Inside env.step():
            #
            # GreenCorridorEnv._apply_action()
            #        ↓
            # PPO action may be overridden
            # for the emergency vehicle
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
            # STATUS OUTPUT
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

                # ------------------------------------------------
                # Emergency vehicle status
                # ------------------------------------------------

                emergency_status = "not departed"

                if (
                    EMERGENCY_VEHICLE
                    in traci.vehicle.getIDList()
                ):

                    emergency_status = (
                        f"road="
                        f"{traci.vehicle.getRoadID(EMERGENCY_VEHICLE)} "
                        f"speed="
                        f"{traci.vehicle.getSpeed(EMERGENCY_VEHICLE):.2f} "
                        f"routeIndex="
                        f"{traci.vehicle.getRouteIndex(EMERGENCY_VEHICLE)}"
                    )

                # ------------------------------------------------
                # Current controller
                # ------------------------------------------------

                controller = "PPO"

                if (
                    env.j1_active
                    or env.j2_active
                ):

                    controller = "GREEN CORRIDOR"

                # ------------------------------------------------
                # Print status
                # ------------------------------------------------

                print(
                    f"Step {step:3d} | "
                    f"Controller: {controller:<15} | "
                    f"PPO Action: {action.tolist()} | "
                    f"Waiting: {waiting:3} | "
                    f"Vehicles: {vehicles:3} | "
                    f"Emergency: {emergency_status}"
                )

            # =================================================
            # CHECK TERMINATION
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

        env.close()

    # ========================================================
    # COMPLETE
    # ========================================================

    print()
    print("=" * 65)
    print("PPO + GREEN CORRIDOR DEMONSTRATION COMPLETE")
    print(
        f"Total reward: {total_reward:.2f}"
    )
    print("=" * 65)


# ============================================================
# PROGRAM ENTRY
# ============================================================

if __name__ == "__main__":

    main()