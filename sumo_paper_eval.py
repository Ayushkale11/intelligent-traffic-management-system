"""
Ready-to-run SUMO multi-seed corridor evaluation script (with emissions & time-loss).
Works on the existing `sumo_ppo/sumo_v3_multi_junction/v3.sumocfg` OR any real
OpenStreetMap corridor exported via SUMO's `osmWebWizard.py`.

Install SUMO on Windows/Linux first:
  - Windows: https://sumo.dlr.de/docs/Downloads.php  (then add SUMO/bin to PATH)
  - Python:  pip install traci sumolib

Export a real city corridor from OpenStreetMap:
  python "%SUMO_HOME%\\tools\\osmWebWizard.py"
  # Select a 4-8 junction corridor -> Generate Scenario -> pass --sumocfg path/to/osm.sumocfg

Run:
  python sumo_paper_eval.py --sumocfg sumo_ppo/sumo_v3_multi_junction/v3.sumocfg --steps 300 --seeds 11 22 33 44 55
"""

import argparse
import csv
import json
import os
import shutil
import sys

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SUMOCFG = os.path.join(ROOT_DIR, "sumo_ppo", "sumo_v3_multi_junction", "v3.sumocfg")
OUT_DIR = os.path.join(ROOT_DIR, "research_results", "sumo")


def _check_sumo():
    sumo_bin = shutil.which("sumo")
    try:
        import traci  # noqa: F401
        has_traci = True
    except ImportError:
        has_traci = False
    return sumo_bin, has_traci


def _run_episode(sumocfg, mode, seed, steps):
    import traci

    cmd = [
        "sumo",
        "-c", sumocfg,
        "--seed", str(seed),
        "--no-step-log", "true",
        "--waiting-time-memory", "1000",
        "--step-length", "1.0",
    ]
    traci.start(cmd)
    try:
        tls_ids = list(traci.trafficlight.getIDList())
        total_wait_s = 0.0
        total_co2_mg = 0.0
        total_nox_mg = 0.0
        total_fuel_ml = 0.0
        veh_samples = 0
        arrived_total = 0
        phase_timers = {tid: 0 for tid in tls_ids}

        for _ in range(steps):
            if mode == "actuated":
                for tid in tls_ids:
                    phase_timers[tid] += 1
                    lanes = list(dict.fromkeys(traci.trafficlight.getControlledLanes(tid)))
                    halting = sum(traci.lane.getLastStepHaltingNumber(l) for l in lanes)
                    if phase_timers[tid] >= 10 and (halting == 0 or phase_timers[tid] >= 35):
                        logic = traci.trafficlight.getAllProgramLogics(tid)[0]
                        cur = traci.trafficlight.getPhase(tid)
                        traci.trafficlight.setPhase(tid, (cur + 1) % len(logic.phases))
                        phase_timers[tid] = 0
            elif mode == "max_pressure":
                for tid in tls_ids:
                    phase_timers[tid] += 1
                    if phase_timers[tid] >= 10:
                        logic = traci.trafficlight.getAllProgramLogics(tid)[0]
                        links = traci.trafficlight.getControlledLinks(tid)
                        best_phase, best_p = traci.trafficlight.getPhase(tid), -1e9
                        for p_idx, phase in enumerate(logic.phases):
                            if "y" in phase.state.lower() or "g" not in phase.state.lower():
                                continue
                            pressure = 0.0
                            for l_idx, ch in enumerate(phase.state):
                                if ch in ("G", "g") and l_idx < len(links) and links[l_idx]:
                                    in_lane, out_lane, _ = links[l_idx][0]
                                    pressure += traci.lane.getLastStepHaltingNumber(in_lane) - 0.5 * traci.lane.getLastStepHaltingNumber(out_lane)
                            if pressure > best_p:
                                best_p, best_phase = pressure, p_idx
                        if best_phase != traci.trafficlight.getPhase(tid):
                            traci.trafficlight.setPhase(tid, best_phase)
                            phase_timers[tid] = 0

            traci.simulationStep()
            arrived_total += traci.simulation.getArrivedNumber()
            vids = traci.vehicle.getIDList()
            veh_samples += len(vids)
            for vid in vids:
                total_wait_s += traci.vehicle.getWaitingTime(vid)
                total_co2_mg += traci.vehicle.getCO2Emission(vid)
                total_nox_mg += traci.vehicle.getNOxEmission(vid)
                total_fuel_ml += traci.vehicle.getFuelConsumption(vid)

        return {
            "mode": mode,
            "seed": seed,
            "steps": steps,
            "throughput_arrived": arrived_total,
            "avg_wait_per_veh_s": round(total_wait_s / max(1, veh_samples), 3),
            "co2_g": round(total_co2_mg / 1000.0, 2),
            "nox_g": round(total_nox_mg / 1000.0, 4),
            "fuel_ml": round(total_fuel_ml, 2),
        }
    finally:
        traci.close()


def main():
    parser = argparse.ArgumentParser(description="Multi-seed SUMO + emissions evaluation for Track B paper.")
    parser.add_argument("--sumocfg", default=DEFAULT_SUMOCFG)
    parser.add_argument("--steps", type=int, default=300)
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 22, 33, 44, 55])
    parser.add_argument("--modes", nargs="+", default=["fixed_time", "actuated", "max_pressure"])
    args = parser.parse_args()

    sumo_bin, has_traci = _check_sumo()
    if not sumo_bin or not has_traci:
        print(
            "[sumo-eval] SUMO / TraCI not installed on this machine.\n"
            f"  sumo binary: {sumo_bin or 'NOT FOUND'}\n"
            f"  traci module: {'OK' if has_traci else 'NOT FOUND'}\n"
            "  Install SUMO + `pip install traci sumolib`, then re-run:\n"
            f"    python sumo_paper_eval.py --sumocfg \"{args.sumocfg}\" --steps {args.steps}",
            file=sys.stderr,
        )
        sys.exit(2)

    if not os.path.exists(args.sumocfg):
        print(f"[sumo-eval] Config not found: {args.sumocfg}", file=sys.stderr)
        sys.exit(1)

    os.makedirs(OUT_DIR, exist_ok=True)
    rows = []
    for mode in args.modes:
        for seed in args.seeds:
            print(f"[sumo-eval] Running mode={mode} seed={seed}...")
            rows.append(_run_episode(args.sumocfg, mode, seed, args.steps))

    csv_path = os.path.join(OUT_DIR, "sumo_emissions_multiseed.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    json_path = os.path.join(OUT_DIR, "sumo_emissions_multiseed.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)
    print(f"[sumo-eval] Saved {csv_path} and {json_path}")


if __name__ == "__main__":
    main()
