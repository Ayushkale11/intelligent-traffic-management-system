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


def _green_phases(logic):
    """Return list of (phase_idx, state_str) for green-only phases (no yellow)."""
    return [
        (i, p.state)
        for i, p in enumerate(logic.phases)
        if "g" in p.state.lower() and "y" not in p.state.lower()
    ]


def _make_yellow_state(cur_state, target_state):
    """Any movement losing green transitions to yellow; retained greens stay green; others red."""
    out = []
    for c, n in zip(cur_state, target_state):
        if c in ("G", "g") and n not in ("G", "g"):
            out.append("y")
        elif c in ("G", "g"):
            out.append(c)
        else:
            out.append("r")
    return "".join(out)


def _open_traci(cmd):
    """Launch SUMO with an explicit localhost --remote-port and connect via traci.init()."""
    import socket
    import subprocess
    import time
    import traci

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    full_cmd = list(cmd) + ["--remote-port", str(port)]
    proc = subprocess.Popen(full_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.15)
    try:
        traci.init(port, numRetries=20)
    except Exception:
        proc.kill()
        raise
    return proc


def _run_episode_equal_clearance(
    sumocfg,
    mode,
    seed,
    steps,
    min_green_s=10,
    fixed_green_s=30,
    max_green_s=30,
    yellow_s=3,
    all_red_s=2,
):
    """
    Phase 4 equal-clearance SUMO runner (does NOT edit v3.net.xml).

    Enforces identical clearance for fixed_time, actuated, and max_pressure:
      GREEN -> yellow_s (3 s) YELLOW -> all_red_s (2 s) ALL-RED -> NEXT GREEN
    with identical min_green_s (10 s). Logs tripinfo vehicle-level rows and
    converts getFuelConsumption() from mg/s to grams (fuel_g).
    """
    import tempfile
    import xml.etree.ElementTree as ET
    import traci

    with tempfile.TemporaryDirectory() as tmp:
        tripinfo_path = os.path.join(tmp, f"tripinfo_{mode}_{seed}_{steps}.xml")
        cmd = [
            "sumo",
            "-c", sumocfg,
            "--seed", str(seed),
            "--no-step-log", "true",
            "--waiting-time-memory", "1000",
            "--step-length", "1.0",
            "--tripinfo-output", tripinfo_path,
        ]
        proc = _open_traci(cmd)
        try:
            tls_ids = list(traci.trafficlight.getIDList())
            green_phases = {}
            ctrl_state = {}
            for tid in tls_ids:
                logic = traci.trafficlight.getAllProgramLogics(tid)[0]
                gp = _green_phases(logic)
                green_phases[tid] = gp
                # Initialize explicitly on first green phase (index 0 in gp)
                init_idx, init_state = gp[0]
                traci.trafficlight.setRedYellowGreenState(tid, init_state)
                ctrl_state[tid] = {
                    "gp_pos": 0,           # current index in green_phases[tid]
                    "phase_idx": init_idx,
                    "state_str": init_state,
                    "stage": "GREEN",      # GREEN | YELLOW | ALL_RED
                    "timer": 0,
                    "target_gp_pos": None,
                    "yellow_str": None,
                    "logic": logic,
                    "links": traci.trafficlight.getControlledLinks(tid),
                }

            total_wait_s = 0.0
            total_co2_mg = 0.0
            total_nox_mg = 0.0
            total_fuel_mg = 0.0
            veh_samples = 0
            arrived_total = 0
            phase_transitions = 0

            for _ in range(steps):
                for tid in tls_ids:
                    st = ctrl_state[tid]
                    gp = green_phases[tid]
                    st["timer"] += 1

                    if st["stage"] == "YELLOW":
                        if st["timer"] >= yellow_s:
                            st["stage"] = "ALL_RED"
                            st["timer"] = 0
                            ar = "r" * len(st["state_str"])
                            traci.trafficlight.setRedYellowGreenState(tid, ar)
                        else:
                            traci.trafficlight.setRedYellowGreenState(tid, st["yellow_str"])
                        continue

                    if st["stage"] == "ALL_RED":
                        if st["timer"] >= all_red_s:
                            nxt_pos = st["target_gp_pos"]
                            nxt_idx, nxt_state = gp[nxt_pos]
                            st["gp_pos"] = nxt_pos
                            st["phase_idx"] = nxt_idx
                            st["state_str"] = nxt_state
                            st["stage"] = "GREEN"
                            st["timer"] = 0
                            st["target_gp_pos"] = None
                            traci.trafficlight.setRedYellowGreenState(tid, nxt_state)
                        else:
                            traci.trafficlight.setRedYellowGreenState(tid, "r" * len(st["state_str"]))
                        continue

                    # Currently in GREEN stage: enforce minimum green before deciding transition
                    target_pos = st["gp_pos"]
                    if mode == "fixed_time":
                        if st["timer"] >= fixed_green_s:
                            target_pos = (st["gp_pos"] + 1) % len(gp)
                    elif mode == "actuated":
                        if st["timer"] >= min_green_s:
                            lanes = list(dict.fromkeys(traci.trafficlight.getControlledLanes(tid)))
                            halting = sum(traci.lane.getLastStepHaltingNumber(l) for l in lanes)
                            if halting == 0 or st["timer"] >= max_green_s:
                                target_pos = (st["gp_pos"] + 1) % len(gp)
                    elif mode == "max_pressure":
                        if st["timer"] >= min_green_s:
                            links = st["links"]
                            best_pos, best_p = st["gp_pos"], -1e9
                            for pos_i, (_, p_state) in enumerate(gp):
                                pressure = 0.0
                                for l_idx, ch in enumerate(p_state):
                                    if ch in ("G", "g") and l_idx < len(links) and links[l_idx]:
                                        in_lane, out_lane, _ = links[l_idx][0]
                                        pressure += (
                                            traci.lane.getLastStepHaltingNumber(in_lane)
                                            - 0.5 * traci.lane.getLastStepHaltingNumber(out_lane)
                                        )
                                if pressure > best_p:
                                    best_p, best_pos = pressure, pos_i
                            target_pos = best_pos
                    else:
                        raise ValueError(f"Unsupported mode: {mode}")

                    if target_pos != st["gp_pos"]:
                        nxt_state = gp[target_pos][1]
                        st["yellow_str"] = _make_yellow_state(st["state_str"], nxt_state)
                        st["target_gp_pos"] = target_pos
                        st["stage"] = "YELLOW"
                        st["timer"] = 0
                        phase_transitions += 1
                        traci.trafficlight.setRedYellowGreenState(tid, st["yellow_str"])
                    else:
                        traci.trafficlight.setRedYellowGreenState(tid, st["state_str"])

                traci.simulationStep()
                arrived_total += traci.simulation.getArrivedNumber()
                vids = traci.vehicle.getIDList()
                veh_samples += len(vids)
                for vid in vids:
                    total_wait_s += traci.vehicle.getWaitingTime(vid)
                    total_co2_mg += traci.vehicle.getCO2Emission(vid)
                    total_nox_mg += traci.vehicle.getNOxEmission(vid)
                    total_fuel_mg += traci.vehicle.getFuelConsumption(vid)

            unfinished_count = len(traci.vehicle.getIDList())
        finally:
            try:
                traci.close()
            finally:
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()

        # Parse vehicle-level tripinfo rows
        veh_rows = []
        if os.path.exists(tripinfo_path):
            tree = ET.parse(tripinfo_path)
            for ti in tree.getroot().findall("tripinfo"):
                veh_rows.append({
                    "mode": mode,
                    "seed": seed,
                    "steps": steps,
                    "vehicle_id": ti.attrib.get("id", ""),
                    "depart": float(ti.attrib.get("depart", 0.0)),
                    "arrival": float(ti.attrib.get("arrival", 0.0)),
                    "duration": float(ti.attrib.get("duration", 0.0)),
                    "waitingTime": float(ti.attrib.get("waitingTime", 0.0)),
                    "timeLoss": float(ti.attrib.get("timeLoss", 0.0)),
                })

        n_arr = len(veh_rows)
        mean_dur = round(sum(r["duration"] for r in veh_rows) / n_arr, 3) if n_arr else None
        mean_tw = round(sum(r["waitingTime"] for r in veh_rows) / n_arr, 3) if n_arr else None
        mean_tl = round(sum(r["timeLoss"] for r in veh_rows) / n_arr, 3) if n_arr else None

        summary = {
            "mode": mode,
            "seed": seed,
            "steps": steps,
            "min_green_s": min_green_s,
            "fixed_green_s": fixed_green_s,
            "yellow_s": yellow_s,
            "all_red_s": all_red_s,
            "throughput_arrived": arrived_total,
            "tripinfo_arrived": n_arr,
            "unfinished_vehicles": unfinished_count,
            "avg_wait_per_veh_s": round(total_wait_s / max(1, veh_samples), 3),
            "mean_trip_duration_s": mean_dur,
            "mean_trip_waiting_s": mean_tw,
            "mean_time_loss_s": mean_tl,
            "phase_transitions": phase_transitions,
            "co2_g": round(total_co2_mg / 1000.0, 2),
            "nox_g": round(total_nox_mg / 1000.0, 4),
            "fuel_g": round(total_fuel_mg / 1000.0, 2),
        }
        return summary, veh_rows


