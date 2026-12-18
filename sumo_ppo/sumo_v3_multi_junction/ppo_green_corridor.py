# import os
# import sys
# import time
# import numpy as np
# import traci
# from stable_baselines3 import PPO

# # ============================================================
# # PROJECT PATH
# # ============================================================

# PROJECT_DIR = os.path.dirname(
#     os.path.abspath(__file__)
# )

# if PROJECT_DIR not in sys.path:
#     sys.path.insert(0, PROJECT_DIR)

# from traffic_env_v3 import SumoTrafficEnvV3


# # ============================================================
# # CONFIGURATION
# # ============================================================

# MODEL_PATH = os.path.join(
#     PROJECT_DIR,
#     "results",
#     "models",
#     "ppo_v3.zip"
# )

# EMERGENCY_VEHICLE = "64"

# MAX_STEPS = 500
# STEP_DELAY = 0.05


# # ============================================================
# # GREEN CORRIDOR ENVIRONMENT
# # ============================================================

# class GreenCorridorEnv(SumoTrafficEnvV3):

#     def __init__(self, *args, **kwargs):

#         super().__init__(*args, **kwargs)

#         self.j1_active = False
#         self.j2_active = False
#         self.emergency_color_set = False

#     # --------------------------------------------------------
#     # Override PPO action only when emergency vehicle needs it
#     # --------------------------------------------------------

#     def _apply_action(self, action):

#         action = np.asarray(
#             action,
#             dtype=np.int64
#         ).flatten().copy()

#         if len(action) != 4:
#             raise ValueError(
#                 "Expected PPO action [J1, J2, J3, J4]"
#             )

#         # ----------------------------------------------------
#         # Check whether emergency vehicle exists
#         # ----------------------------------------------------

#         vehicle_ids = traci.vehicle.getIDList()

#         if EMERGENCY_VEHICLE in vehicle_ids:

#             # Make emergency vehicle red in SUMO-GUI
#             if not self.emergency_color_set:

#                 traci.vehicle.setColor(
#                     EMERGENCY_VEHICLE,
#                     (255, 0, 0, 255)
#                 )

#                 self.emergency_color_set = True

#                 print()
#                 print(
#                     "GREEN CORRIDOR: Emergency vehicle 64 detected"
#                 )

#             route_index = traci.vehicle.getRouteIndex(
#                 EMERGENCY_VEHICLE
#             )

#             road = traci.vehicle.getRoadID(
#                 EMERGENCY_VEHICLE
#             )

#             # ------------------------------------------------
#             # ROUTE INDEX 0
#             #
#             # N1_J1 / internal J1
#             #
#             # Emergency vehicle is approaching/crossing J1
#             # ------------------------------------------------

#             if route_index == 0:

#                 if not self.j1_active:

#                     self.j1_active = True

#                     print(
#                         f"GREEN CORRIDOR: J1 priority activated "
#                         f"(road={road})"
#                     )

#                 # J1 emergency direction
#                 action[0] = 0

#             # ------------------------------------------------
#             # ROUTE INDEX 1
#             #
#             # J1_J2 / internal J2
#             #
#             # Emergency vehicle is approaching/crossing J2
#             # ------------------------------------------------

#             elif route_index == 1:

#                 if self.j1_active:

#                     self.j1_active = False

#                     print(
#                         "GREEN CORRIDOR: J1 released - PPO resumes"
#                     )

#                 if not self.j2_active:

#                     self.j2_active = True

#                     print(
#                         f"GREEN CORRIDOR: J2 priority activated "
#                         f"(road={road})"
#                     )

#                 # J2 emergency direction
#                 action[1] = 2

#             # ------------------------------------------------
#             # ROUTE INDEX 2
#             #
#             # J2_N2
#             #
#             # Emergency vehicle has cleared J2
#             # ------------------------------------------------

#             elif route_index >= 2:

#                 if self.j2_active:

#                     self.j2_active = False

#                     print(
#                         "GREEN CORRIDOR: J2 released - PPO resumes"
#                     )

#         # ----------------------------------------------------
#         # Let the existing V3 environment apply the action
#         # ----------------------------------------------------

#         super()._apply_action(action)


# # ============================================================
# # MAIN
# # ============================================================

# def main():

#     print()
#     print("=" * 65)
#     print("PPO + GREEN CORRIDOR V3 DEMONSTRATION")
#     print("=" * 65)

#     print()
#     print("Model:")
#     print(MODEL_PATH)

#     if not os.path.exists(MODEL_PATH):

#         raise FileNotFoundError(
#             f"PPO model not found:\n{MODEL_PATH}"
#         )

#     # --------------------------------------------------------
#     # Create environment
#     # --------------------------------------------------------

#     print()
#     print("Creating SUMO-GUI environment...")

#     env = GreenCorridorEnv(
#         project_dir=PROJECT_DIR,
#         gui=True,
#         max_steps=MAX_STEPS,
#         step_length=1.0
#     )

#     print("Environment created.")

#     # --------------------------------------------------------
#     # Load trained PPO
#     # --------------------------------------------------------

#     model = PPO.load(
#         MODEL_PATH,
#         env=env
#     )

#     print("PPO V3 model loaded.")

#     # --------------------------------------------------------
#     # Reset
#     # --------------------------------------------------------

#     print()
#     print("Starting SUMO-GUI...")

#     observation, info = env.reset()

#     print()
#     print("SUMO-GUI connected.")
#     print()
#     print("PPO adaptive traffic control running.")
#     print("Green Corridor is standing by for Vehicle 64.")
#     print()

