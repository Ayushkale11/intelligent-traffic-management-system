import traci
from stable_baselines3 import PPO

from traffic_env_v3 import SumoTrafficEnvV3


# ============================================================
# CONFIGURATION
# ============================================================

MODEL_PATH = "results/models/ppo_v3.zip"

ACCIDENT_EDGE = "J1_J2"

NORMAL_SPEED = 13.9
ACCIDENT_SPEED = 0.1

ACCIDENT_STEP = 130
TOTAL_STEPS = 650

EMERGENCY_ID = "64"


# ============================================================
# BASELINE ENVIRONMENT
# ============================================================

class AccidentBaselineEnv(SumoTrafficEnvV3):

    def __init__(self):

        # Same simulation length and GUI as Smart version.
        # No Green Corridor logic is added.
        super().__init__(
            max_steps=TOTAL_STEPS,
            gui=True
        )


# ============================================================
# ACCIDENT
# ============================================================

def activate_accident():

    print("\n" + "=" * 70)
    print("ACCIDENT DETECTED - BASELINE SCENARIO")
    print("=" * 70)

    print(
        f"Accident simulated on edge {ACCIDENT_EDGE}"
    )

    # Same accident model used by smart version.
    # We slow the road rather than removing it.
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
# AVERAGE WAITING TIME
# ============================================================

def get_average_waiting_time():

    try:

        vehicle_ids = (
            traci.vehicle.getIDList()
        )

        if not vehicle_ids:

            return 0.0

        total_waiting = 0.0

        for vehicle_id in vehicle_ids:

            total_waiting += (
                traci.vehicle.getWaitingTime(
                    vehicle_id
                )
            )

        return (
            total_waiting
            / len(vehicle_ids)
        )

    except Exception:

        return 0.0


# ============================================================
# EMERGENCY VEHICLE STATUS
# ============================================================

def emergency_reached_destination():

    try:

        vehicle_ids = (
            traci.vehicle.getIDList()
        )

        if EMERGENCY_ID not in vehicle_ids:

            return False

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

        if not route:

            return False

        if route_index < 0:

            return False

        if route_index >= len(route):

            return False

        return (
            route[route_index] == "J2_N2"
        )

    except Exception:

        return False


# ============================================================
# MAIN
# ============================================================

def main():

    print("\n" + "=" * 70)

    print(
        "PPO + ACCIDENT BASELINE"
    )

    print("=" * 70)

    print(
        "This experiment contains:"
    )

    print(
        "PPO signal control + accident only"
    )

    print(
        "No emergency rerouting"
    )

    print(
        "No Green Corridor"
    )

    print(
        "No normal-vehicle rerouting"
    )

    print(
        "No adaptive congestion control"
    )

    print("=" * 70)

    # --------------------------------------------------------
    # Load PPO
    # --------------------------------------------------------

    print(
        "\nLoading PPO model..."
    )

    model = PPO.load(
        MODEL_PATH
    )

    # --------------------------------------------------------
    # Environment
    # --------------------------------------------------------

    env = AccidentBaselineEnv()

    observation, info = (
        env.reset()
    )

    accident_active = False

    # ========================================================
    # METRICS
    # ========================================================

    baseline_waiting_samples = []

    accident_waiting_samples = []

    emergency_start_step = None

    emergency_arrival_step = None

    emergency_reported = False

    # ========================================================
    # SIMULATION
    # ========================================================

    print(
        f"\nSimulation started for "
        f"{TOTAL_STEPS} steps."
    )

    for step in range(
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

            emergency_start_step = step

            # Make EV64 visible in GUI only.
            # This does NOT alter its behavior.
            try:

                if (
                    EMERGENCY_ID
                    in traci.vehicle.getIDList()
                ):

                    traci.vehicle.setColor(
                        EMERGENCY_ID,
                        (255, 0, 0, 255)
                    )

            except Exception:

                pass

        # ====================================================
        # PPO ONLY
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
        # IMPORTANT:
        # Stop before making TraCI calls if environment ended.
        # ====================================================

        if terminated or truncated:

            break

        # ====================================================
        # WAITING METRICS
        # ====================================================

        if step >= 90:

            avg_waiting = (
                get_average_waiting_time()
            )

            if step < ACCIDENT_STEP:

                baseline_waiting_samples.append(
                    avg_waiting
                )

            else:

                accident_waiting_samples.append(
                    avg_waiting
                )

        # ====================================================
        # EMERGENCY ARRIVAL
        # ====================================================

        if (
            accident_active
            and not emergency_reported
        ):

            if emergency_reached_destination():

                emergency_arrival_step = step

                emergency_reported = True

                print(
                    "\nBASELINE: "
                    "Emergency vehicle reached N2"
                )

        # ====================================================
        # MONITORING
        # ====================================================

        if step % 10 == 0:

            incident_halted, incident_speed = (
                get_incident_congestion()
            )

            avg_waiting = (
                get_average_waiting_time()
            )

            print(
                f"STEP {step:3d} | "
                f"Incident halt="
                f"{incident_halted:2d} | "
                f"Incident speed="
                f"{incident_speed:5.2f} | "
                f"Avg waiting="
                f"{avg_waiting:6.2f}"
            )

    # ========================================================
    # PERFORMANCE METRICS
    # ========================================================

    baseline_avg_waiting = (
        sum(baseline_waiting_samples)
        / len(baseline_waiting_samples)
        if baseline_waiting_samples
        else 0.0
    )

    accident_avg_waiting = (
        sum(accident_waiting_samples)
        / len(accident_waiting_samples)
        if accident_waiting_samples
        else 0.0
    )

    print("\n" + "=" * 70)

    print(
        "BASELINE PERFORMANCE METRICS"
    )

    print("=" * 70)

    print(
        f"Average waiting before accident : "
        f"{baseline_avg_waiting:.2f} s"
    )

    print(
        f"Average waiting after accident  : "
        f"{accident_avg_waiting:.2f} s"
    )

    if (
        emergency_start_step is not None
        and emergency_arrival_step is not None
    ):

        emergency_time = (
            emergency_arrival_step
            - emergency_start_step
        )

        print(
            f"Emergency response time        : "
            f"{emergency_time} steps"
        )

    else:

        print(
            "Emergency response time        : "
            "NOT REACHED"
        )

    print(
        "\nNormal vehicles rerouted        : 0"
    )

    print(
        "Green Corridor                  : NO"
    )

    print(
        "Adaptive congestion control     : NO"
    )

    print(
        "PPO signal control              : YES"
    )

    print("=" * 70)

    # ========================================================
    # CLOSE
    # ========================================================

    try:

        env.close()

    except Exception:

        pass


# ============================================================
# ENTRY POINT
# ============================================================

if __name__ == "__main__":

    main()