def main():
    parser = argparse.ArgumentParser(description="Multi-seed SUMO + emissions evaluation for Track B paper.")
    parser.add_argument("--sumocfg", default=DEFAULT_SUMOCFG)
    parser.add_argument("--steps", type=int, default=300)
    parser.add_argument("--seeds", type=int, nargs="+", default=[11, 22, 33, 44, 55])
    parser.add_argument("--modes", nargs="+", default=["fixed_time", "actuated", "max_pressure"])
    parser.add_argument("--equal-clearance", action="store_true", help="Enforce identical 3s yellow + 2s all-red + min_green for all modes and save to research_results_v2/")
    parser.add_argument("--min-green", type=int, default=10)
    parser.add_argument("--fixed-green", type=int, default=30)
    parser.add_argument("--max-green", type=int, default=30)
    parser.add_argument("--yellow", type=int, default=3)
    parser.add_argument("--all-red", type=int, default=2)
    parser.add_argument("--out-dir", default=None)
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

    if args.equal_clearance:
        out_dir = args.out_dir or os.path.join(ROOT_DIR, "research_results_v2")
        os.makedirs(out_dir, exist_ok=True)
        rows = []
        all_veh_rows = []
        for mode in args.modes:
            for seed in args.seeds:
                print(f"[sumo-eval-eq] Running mode={mode} seed={seed} steps={args.steps}...")
                summ, vrows = _run_episode_equal_clearance(
                    args.sumocfg, mode, seed, args.steps,
                    min_green_s=args.min_green,
                    fixed_green_s=args.fixed_green,
                    max_green_s=args.max_green,
                    yellow_s=args.yellow,
                    all_red_s=args.all_red,
                )
                rows.append(summ)
                all_veh_rows.extend(vrows)
        csv_path = os.path.join(out_dir, f"sumo_equal_clearance_{args.steps}s.csv")
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
        veh_csv_path = os.path.join(out_dir, f"sumo_equal_clearance_vehicles_{args.steps}s.csv")
        if all_veh_rows:
            with open(veh_csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=list(all_veh_rows[0].keys()))
                writer.writeheader()
                writer.writerows(all_veh_rows)
        json_path = os.path.join(out_dir, f"sumo_equal_clearance_{args.steps}s.json")
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump({"episodes": rows, "vehicle_rows_file": os.path.basename(veh_csv_path), "vehicle_rows_count": len(all_veh_rows)}, f, indent=2)
        print(f"[sumo-eval-eq] Saved {csv_path}, {veh_csv_path}, and {json_path}")
        return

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