#     total_reward = 0.0

#     try:

#         for step in range(MAX_STEPS):

#             # ------------------------------------------------
#             # PPO chooses normal traffic signal action
#             # ------------------------------------------------

#             action, _ = model.predict(
#                 observation,
#                 deterministic=True
#             )

#             action = np.asarray(
#                 action,
#                 dtype=np.int64
#             ).flatten()

#             # ------------------------------------------------
#             # Environment step
#             #
#             # GreenCorridorEnv._apply_action()
#             # temporarily overrides J1/J2 when needed.
#             # ------------------------------------------------

#             (
#                 observation,
#                 reward,
#                 terminated,
#                 truncated,
#                 info
#             ) = env.step(action)

#             total_reward += float(reward)

#             # ------------------------------------------------
#             # Status
#             # ------------------------------------------------

#             # if step % 10 == 0:

#             #     waiting = info.get(
#             #         "total_waiting",
#             #         0
#             #     )

#             #     vehicles = info.get(
#             #         "total_vehicles",
#             #         0
#             #     )

#             #     print(
#             #         f"Step {step:3d} | "
#             #         f"PPO Action {action.tolist()} | "
#             #         f"Waiting {waiting:3} | "
#             #         f"Vehicles {vehicles:3}"
#             #     )
#         if step % 10 == 0:

#             waiting = info.get(
#              "total_waiting",
#              0
#                )

#             vehicles = info.get(
#              "total_vehicles",
#              0
#              )

#             emergency_status = "not departed"

#             if EMERGENCY_VEHICLE in traci.vehicle.getIDList():

#              emergency_status = (
#                  f"road={traci.vehicle.getRoadID(EMERGENCY_VEHICLE)} "
#                  f"speed={traci.vehicle.getSpeed(EMERGENCY_VEHICLE):.2f} "
#                  f"routeIndex={traci.vehicle.getRouteIndex(EMERGENCY_VEHICLE)}"
#                  )

#         print(
#               f"Step {step:3d} | "
#               f"PPO Action {action.tolist()} | "
#               f"Waiting {waiting:3} | "
#               f"Vehicles {vehicles:3} | "
#               f"Emergency: {emergency_status}"
#          )
#         if terminated or truncated:

#                 print()
#                 print("Simulation finished.")
      

#         time.sleep(STEP_DELAY)

#     except KeyboardInterrupt:

#         print()
#         print("Stopped by user.")

#     finally:

#         env.close()

#     print()
#     print("=" * 65)
#     print("PPO + GREEN CORRIDOR DEMONSTRATION COMPLETE")
#     print(f"Total reward: {total_reward:.2f}")
#     print("=" * 65)


# if __name__ == "__main__":
#     main()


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

        action = np.asarray(
            action,
            dtype=np.int64
        ).flatten().copy()

        if len(action) != 4:

            raise ValueError(
                "Expected PPO action [J1, J2, J3, J4]"
            )

        # ----------------------------------------------------
        # Check emergency vehicle
        # ----------------------------------------------------

        vehicle_ids = traci.vehicle.getIDList()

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
                    "Emergency vehicle 64 detected"
                )

            # ------------------------------------------------
            # Read emergency vehicle position
            # ------------------------------------------------

            route_index = traci.vehicle.getRouteIndex(
                EMERGENCY_VEHICLE
            )

            road = traci.vehicle.getRoadID(
                EMERGENCY_VEHICLE
            )

            # =================================================
            # STAGE 1
            # N1_J1 / internal J1
            # =================================================

            if route_index == 0:

                if not self.j1_active:

                    self.j1_active = True

                    print(
                        "GREEN CORRIDOR: "
                        f"J1 priority activated "
                        f"(road={road})"
                    )

                # Emergency movement through J1
                action[0] = 0

            # =================================================
            # STAGE 2
            # J1_J2 / internal J2
            # =================================================

            elif route_index == 1:

                if self.j1_active:

                    self.j1_active = False

                    print(
                        "GREEN CORRIDOR: "
                        "J1 released - PPO resumes"
                    )

                if not self.j2_active:

                    self.j2_active = True

                    print(
                        "GREEN CORRIDOR: "
                        f"J2 priority activated "
                        f"(road={road})"
                    )

                # Emergency movement through J2
                action[1] = 2

            # =================================================
            # STAGE 3
            # J2_N2
            # =================================================

            elif route_index >= 2:

                if self.j2_active:

                    self.j2_active = False

                    print(
                        "GREEN CORRIDOR: "
                        "J2 released - PPO resumes"
                    )

        # ----------------------------------------------------
        # Let existing V3 environment apply final action
        # ----------------------------------------------------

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
        "Green Corridor is standing by "
        "for Vehicle 64."
    )
    print()

    total_reward = 0.0

    # ========================================================
    # SIMULATION LOOP
    # ========================================================

    try:

        for step in range(MAX_STEPS):

            # ------------------------------------------------
            # PPO chooses normal action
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
            # Apply action / Green Corridor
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

                controller = "PPO"

                if (
                    env.j1_active
                    or env.j2_active
                ):

                    controller = "GREEN CORRIDOR"

                print(
                    f"Step {step:3d} | "
                    f"Controller: {controller:<15} | "
                    f"PPO Action: {action.tolist()} | "
                    f"Waiting: {waiting:3} | "
                    f"Vehicles: {vehicles:3} | "
                    f"Emergency: {emergency_status}"
                )

            # ------------------------------------------------
            # Check termination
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
    # FINAL RESULT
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