# import traci
# import time


# def activate_green_corridor(junction, phase):
#     print(f"GREEN CORRIDOR: Giving priority to {junction}")
#     traci.trafficlight.setPhase(junction, phase)
# def run_green_corridor():
#     sumo_cmd = [
#         "sumo-gui",
#         "-c",
#         "v3.sumocfg"
#     ]

#     traci.start(sumo_cmd)
   
#     print("SUMO started")
#     print("Green Corridor test started")

#     for step in range(300):
#         traci.simulationStep()
#         if step == 128:
#          traci.vehicle.setColor("64", (255, 0, 0, 255))
#          print("Vehicle 64 color:", traci.vehicle.getColor("64"))# At step 10, activate priority at J1
#         if step == 128:
#          activate_green_corridor("J1", 0)
       

#         if step == 150:
#          activate_green_corridor("J2", 2)
#         time.sleep(0.5)

#     traci.close()

#     print("Green Corridor test completed")


# if __name__ == "__main__":
#     run_green_corridor()

import traci
import time


EMERGENCY_VEHICLE = "64"

# Route of Vehicle 64:
# N1_J1 -> J1_J2 -> J2_N2

J1_GREEN_PHASE = 0
J2_GREEN_PHASE = 2


def force_phase(junction, phase):
    """Keep a junction on the required emergency phase."""
    current_phase = traci.trafficlight.getPhase(junction)

    if current_phase != phase:
        traci.trafficlight.setPhase(junction, phase)
        print(
            f"GREEN CORRIDOR: {junction} -> Phase {phase}"
        )


def run_green_corridor():

    sumo_cmd = [
        "sumo-gui",
        "-c",
        "v3.sumocfg"
    ]

    traci.start(sumo_cmd)

    print("SUMO started")
    print("Green Corridor test started")

    j1_active = False
    j2_active = False

    for step in range(500):

        traci.simulationStep()

        # Vehicle 64 has not departed yet
        if EMERGENCY_VEHICLE not in traci.vehicle.getIDList():
            time.sleep(0.05)
            continue

        # Make emergency vehicle red
        traci.vehicle.setColor(
            EMERGENCY_VEHICLE,
            (255, 0, 0, 255)
        )

        road = traci.vehicle.getRoadID(
            EMERGENCY_VEHICLE
        )

        route_index = traci.vehicle.getRouteIndex(
            EMERGENCY_VEHICLE
        )

        # --------------------------------------------------
        # STAGE 1
        # Emergency vehicle approaching J1
        # --------------------------------------------------

        if road == "N1_J1" and not j1_active:

            j1_active = True

            print(
                f"Emergency vehicle approaching J1 "
                f"(step {step})"
            )

        if j1_active and road == "N1_J1":

            force_phase(
                "J1",
                J1_GREEN_PHASE
            )

        # --------------------------------------------------
        # STAGE 2
        # Emergency vehicle crossed J1
        # and is travelling toward J2
        # --------------------------------------------------

        if (
            j1_active
            and road == "J1_J2"
            and not j2_active
        ):

            j1_active = False

            j2_active = True

            print(
                f"Emergency vehicle reached J1_J2 "
                f"(step {step})"
            )

            print(
                "GREEN CORRIDOR: Releasing J1"
            )

        if j2_active and road == "J1_J2":

            force_phase(
                "J2",
                J2_GREEN_PHASE
            )

        # --------------------------------------------------
        # STAGE 3
        # Emergency vehicle cleared J2
        # --------------------------------------------------

        if j2_active and road == "J2_N2":

            j2_active = False

            print(
                f"Emergency vehicle cleared J2 "
                f"(step {step})"
            )

            print(
                "GREEN CORRIDOR: Releasing J2"
            )

        # --------------------------------------------------
        # Status
        # --------------------------------------------------

        if step % 10 == 0:

            speed = traci.vehicle.getSpeed(
                EMERGENCY_VEHICLE
            )

            print(
                f"Step {step:3d} | "
                f"Road {road:<8} | "
                f"Route index {route_index} | "
                f"Speed {speed:.2f}"
            )

        time.sleep(0.05)

    traci.close()

    print("Green Corridor test completed")


if __name__ == "__main__":
    run_green_corridor()